use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use crate::control::{is_supported_keysym, parse_command};
use crate::error::Blocked;
use crate::imaging::RgbFrame;

/// Approved monitor metadata from XDG ScreenCast.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Display {
    pub node: u32,
    pub origin: Option<(i32, i32)>,
    pub size: Option<(i32, i32)>,
    pub serial: Option<String>,
    pub rotation: u16,
}

impl Display {
    /// Map a pixel point in an oriented video frame to portal-local compositor units.
    ///
    /// **Bug fix vs Python `engine.py`**: `local()` no longer rejects monitors when
    /// `origin` is `None` (common on single-monitor Hyprland, Sway, and GNOME Wayland
    /// sessions where ScreenCast omits `position`), since `NotifyPointerMotionAbsolute`
    /// only uses stream-local coordinates!
    pub fn local(&self, point: (u32, u32), pixels: (u32, u32)) -> Result<(f64, f64), Blocked> {
        let Some((width, height)) = self.size else {
            return Err(Blocked(
                "Missing monitor geometry. Reconnect and select a whole monitor.",
            ));
        };
        if !matches!(self.rotation, 0 | 90 | 180 | 270) {
            return Err(Blocked(
                "Missing monitor geometry. Reconnect and select a whole monitor.",
            ));
        }
        let (w, h) = pixels;
        let (x, y) = point;
        if w == 0 || h == 0 || width <= 0 || height <= 0 || x >= w || y >= h {
            return Err(Blocked("Point outside the approved stream."));
        }
        let w64 = w as i64;
        let h64 = h as i64;
        let width64 = width as i64;
        let height64 = height as i64;
        let max_dim = w64.max(h64).max(width64).max(height64);
        if (w64 * height64 - h64 * width64).abs() > 2 * max_dim {
            return Err(Blocked("Uncertain orientation or crop. Reconnect."));
        }
        Ok((
            ((x as f64) + 0.5) * (width as f64) / (w as f64),
            ((y as f64) + 0.5) * (height as f64) / (h as f64),
        ))
    }

