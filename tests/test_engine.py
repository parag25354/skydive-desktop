import unittest
from unittest.mock import patch
from types import SimpleNamespace
from noca_bridge.engine import Session, Display, Blocked
from noca_bridge.doctor import diagnose, SC, RD, session


class Fake:
    display = Display(11, (-1600, 0), (1600, 900))
    mouse = keyboard = embedded = True
    healthy = True
    misses = 0
    fail = None
    pixels = (2400, 1350)

    def __init__(self):
        self.events = []

    def frame(self):
        if self.misses:
            self.misses -= 1
            raise TimeoutError
        return SimpleNamespace(size=self.pixels)

    def valid(self):
        return self.healthy

    def close(self):
        self.healthy = False

    def send(self, kind, *args):
        self.events.append((kind, *args))
        if len(self.events) == self.fail:
            raise IOError


class Safety(unittest.TestCase):
    def setUp(self):
        self.io = Fake()
        self.s = Session(self.io)

    def test_edges_and_origins(self):
        for origin in [(-1920, -1080), (0, 0), (3840, -100), (-120, 900)]:
            for angle in (0, 90, 180, 270):
                for scale in (1, 1.25, 1.5, 2):
                    size = (1920, 1080) if angle % 180 == 0 else (1080, 1920)
                    d = Display(17, origin, size, rotation=angle)
                    w, h = int(size[0] * scale), int(size[1] * scale)
                    for x in (0, w - 1):
                        for y in (0, h - 1):
                            self.assertEqual(d.desktop((x, y), (w, h)),
                                             (origin[0] + (size[0]-1 if x else 0),
                                              origin[1] + (size[1]-1 if y else 0)))

    def test_bad_geometry(self):
        for p in ((-1, 0), (0, -1), (1, 1350), (2400, 1), (float("nan"), 1)):
            with self.assertRaises(Blocked):
                self.io.display.local(p, self.io.pixels)
        with self.assertRaises(Blocked):
            self.io.display.local((1, 1), (1350, 2400))
        with self.assertRaises(Blocked):
            Display(3, None, (1, 1)).local((0, 0), (1, 1))

    def test_interrupted_click_and_text_are_never_replayed(self):
        for kind, value in (("click", (20, 20)), ("text", "noca")):
            io = Fake()
            io.fail = 2
            s = Session(io)
            seen, _ = s.observe()
            with self.assertRaises(IOError):
                s.dispatch(seen, kind, value)
            with self.assertRaises(Blocked):
                s.dispatch(seen, kind, value)
            self.assertEqual(len(io.events), 2)

    def test_epoch_and_single_use(self):
        old, _ = self.s.observe()
        new, _ = self.s.observe()
        with self.assertRaises(Blocked):
            self.s.dispatch(old, "click", (5, 5))
        self.assertEqual(self.io.events, [])
        self.assertTrue(self.s.stopped.is_set())
        reconnect = Session(Fake())
        with self.assertRaises(Blocked):
            reconnect.dispatch(new, "text", "noca")

    def test_expired(self):
        obs, _ = self.s.observe()
        with patch("noca_bridge.engine.monotonic", return_value=obs.timestamp + 3):
            with self.assertRaises(Blocked):
                self.s.dispatch(obs, "click", (10, 20))

    def test_lock_revoke_and_hotplug(self):
        for attr, value in (("healthy", False), ("display", Display(9, (0, 0), (1920, 1080)))):
            io = Fake()
            s = Session(io)
            obs, _ = s.observe()
            setattr(io, attr, value)
            with self.assertRaises(Blocked):
                s.dispatch(obs, "click", (10, 10))
            self.assertFalse(io.events)

    def test_resize(self):
        self.s.observe()
        self.io.pixels = (800, 600)
        with self.assertRaises(Blocked):
            self.s.observe()
        self.assertIsNone(self.s.latest)

    def test_timeouts(self):
        self.io.misses = 2
        obs, _ = self.s.observe()
        self.assertEqual(obs.epoch, 2)
        self.io.misses = 5
        with self.assertRaises(Blocked):
            self.s.observe()
        self.assertEqual(self.io.misses, 2)
        self.assertIsNone(self.s.latest)

    def test_cancellation_mid_action(self):
        def cancel():
            if self.io.events:
                self.s.stop()
        with self.assertRaises(Blocked):
            self.s.dispatch(self.s.observe()[0], "click", (42, 32), cancel)
        self.assertEqual(len(self.io.events), 1)

    def test_independent_grants(self):
        for attr, kind, value in (("mouse", "click", (20, 20)), ("keyboard", "text", "noca")):
            io = Fake()
            setattr(io, attr, False)
            s = Session(io)
            with self.assertRaises(Blocked):
                s.dispatch(s.observe()[0], kind, value)
            self.assertFalse(io.events)

    def test_session_detection(self):
        self.assertEqual(session({"DISPLAY": ":1", "WAYLAND_DISPLAY": "wayland-0"}), "wayland")
        self.assertEqual(session({"DISPLAY": ":9", "XDG_SESSION_TYPE": "wayland"}), "wayland")
        self.assertEqual(session({"DISPLAY": ":1"}), "x11")
        self.assertEqual(session({}), "unknown")

    def test_redaction_and_interfaces(self):
        env = {"WAYLAND_DISPLAY": "secret", "XDG_CURRENT_DESKTOP": "private", "TOKEN": "password"}
        for distro in ("fedora", "arch", "ubuntu", "debian", "opensuse-leap", "linuxmint"):
            d = diagnose(env, lambda: {SC: {"AvailableSourceTypes": 1},
                                       RD: {"AvailableDeviceTypes": 2}}, distro)
            self.assertEqual(d["backend"], "portal")
            self.assertTrue(d["pointer_offered"] and not d["keyboard_offered"])
            self.assertNotIn("secret", str(d))
            self.assertNotIn("private", str(d))
            self.assertNotIn("password", str(d))
        self.assertFalse(diagnose(env, lambda: {}, "fedora")["monitor"])

    def test_native_x11_never_invokes_portal(self):
        def fail():
            self.fail("X11 must not query the portal")
        self.assertEqual(diagnose({"DISPLAY": ":5"}, fail, "arch")["backend"], "x11")
