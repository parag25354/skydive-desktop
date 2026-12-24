use std::collections::HashMap;
use std::os::fd::OwnedFd;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use tokio::runtime::Handle;
use tokio::sync::Notify;
use tokio::time::timeout;
use zbus::zvariant::{OwnedFd as ZOwnedFd, OwnedObjectPath, OwnedValue, Value};
use zbus::{Connection, MatchRule, MessageStream, Proxy};

use crate::engine::{Display, FrameError, InputEvent, Transport};
use crate::error::Blocked;
use crate::imaging::RgbFrame;

#[cfg(feature = "gstreamer")]
use crate::capture::PipeWireVideo;

pub const PORTAL_BUS: &str = "org.freedesktop.portal.Desktop";
pub const PORTAL_PATH: &str = "/org/freedesktop/portal/desktop";
pub const IFACE_SCREENCAST: &str = "org.freedesktop.portal.ScreenCast";
pub const IFACE_REMOTE_DESKTOP: &str = "org.freedesktop.portal.RemoteDesktop";
const IFACE_REQUEST: &str = "org.freedesktop.portal.Request";
const IFACE_SESSION: &str = "org.freedesktop.portal.Session";

fn random_token() -> String {
    let mut buf = [0u8; 12];
    if let Ok(mut f) = std::fs::File::open("/dev/urandom") {
        use std::io::Read;
        let _ = f.read_exact(&mut buf);
    }
    let mut out = String::with_capacity(6 + 24);
    out.push_str("bridge");
    for b in buf {
        out.push_str(&format!("{b:02x}"));
    }
    out
}

/// Probe `ScreenCast` and `RemoteDesktop` uint32 properties over session D-Bus without creating a session.
pub async fn probe_portal_properties() -> Result<HashMap<String, HashMap<String, u32>>, Blocked> {
    let conn = Connection::session()
        .await
        .map_err(|_| Blocked("Session D-Bus unavailable."))?;
    let proxy = Proxy::new(
        &conn,
        PORTAL_BUS,
        PORTAL_PATH,
        "org.freedesktop.DBus.Properties",
    )
    .await
    .map_err(|_| Blocked("Portal D-Bus proxy unavailable."))?;

    let mut out = HashMap::new();
    for iface in [IFACE_SCREENCAST, IFACE_REMOTE_DESKTOP] {
        let mut map = HashMap::new();
        if let Ok(props) = proxy
            .call::<_, _, HashMap<String, OwnedValue>>("GetAll", &(iface,))
            .await
        {
            for (k, v) in props {
                if let Ok(n) = u32::try_from(&v) {
                    map.insert(k, n);
                }
            }
        }
        out.insert(iface.to_string(), map);
    }
    Ok(out)
}

/// Event-driven D-Bus ScreenSaver & display-hotplug guard.
///
/// **Performance fix vs Python `portal.py` / `skydive_gui.py`**:
/// Replaces the 150ms synchronous `GetActive` D-Bus polling loop with a background async
/// `zbus::MessageStream` that immediately flips an `AtomicBool` on `ActiveChanged`,
/// `configChanged`, `MonitorsChanged`, `Session::Closed`, or portal restart!
pub struct EventGuard {
    revoked: Arc<AtomicBool>,
    notify: Arc<Notify>,
    _watcher: tokio::task::JoinHandle<()>,
}

