"""One private D-Bus connection owns the portal session. Use on one worker."""
import os
import secrets
import time

from gi.repository import Gio, GLib
from .doctor import BUS, PATH, SC, RD, portal_properties, session
from .engine import Blocked, Display

PROPS = "org.freedesktop.DBus.Properties"
V = GLib.Variant


def token():
    return "bridge" + secrets.token_hex(12)


def unpack_pair(value, positive=False):
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(
        type(i) is int and (not positive or i > 0) for i in value
    ):
        return tuple(value)
    return None


def parse_stream(streams):
    if len(streams) != 1:
        raise Blocked("Choose just one monitor. Reconnect to switch.")
    node, props = streams[0]
    if props.get("source_type") != 1 or not 0 < node < 2**32 - 1:
        raise Blocked("Choose a monitor with a confirmed source type.")
    return Display(node, unpack_pair(props.get("position")),
                   unpack_pair(props.get("size"), True), props.get("pipewire-serial"))


class LockGuard:
    revoked = False

    def __init__(self):
        self.context = GLib.MainContext.new()
        self.context.push_thread_default()
        self.bus = None
        try:
            self.connect_guard()
        except BaseException:
            self.close()
            raise

    def connect_guard(self):
        self.bus = Gio.DBusConnection.new_for_address_sync(
            Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION),
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT |
            Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        self.watch_lock()

    def unlocked(self):
        try:
            self.pump()
            return not self.revoked and not self.bus.is_closed() and not any(check() for check in self.guards)
        except GLib.Error:
            return False

    def close(self):
        try:
            if self.bus and not self.bus.is_closed():
                self.bus.close_sync(None)
        finally:
            self.context.pop_thread_default()

    def watch_lock(self):
        self.guards = []
        for name in ("org.freedesktop.ScreenSaver", "org.gnome.ScreenSaver"):
            try:
                def active(name=name):
                    return self.bus.call_sync(
                        name, "/" + name.replace(".", "/"), name, "GetActive", None,
                        None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None).unpack()[0]
                if active():
                    raise Blocked("Unlock the desktop first.")
                self.guards.append(active)
                self.bus.signal_subscribe(name, name, "ActiveChanged", None, None, 0,
                                          lambda *args: self.invalidate())
            except GLib.Error:
                continue
        if not self.guards:
            raise Blocked("Cannot confirm lock state. Start a supported screen saver.")

    def invalidate(self, *_):
        self.revoked = True

    def pump(self):
        for _ in range(64):
            if not self.context.iteration(False):
                break