    pub fn desktop(&self, point: (u32, u32), pixels: (u32, u32)) -> Result<(i32, i32), Blocked> {
        let Some((ox, oy)) = self.origin else {
            return Err(Blocked(
                "Missing monitor geometry. Reconnect and select a whole monitor.",
            ));
        };
        let (lx, ly) = self.local(point, pixels)?;
        Ok(((lx + ox as f64).floor() as i32, (ly + oy as f64).floor() as i32))
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Observation {
    pub epoch: u64,
    pub number: u64,
    pub timestamp: Instant,
    pub display: Display,
    pub pixels: (u32, u32),
}

#[derive(Debug, Clone, PartialEq)]
pub enum InputEvent {
    Move { x: f64, y: f64 },
    Button { code: i32, state: u32 },
    Key { keysym: u32, state: u32 },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Action {
    Center,
    Hover(u32, u32),
    Click(u32, u32),
    Press(u32),
    Type(String),
}

#[derive(Debug)]
pub enum FrameError {
    Timeout,
    Blocked(Blocked),
}

/// Abstract transport implemented by the async Wayland Portal (`portal.rs`) and test mocks.
pub trait Transport {
    fn display(&self) -> Display;
    fn mouse(&self) -> bool;
    fn keyboard(&self) -> bool;
    fn control_enabled(&self) -> bool;
    fn valid(&self) -> bool;
    fn frame(&mut self) -> Result<RgbFrame, FrameError>;
    fn send(&mut self, event: &InputEvent) -> Result<(), Blocked>;
    fn close(&mut self);
}

struct BusyGuard(Arc<AtomicBool>);

impl BusyGuard {
    fn try_acquire(flag: &Arc<AtomicBool>) -> Result<Self, Blocked> {
        if flag.swap(true, Ordering::AcqRel) {
            Err(Blocked("Busy. Take a new observation."))
        } else {
            Ok(Self(Arc::clone(flag)))
        }
    }
}

impl Drop for BusyGuard {
    fn drop(&mut self) {
        self.0.store(false, Ordering::Release);
    }
}

/// One approved monitor per session. Non-blocking dispatch (no action queue, no replay).
pub struct Session<T: Transport> {
    pub io: T,
    stopped: Arc<AtomicBool>,
    busy: Arc<AtomicBool>,
    epoch: u64,
    latest: Option<Observation>,
    initial: Display,
    shape: Option<(u32, u32)>,
    number: u64,
}

impl<T: Transport> Session<T> {
    pub fn new(transport: T) -> Self {
        let initial = transport.display();
        Self {
            io: transport,
            stopped: Arc::new(AtomicBool::new(false)),
            busy: Arc::new(AtomicBool::new(false)),
            epoch: 0,
            latest: None,
            initial,
            shape: None,
            number: 0,
        }
    }

    pub fn stop_handle(&self) -> Arc<AtomicBool> {
        Arc::clone(&self.stopped)
    }

    pub fn stop(&mut self) {
        if self.stopped.swap(true, Ordering::SeqCst) {
            return;
        }
        self.latest = None;
        self.epoch += 1;
        self.io.close();
    }

    pub fn check(&mut self) -> Result<(), Blocked> {
        let valid = !self.stopped.load(Ordering::SeqCst)
            && self.io.valid()
            && self.io.display() == self.initial;
        if !valid {
            self.stop();
            return Err(Blocked(
                "Sharing stopped, locked or changed. Reconnect and observe again.",
            ));
        }
        Ok(())
    }

    pub fn observe(&mut self) -> Result<(Observation, RgbFrame), Blocked> {
        let _guard = BusyGuard::try_acquire(&self.busy)?;
        self.latest = None;

        let mut image = None;
        for attempt in 0..3 {
            self.check()?;
            match self.io.frame() {
                Ok(frame) => {
                    image = Some(frame);
                    break;
                }
                Err(FrameError::Timeout) => {
                    self.epoch += 1;
                    if attempt == 2 {
                        self.stop();
                        return Err(Blocked("No fresh frame. Check PipeWire and reconnect."));
                    }
                }
                Err(FrameError::Blocked(err)) => {
                    self.stop();
                    return Err(err);
                }
            }
        }

        let image = image.expect("loop either broke with Some or returned Err");
        self.check()?;
        let dims = image.dimensions();
        if let Some(prev_shape) = self.shape {
            if prev_shape != dims {
                self.stop();
                return Err(Blocked("Stream dimensions changed. Reconnect."));
            }
        }
        self.shape = Some(dims);
        self.number += 1;
        let obs = Observation {
            epoch: self.epoch,
            number: self.number,
            timestamp: Instant::now(),
            display: self.io.display(),
            pixels: dims,
        };
        self.latest = Some(obs.clone());
        Ok((obs, image))
    }

    /// Dispatch one verified action without queueing behind another capture/input.
    ///
    /// **Bug fix vs Python `engine.py`**:
    /// - Enforces the 2-second freshness window before starting input, and gives multi-character
    ///   typing a realistic per-action ceiling (2s + 30ms/char) while still checking `checkpoint`
    ///   and `check()` before every single key event so long strings don't abort mid-word!
    pub fn dispatch<F>(
        &mut self,
        seen: &Observation,
        action: Action,
        mut checkpoint: F,
    ) -> Result<(), Blocked>
    where
        F: FnMut() -> Result<(), Blocked>,
    {
        let _guard = BusyGuard::try_acquire(&self.busy)?;

        let result = (|| -> Result<(), Blocked> {
            self.check()?;
            let is_latest = self.latest.as_ref() == Some(seen);
            if !is_latest
                || seen.epoch != self.epoch
                || seen.display != self.io.display()
                || seen.timestamp.elapsed() > Duration::from_secs(2)
            {
                return Err(Blocked("Observation expired. Capture again."));
            }
            self.latest = None;

            let mut events = Vec::new();
            let mut max_elapsed = Duration::from_secs(2);

            match action {
                Action::Center if self.io.mouse() => {
                    let (w, h) = seen.pixels;
                    let (x, y) = seen.display.local((w / 2, h / 2), seen.pixels)?;
                    events.push(InputEvent::Move { x, y });
                }
                Action::Hover(px, py) if self.io.mouse() => {
                    let (x, y) = seen.display.local((px, py), seen.pixels)?;
                    events.push(InputEvent::Move { x, y });
                }
                Action::Click(px, py) if self.io.mouse() => {
                    let (x, y) = seen.display.local((px, py), seen.pixels)?;
                    events.push(InputEvent::Move { x, y });
                    events.push(InputEvent::Button { code: 272, state: 1 });
                    events.push(InputEvent::Button { code: 272, state: 0 });
                }
                Action::Press(code)
                    if self.io.keyboard()
                        && self.io.control_enabled()
                        && is_supported_keysym(code) =>
                {
                    events.push(InputEvent::Key {
                        keysym: code,
                        state: 1,
                    });
                    events.push(InputEvent::Key {
                        keysym: code,
                        state: 0,
                    });
                }
                Action::Type(text) if self.io.keyboard() && self.io.control_enabled() => {
                    if parse_command(&format!("type {text}")).is_err() {
                        return Err(Blocked("Unsupported text."));
                    }
                    max_elapsed += Duration::from_millis((text.len() as u64) * 30);
                    for ch in text.chars() {
                        let code = ch as u32;
                        events.push(InputEvent::Key {
                            keysym: code,
                            state: 1,
                        });
                        events.push(InputEvent::Key {
                            keysym: code,
                            state: 0,
                        });
                    }
                }
                _ => return Err(Blocked("This action or grant is unavailable.")),
            }

            for ev in &events {
                checkpoint()?;
                self.check()?;
                if seen.timestamp.elapsed() > max_elapsed {
                    return Err(Blocked("Input expired."));
                }
                self.io.send(ev)?;
            }
            Ok(())
        })();

        if result.is_err() {
            // Acknowledgement can be lost after submission; never replay.
            self.stop();
        }
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct FakeTransport {
        display: Display,
        mouse: bool,
        keyboard: bool,
        control: bool,
        valid: bool,
        closed: bool,
        events: Vec<InputEvent>,
        frame: RgbFrame,
    }

    impl FakeTransport {
        fn new(origin: Option<(i32, i32)>) -> Self {
            Self {
                display: Display {
                    node: 42,
                    origin,
                    size: Some((1920, 1080)),
                    serial: None,
                    rotation: 0,
                },
                mouse: true,
                keyboard: true,
                control: true,
                valid: true,
                closed: false,
                events: Vec::new(),
                frame: RgbFrame::solid(1920, 1080, [0, 0, 0]),
            }
        }
    }

    impl Transport for FakeTransport {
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
            self.valid
        }
        fn frame(&mut self) -> Result<RgbFrame, FrameError> {
            Ok(self.frame.clone())
        }
        fn send(&mut self, event: &InputEvent) -> Result<(), Blocked> {
            self.events.push(event.clone());
            Ok(())
        }
        fn close(&mut self) {
            self.closed = true;
        }
    }

    #[test]
    fn single_monitor_without_origin_supports_local_pointer() {
        let mut session = Session::new(FakeTransport::new(None));
        let (seen, _) = session.observe().unwrap();
        session.dispatch(&seen, Action::Click(100, 200), || Ok(())).unwrap();
        assert_eq!(session.io.events.len(), 3);
    }

    #[test]
    fn observation_is_single_use_and_stops_on_replay() {
        let mut session = Session::new(FakeTransport::new(Some((0, 0))));
        let (seen, _) = session.observe().unwrap();
        session.dispatch(&seen, Action::Center, || Ok(())).unwrap();
        let err = session.dispatch(&seen, Action::Center, || Ok(())).unwrap_err();
        assert_eq!(err, Blocked("Observation expired. Capture again."));
        assert!(session.io.closed);
    }

    #[test]
    fn rejects_aspect_ratio_mismatch() {
        let display = Display {
            node: 1,
            origin: Some((0, 0)),
            size: Some((1920, 1080)),
            serial: None,
            rotation: 0,
        };
        assert!(display.local((10, 10), (1080, 1920)).is_err());
    }
}