impl EventGuard {
    pub async fn start(conn: &Connection) -> Result<Self, Blocked> {
        let mut confirmed_screensaver = false;
        for name in ["org.freedesktop.ScreenSaver", "org.gnome.ScreenSaver"] {
            let path = format!("/{}", name.replace('.', "/"));
            let Ok(proxy) = Proxy::new(conn, name, path.as_str(), name).await else {
                continue;
            };
            match proxy.call::<_, _, bool>("GetActive", &()).await {
                Ok(true) => return Err(Blocked("Unlock the desktop first.")),
                Ok(false) => {
                    confirmed_screensaver = true;
                }
                Err(_) => continue,
            }
        }
        if !confirmed_screensaver {
            return Err(Blocked(
                "Cannot confirm lock state. Start a supported screen saver.",
            ));
        }

        let revoked = Arc::new(AtomicBool::new(false));
        let notify = Arc::new(Notify::new());

        // Subscribe to ScreenSaver ActiveChanged, display config changes, and portal Session::Closed
        let dbus_proxy = Proxy::new(
            conn,
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
        )
        .await
        .map_err(|_| Blocked("Session D-Bus unavailable."))?;

        let rules = [
            "type='signal',interface='org.freedesktop.ScreenSaver',member='ActiveChanged'",
            "type='signal',interface='org.gnome.ScreenSaver',member='ActiveChanged'",
            "type='signal',interface='org.kde.KWin',member='configChanged'",
            "type='signal',interface='org.kde.KScreen',member='configChanged'",
            "type='signal',interface='org.gnome.Mutter.DisplayConfig',member='MonitorsChanged'",
            "type='signal',interface='org.freedesktop.portal.Session',member='Closed'",
        ];
        for rule in rules {
            let _ = dbus_proxy.call::<_, _, ()>("AddMatch", &(rule,)).await;
        }

        let stream = MessageStream::from(conn);
        let revoked_bg = Arc::clone(&revoked);
        let notify_bg = Arc::clone(&notify);
        let watcher = tokio::spawn(async move {
            use futures_lite_compat::next_msg;
            let mut stream = stream;
            while let Some(Ok(msg)) = next_msg(&mut stream).await {
                let header = msg.header();
                if let (Some(iface), Some(member)) = (header.interface(), header.member()) {
                    let i = iface.as_str();
                    let m = member.as_str();
                    if (i == "org.freedesktop.ScreenSaver" && m == "ActiveChanged")
                        || (i == "org.gnome.ScreenSaver" && m == "ActiveChanged")
                        || (i == "org.kde.KWin" && m == "configChanged")
                        || (i == "org.kde.KScreen" && m == "configChanged")
                        || (i == "org.gnome.Mutter.DisplayConfig" && m == "MonitorsChanged")
                        || (i == IFACE_SESSION && m == "Closed")
                    {
                        revoked_bg.store(true, Ordering::SeqCst);
                        notify_bg.notify_waiters();
                        break;
                    }
                }
            }
            revoked_bg.store(true, Ordering::SeqCst);
            notify_bg.notify_waiters();
        });

        Ok(Self {
            revoked,
            notify,
            _watcher: watcher,
        })
    }

    #[inline]
    pub fn is_revoked(&self) -> bool {
        self.revoked.load(Ordering::SeqCst)
    }

    pub fn revoke(&self) {
        self.revoked.store(true, Ordering::SeqCst);
        self.notify.notify_waiters();
    }
}

/// Minimal async `Stream::next` helper so we don't need an extra `futures-util` crate dependency.
mod futures_lite_compat {
    use std::future::Future;
    use std::pin::Pin;
    use std::task::{Context, Poll};
    use zbus::MessageStream;

    pub fn next_msg<'a>(
        stream: &'a mut MessageStream,
    ) -> impl Future<Output = Option<zbus::Result<zbus::Message>>> + 'a {
        struct Next<'a>(&'a mut MessageStream);
        impl Future for Next<'_> {
            type Output = Option<zbus::Result<zbus::Message>>;
            fn poll(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Self::Output> {
                use zbus::export::ordered_stream::OrderedStream;
                match Pin::new(&mut *self.0).poll_next_before(cx, None) {
                    Poll::Ready(zbus::export::ordered_stream::PollResult::Item { data, .. }) => {
                        Poll::Ready(Some(data))
                    }
                    Poll::Ready(zbus::export::ordered_stream::PollResult::Terminated) => {
                        Poll::Ready(None)
                    }
                    Poll::Ready(zbus::export::ordered_stream::PollResult::NoneBefore) => {
                        Poll::Pending
                    }
                    Poll::Pending => Poll::Pending,
                }
            }
        }
        Next(stream)
    }
}

/// Async pure-Rust XDG Desktop Portal ScreenCast + RemoteDesktop session.
pub struct PortalTransport {
    rt: Handle,
    conn: Connection,
    session_handle: OwnedObjectPath,
    guard: EventGuard,
    stopped: Arc<AtomicBool>,
    display: Display,
    mouse: bool,
    keyboard: bool,
    pub control: bool,
    #[cfg(feature = "gstreamer")]
    video: Option<PipeWireVideo>,
}