class Portal(LockGuard):
    handle = None
    video = None
    pending = None
    bus = None
    revoked = False
    mouse = keyboard = embedded = False

    def __init__(self, stopped, capture_only=False):
        self.stopped = stopped
        self.context = GLib.MainContext.new()
        self.context.push_thread_default()
        self.context_active = True
        try:
            self.open(capture_only)
        except BaseException:
            self.close()
            raise

    def call(self, iface, method, data=None, path=PATH, timeout=2200):
        return self.bus.call_sync(BUS, path, iface, method, data, None,
                                  Gio.DBusCallFlags.NONE, timeout, None).unpack()

    def request(self, iface, method, args, options):
        name = token()
        options["handle_token"] = V("s", name)
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        path = f"{PATH}/request/{sender}/{name}"
        result = []

        def response(bus, owner, obj, interface, signal, params):
            if obj == self.pending:
                result.append(params.unpack())

        self.pending = path
        sub = self.bus.signal_subscribe(BUS, "org.freedesktop.portal.Request", "Response",
                                        None, None, 0, response)
        try:
            sig, *values = args
            self.pending, = self.call(iface, method, V("(" + sig + "a{sv})", (*values, options)))
            deadline = time.monotonic() + 90
            while not result:
                self.pump()
                if self.stopped.is_set() or self.revoked or time.monotonic() >= deadline:
                    raise Blocked("Request stopped or expired. Reconnect when ready.")
                time.sleep(0.012)
            self.pending = None
            status, values = result[0]
            if status:
                raise Blocked("Sharing cancelled or denied. Reconnect to ask again.")
            return values
        finally:
            self.bus.signal_unsubscribe(sub)

    def open(self, capture_only):
        if session(os.environ) != "wayland":
            raise Blocked("Portal selection needs a Wayland desktop.")
        properties = portal_properties(activate=True)
        sc = properties.get(SC, {})
        if not sc.get("AvailableSourceTypes", 0) & 1:
            raise Blocked("Monitor sharing unavailable. Check your desktop portal.")
        devices = properties.get(RD, {}).get("AvailableDeviceTypes", 0) & 3
        self.interface = RD if devices and not capture_only else SC
        self.embedded = bool(sc.get("AvailableCursorModes", 0) & 2)
        self.connect_guard()
        for owner, iface, change in [
            ("org.kde.KWin", "org.kde.KWin", "configChanged"),
            ("org.kde.KScreen", "org.kde.KScreen", "configChanged"),
            ("org.gnome.Mutter.DisplayConfig", "org.gnome.Mutter.DisplayConfig", "MonitorsChanged"),
        ]:
            self.bus.signal_subscribe(owner, iface, change, None, None, 0, self.invalidate)
        self.bus.signal_subscribe(BUS, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                                  PATH, None, 0, self.invalidate)
        self.bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus",
                                  "NameOwnerChanged", "/org/freedesktop/DBus", BUS,
                                  0, self.invalidate)
        created = self.request(self.interface, "CreateSession", ("",),
                               {"session_handle_token": V("s", token())})
        self.handle = created["session_handle"]
        self.bus.signal_subscribe(BUS, "org.freedesktop.portal.Session", "Closed",
                                  self.handle, None, 0, self.invalidate)
        if self.interface == RD:
            self.request(RD, "SelectDevices", ("o", self.handle), {"types": V("u", devices)})
        opts = {"types": V("u", 1), "multiple": V("b", False)}
        if self.embedded:
            opts["cursor_mode"] = V("u", 2)
        self.request(SC, "SelectSources", ("o", self.handle), opts)
        grants = self.request(self.interface, "Start", ("os", self.handle, ""), {})
        self.display = parse_stream(grants.get("streams", []))
        allowed = grants.get("devices", 0) & devices if self.interface == RD else 0
        self.mouse = bool(allowed & 2 and self.display.origin and self.display.size)
        self.keyboard = bool(allowed & 1)
        reply, fds = self.bus.call_with_unix_fd_list_sync(
            BUS, PATH, SC, "OpenPipeWireRemote", V("(oa{sv})", (self.handle, {})),
            None, 0, 3000, None, None)
        from .stream import Video
        self.video = Video(fds.get(reply.unpack()[0]), self.display)

    def valid(self):
        return (not self.stopped.is_set() and self.unlocked() and
                bool(self.video and self.video.healthy()))

    def frame(self):
        return self.video.read()

    def send(self, kind, *args):
        # Plasma maps the @ keysym to the base key without applying Shift.
        # Send one balanced US-layout chord for the fixed demo email.
        if kind == "key" and args[0] == ord("@"):
            if args[1]:
                self.send("keycode", 42, 1)
                try:
                    self.send("keycode", 3, 1)
                    self.send("keycode", 3, 0)
                finally:
                    self.send("keycode", 42, 0)
            return
        methods = {"keycode": ("NotifyKeyboardKeycode", "iu", args),
                   "move": ("NotifyPointerMotionAbsolute", "udd", (self.display.node, *args)),
                   "button": ("NotifyPointerButton", "iu", args),
                   "key": ("NotifyKeyboardKeysym", "iu", args)}
        method, sig, values = methods[kind]
        self.call(RD, method, V("(oa{sv}" + sig + ")", (self.handle, {}, *values)), timeout=900)

    def close(self):
        self.revoked = True
        if self.bus and not self.bus.is_closed():
            for path, interface in ((self.pending, "Request"), (self.handle, "Session")):
                if path:
                    try:
                        self.call("org.freedesktop.portal." + interface, "Close", path=path, timeout=600)
                    except GLib.Error:
                        pass
            try:
                self.bus.close_sync(None)
            except GLib.Error:
                pass
        if self.video:
            self.video.close()
            self.video = None
        if self.context_active:
            self.context.pop_thread_default()
            self.context_active = False
