import os
import unittest
from unittest.mock import patch
from threading import Event
from noca_bridge.engine import Blocked
from noca_bridge.portal import Portal, parse_stream, SC, RD
from noca_bridge.stream import Video, Gst, plugins


class PortalTests(unittest.TestCase):
    def test_ambiguous_target(self):
        for streams in ([], [(1, {}), (2, {})], [(11, {"source_type": 2})], [(0, {"source_type": 1})]):
            with self.assertRaises(Blocked):
                parse_stream(streams)
        monitor = parse_stream([(42, {"source_type": 1, "position": (-2160, 100),
                                     "size": (2160, 3840)})])
        self.assertEqual(monitor.desktop((0, 0), (2160, 3840)), (-2160, 100))

    def test_demo_email_releases_shift(self):
        portal = Portal.__new__(Portal)
        portal.handle = "/approved"
        portal.display = parse_stream([(12, {"source_type": 1})])
        events = []

        def send(iface, method, args, **kw):
            self.assertEqual(method, "NotifyKeyboardKeycode")
            events.append(args.unpack()[2:])

        portal.call = send
        portal.send("key", ord("@"), 1)
        portal.send("key", ord("@"), 0)
        self.assertEqual(events, [(42, 1), (3, 1), (3, 0), (42, 0)])

    def test_missing_portal(self):
        with patch.dict(os.environ, XDG_SESSION_TYPE="wayland"), patch(
                "noca_bridge.portal.portal_properties", return_value={}):
            with self.assertRaises(Blocked):
                Portal(Event())

    def test_methods_and_types(self):
        p = Portal.__new__(Portal)
        p.handle = "/approved"
        p.display = parse_stream([(12, {"source_type": 1})])
        calls = []
        p.call = lambda iface, method, args, **kw: calls.append((iface, method, args.get_type_string()))
        p.send("move", 1.5, 2.5)
        p.send("button", 272, 1)
        p.send("key", 110, 0)
        self.assertEqual(calls, [(RD, "NotifyPointerMotionAbsolute", "(oa{sv}udd)"),
                                 (RD, "NotifyPointerButton", "(oa{sv}iu)"),
                                 (RD, "NotifyKeyboardKeysym", "(oa{sv}iu)")])

    def test_real_video_conversion_with_padded_stride(self):
        plugins()
        v = Video.__new__(Video)
        v.fd = -1
        v.pipeline = Gst.parse_launch("videotestsrc pattern=red ! video/x-raw,format=RGB,"
                                      "width=319,height=180 ! appsink name=sink max-buffers=1 drop=true")
        v.sink = v.pipeline.get_by_name("sink")
        v.bus = v.pipeline.get_bus()
        try:
            v.pipeline.set_state(Gst.State.PLAYING)
            frame = v.read()
            self.assertEqual(frame.size, (319, 180))
            self.assertEqual(frame.getpixel((318, 179)), (255, 0, 0))
        finally:
            v.close()