impl PortalTransport {
    pub async fn open(stopped: Arc<AtomicBool>, capture_only: bool) -> Result<Self, Blocked> {
        if crate::doctor::detect_session_type() != "wayland" {
            return Err(Blocked("Portal selection needs a Wayland desktop."));
        }

        let props = probe_portal_properties().await?;
        let sc = props.get(IFACE_SCREENCAST);
        let rd = props.get(IFACE_REMOTE_DESKTOP);

        let source_types = sc
            .and_then(|m| m.get("AvailableSourceTypes").copied())
            .unwrap_or(0);
        if (source_types & 1) == 0 {
            return Err(Blocked(
                "Monitor sharing unavailable. Check your desktop portal.",
            ));
        }
        let cursor_modes = sc
            .and_then(|m| m.get("AvailableCursorModes").copied())
            .unwrap_or(0);
        let embedded = (cursor_modes & 2) != 0;

        let devices = rd
            .and_then(|m| m.get("AvailableDeviceTypes").copied())
            .unwrap_or(0)
            & 3;
        let iface = if devices != 0 && !capture_only {
            IFACE_REMOTE_DESKTOP
        } else {
            IFACE_SCREENCAST
        };

        let conn = Connection::session()
            .await
            .map_err(|_| Blocked("Session D-Bus unavailable."))?;
        let guard = EventGuard::start(&conn).await?;

        // 1. CreateSession
        let mut opts: HashMap<&str, Value<'_>> = HashMap::new();
        let sess_tok = random_token();
        opts.insert("session_handle_token", Value::from(sess_tok.as_str()));
        let created = portal_request(&conn, iface, "CreateSession", (opts,), &stopped, &guard)
            .await?;
        let session_str: String = created
            .get("session_handle")
            .and_then(|v| <&str>::try_from(v).ok())
            .map(ToString::to_string)
            .ok_or(Blocked("Portal did not return a session handle."))?;
        let session_handle = OwnedObjectPath::try_from(session_str)
            .map_err(|_| Blocked("Invalid portal session handle."))?;

        // 2. SelectDevices (when RemoteDesktop is used)
        if iface == IFACE_REMOTE_DESKTOP {
            let mut dev_opts: HashMap<&str, Value<'_>> = HashMap::new();
            dev_opts.insert("types", Value::from(devices));
            portal_request(
                &conn,
                IFACE_REMOTE_DESKTOP,
                "SelectDevices",
                (&session_handle, dev_opts),
                &stopped,
                &guard,
            )
            .await?;
        }

        // 3. SelectSources (monitor only, single selection)
        let mut sc_opts: HashMap<&str, Value<'_>> = HashMap::new();
        sc_opts.insert("types", Value::from(1u32));
        sc_opts.insert("multiple", Value::from(false));
        if embedded {
            sc_opts.insert("cursor_mode", Value::from(2u32));
        }
        portal_request(
            &conn,
            IFACE_SCREENCAST,
            "SelectSources",
            (&session_handle, sc_opts),
            &stopped,
            &guard,
        )
        .await?;

        // 4. Start
        let start_opts: HashMap<&str, Value<'_>> = HashMap::new();
        let grants = portal_request(
            &conn,
            iface,
            "Start",
            (&session_handle, "", start_opts),
            &stopped,
            &guard,
        )
        .await?;

        let display = parse_streams_grant(&grants)?;
        let allowed = if iface == IFACE_REMOTE_DESKTOP {
            grants
                .get("devices")
                .and_then(|v| u32::try_from(v).ok())
                .unwrap_or(0)
                & devices
        } else {
            0
        };
        // Fix vs Python: `mouse` only requires `display.size.is_some()` (not `origin`), so
        // single-monitor Wayland compositors that omit `position` still support pointer control!
        let mouse = (allowed & 2) != 0 && display.size.is_some();
        let keyboard = (allowed & 1) != 0;

        // 5. OpenPipeWireRemote
        let sc_proxy = Proxy::new(&conn, PORTAL_BUS, PORTAL_PATH, IFACE_SCREENCAST)
            .await
            .map_err(|_| Blocked("Portal ScreenCast unavailable."))?;
        let empty: HashMap<&str, Value<'_>> = HashMap::new();
        let zfd: ZOwnedFd = sc_proxy
            .call("OpenPipeWireRemote", &(&session_handle, empty))
            .await
            .map_err(|_| Blocked("PipeWire could not open the shared monitor."))?;
        let owned_fd: OwnedFd = zfd.into();

        #[cfg(feature = "gstreamer")]
        let video = Some(PipeWireVideo::open(owned_fd, &display)?);
        #[cfg(not(feature = "gstreamer"))]
        let _ = owned_fd;

        Ok(Self {
            rt: Handle::current(),
            conn,
            session_handle,
            guard,
            stopped,
            display,
            mouse,
            keyboard,
            control: false,
            #[cfg(feature = "gstreamer")]
            video,
        })
    }

    async fn send_async(&self, event: &InputEvent) -> Result<(), Blocked> {
        let proxy = Proxy::new(&self.conn, PORTAL_BUS, PORTAL_PATH, IFACE_REMOTE_DESKTOP)
            .await
            .map_err(|_| Blocked("RemoteDesktop portal unavailable."))?;
        let opts: HashMap<&str, Value<'_>> = HashMap::new();

        match event {
            InputEvent::Move { x, y } => {
                proxy
                    .call::<_, _, ()>(
                        "NotifyPointerMotionAbsolute",
                        &(&self.session_handle, opts, self.display.node, *x, *y),
                    )
                    .await
                    .map_err(|_| Blocked("Pointer input failed."))?;
            }
            InputEvent::Button { code, state } => {
                proxy
                    .call::<_, _, ()>(
                        "NotifyPointerButton",
                        &(&self.session_handle, opts, *code, *state),
                    )
                    .await
                    .map_err(|_| Blocked("Pointer button failed."))?;
            }
            InputEvent::Key { keysym, state } => {
                proxy
                    .call::<_, _, ()>(
                        "NotifyKeyboardKeysym",
                        &(&self.session_handle, opts, *keysym as i32, *state),
                    )
                    .await
                    .map_err(|_| Blocked("Keyboard input failed."))?;
            }
        }
        Ok(())
    }
}

impl Transport for PortalTransport {
    fn display(&self) -> Display {
        self.display.clone()
    }
    fn mouse(&self) -> bool {
        self.mouse
    }
    fn keyboard(&self) -> bool {
        self.keyboard
    }
    fn control_enabled(&self) -> bool {
        self.control
    }
    fn valid(&self) -> bool {
        if self.stopped.load(Ordering::SeqCst) || self.guard.is_revoked() {
            return false;
        }
        #[cfg(feature = "gstreamer")]
        {
            self.video.as_ref().is_some_and(|v| v.healthy())
        }
        #[cfg(not(feature = "gstreamer"))]
        {
            true
        }
    }

    fn frame(&mut self) -> Result<RgbFrame, FrameError> {
        #[cfg(feature = "gstreamer")]
        {
            match self.video.as_mut() {
                Some(v) => v.read(),
                None => Err(FrameError::Blocked(Blocked(
                    "PipeWire stream closed. Reconnect.",
                ))),
            }
        }
        #[cfg(not(feature = "gstreamer"))]
        {
            Err(FrameError::Blocked(Blocked(
                "Rebuild skydive-rs with the `gstreamer` feature enabled for PipeWire capture.",
            )))
        }
    }

    fn send(&mut self, event: &InputEvent) -> Result<(), Blocked> {
        self.rt.block_on(timeout(Duration::from_millis(900), self.send_async(event)))
            .map_err(|_| Blocked("Input timed out."))?
    }

    fn close(&mut self) {
        self.guard.revoke();
        #[cfg(feature = "gstreamer")]
        if let Some(mut v) = self.video.take() {
            v.close();
        }
        let conn = self.conn.clone();
        let handle = self.session_handle.clone();
        let _ = self.rt.block_on(timeout(Duration::from_millis(600), async move {
            if let Ok(proxy) = Proxy::new(&conn, PORTAL_BUS, handle.as_str(), IFACE_SESSION).await {
                let _ = proxy.call::<_, _, ()>("Close", &()).await;
            }
        }));
    }
}

/// Issue an XDG portal request and await its `org.freedesktop.portal.Request::Response` signal
/// using event-driven async D-Bus (zero `sleep(0.012)` spin-polling!).
async fn portal_request<B>(
    conn: &Connection,
    iface: &str,
    method: &str,
    body: B,
    stopped: &Arc<AtomicBool>,
    guard: &EventGuard,
) -> Result<HashMap<String, OwnedValue>, Blocked>
where
    B: serde::Serialize + zbus::zvariant::DynamicType,
{
    let proxy = Proxy::new(conn, PORTAL_BUS, PORTAL_PATH, iface)
        .await
        .map_err(|_| Blocked("Desktop portal unavailable."))?;

    let rule = MatchRule::builder()
        .msg_type(zbus::message::Type::Signal)
        .sender(PORTAL_BUS)
        .map_err(|_| Blocked("Portal match rule failed."))?
        .interface(IFACE_REQUEST)
        .map_err(|_| Blocked("Portal match rule failed."))?
        .member("Response")
        .map_err(|_| Blocked("Portal match rule failed."))?
        .build();

    let mut stream = MessageStream::for_match_rule(rule, conn, Some(16))
        .await
        .map_err(|_| Blocked("Portal signal subscription failed."))?;

    let req_path: OwnedObjectPath = proxy
        .call(method, &body)
        .await
        .map_err(|_| Blocked("Portal request failed. Check your desktop portal."))?;

    let deadline = tokio::time::Instant::now() + Duration::from_secs(90);
    loop {
        if stopped.load(Ordering::SeqCst) || guard.is_revoked() {
            return Err(Blocked("Request stopped or expired. Reconnect when ready."));
        }
        let wait_fut = futures_lite_compat::next_msg(&mut stream);
        let msg = tokio::select! {
            _ = tokio::time::sleep_until(deadline) => {
                return Err(Blocked("Request stopped or expired. Reconnect when ready."));
            }
            _ = guard.notify.notified() => {
                return Err(Blocked("Request stopped or expired. Reconnect when ready."));
            }
            res = wait_fut => res,
        };
        let Some(Ok(msg)) = msg else {
            return Err(Blocked("Request stopped or expired. Reconnect when ready."));
        };
        if msg.header().path().map(|p| p.as_str()) != Some(req_path.as_str()) {
            continue;
        }
        let (status, results): (u32, HashMap<String, OwnedValue>) = msg
            .body()
            .deserialize()
            .map_err(|_| Blocked("Malformed portal response."))?;
        if status != 0 {
            return Err(Blocked("Sharing cancelled or denied. Reconnect to ask again."));
        }
        return Ok(results);
    }
}

fn parse_streams_grant(grants: &HashMap<String, OwnedValue>) -> Result<Display, Blocked> {
    let streams_val = grants
        .get("streams")
        .ok_or(Blocked("Choose just one monitor. Reconnect to switch."))?;
    let streams: Vec<(u32, HashMap<String, OwnedValue>)> = streams_val
        .try_clone()
        .ok()
        .and_then(|v| v.try_into().ok())
        .ok_or(Blocked("Choose just one monitor. Reconnect to switch."))?;

    if streams.len() != 1 {
        return Err(Blocked("Choose just one monitor. Reconnect to switch."));
    }
    let (node, props) = &streams[0];
    let source_type = props
        .get("source_type")
        .and_then(|v| u32::try_from(v).ok())
        .unwrap_or(0);
    if source_type != 1 || *node == 0 || *node == u32::MAX {
        return Err(Blocked("Choose a monitor with a confirmed source type."));
    }

    let origin = props.get("position").and_then(unpack_i32_pair);
    let size = props
        .get("size")
        .and_then(unpack_i32_pair)
        .filter(|&(w, h)| w > 0 && h > 0);
    let serial = props
        .get("pipewire-serial")
        .and_then(|v| u32::try_from(v).ok())
        .map(|s| s.to_string());

    Ok(Display {
        node: *node,
        origin,
        size,
        serial,
        rotation: 0,
    })
}

fn unpack_i32_pair(val: &OwnedValue) -> Option<(i32, i32)> {
    val.try_clone().ok()?.try_into().ok()
}
