import unittest
from unittest.mock import Mock, patch
from noca_bridge.skydive import Grant, rpc


class Sharing(unittest.TestCase):
    def test_private_and_single(self):
        grant = Grant()
        capture = Mock()
        self.assertIsNone(grant.take(capture))
        grant.allow(b"preview")
        self.assertEqual(grant.take(capture), b"preview")
        self.assertIsNone(grant.take(capture))
        capture.assert_not_called()

    def test_timeout_during_request(self):
        grant = Grant()
        with patch("time.monotonic", return_value=10) as clock:
            grant.allow()

            def slow():
                clock.return_value = 311
                return b"late"

            self.assertIsNone(grant.take(slow))
            self.assertFalse(grant.remaining())

    def test_stop_and_expiry(self):
        grant = Grant()
        grant.allow()
        self.assertEqual(grant.take(lambda: b"live"), b"live")
        grant.clear()
        self.assertFalse(grant.remaining())
        with patch("time.monotonic", return_value=10) as clock:
            grant.allow(b"preview")
            clock.return_value += 120
            self.assertIsNone(grant.take(None))
            self.assertIsNone(grant.image)

    def test_mcp_input_requires_valid_action(self):
        self.assertIsNone(rpc({"method": "notifications/initialized"}))
        tools = rpc({"id": 1, "method": "tools/list"})["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["skydive_status", "skydive_view", "skydive_act", "skydive_panel", "skydive_stop"])
        with patch("noca_bridge.skydive.request", side_effect=OSError) as read:
            for params in ({"name": "start"}, {"name": "skydive_view", "arguments": {"monitor": 0}}):
                self.assertIn("error", rpc({"id": 2, "method": "tools/call", "params": params}))
            read.assert_not_called()
            result = rpc({"id": 3, "method": "tools/call", "params": {"name": "skydive_view"}})
            self.assertTrue(result["result"]["isError"])
            self.assertEqual(result["result"]["content"][0]["type"], "text")


class ControlTests(unittest.TestCase):
    def test_viewer_does_not_inherit_control(self):
        grant = Grant()
        grant.allow(control=True)
        self.assertTrue(grant.control)
        grant.allow()
        self.assertFalse(grant.control)
        grant.allow(b"preview", control=True)
        self.assertFalse(grant.control)

    def test_input_grammar(self):
        from noca_bridge.skydive_control import parse
        for command in ("click -1 2", "enter\ntab", "type a\nb", "type " + "a"*65, "ctrl", None):
            with self.assertRaises(ValueError):
                parse(command)

    def test_reference_consumed_and_changed_target_rejected(self):
        from PIL import Image
        from noca_bridge.engine import Blocked
        from noca_bridge.skydive_control import Control
        control = Control()
        transport = Mock()
        frame = Image.new("RGB", (1920, 1080), "black")
        transport.observe.return_value = (1, frame)
        control.remember(frame, (1280, 720))
        control.apply(transport, "click 554 364", lambda: None)
        self.assertEqual(transport.dispatch.call_args.args[2], (831, 546))
        with self.assertRaises(Blocked):
            control.apply(transport, "enter", lambda: None)
        control.remember(frame, (1280, 720))
        transport.observe.return_value = (2, Image.new("RGB", frame.size, "white"))
        with self.assertRaises(Blocked):
            control.apply(transport, "click 554 364", lambda: None)
        transport.dispatch.assert_called_once()


class Limits(unittest.TestCase):
    def test_local_timer_options(self):
        from noca_bridge.skydive import DURATIONS
        grant = Grant()
        with patch("time.monotonic", return_value=100) as clock:
            for minutes in DURATIONS:
                grant.allow(control=True, minutes=minutes)
                if minutes:
                    self.assertEqual(grant.remaining(), minutes*60)
                    clock.return_value += minutes*60
                    self.assertFalse(grant.remaining())
                else:
                    self.assertIn("Unlimited", grant.status())
                    grant.clear()
                    self.assertFalse(grant.remaining())
            for invalid in (True, -1, 1, 7, 0.0, None):
                with self.assertRaises(ValueError):
                    grant.allow(minutes=invalid)

    def test_chat_cannot_set_grant(self):
        with patch("noca_bridge.skydive.panel") as show:
            reply = rpc({"id": 4, "method":"tools/call", "params":{
                "name":"skydive_panel", "arguments":{"minutes":0, "control":True}}})
            self.assertIn("error", reply)
            show.assert_not_called()


class AppPanel(unittest.TestCase):
    def test_tool_resource(self):
        tools = rpc({"id": 1, "method": "tools/list"})["result"]["tools"]
        panel = next(t for t in tools if t["name"] == "skydive_panel")
        uri = panel["_meta"]["ui"]["resourceUri"]
        resource = rpc({"id": 2, "method":"resources/read", "params":{"uri":uri}})
        html = resource["result"]["contents"][0]["text"]
        self.assertIn("ui/initialize", html)
        self.assertNotIn("skydive_act", html)
        self.assertNotIn("skydive_view", html)
        self.assertIn("error", rpc({"id":3, "method":"resources/read", "params":{"uri":"file:///unavailable"}}))

    def test_no_input_replay_on_missing_image(self):
        with patch("noca_bridge.skydive.request", return_value=b"off") as send:
            data = rpc({"id":4,"method":"tools/call",
                        "params":{"name":"skydive_act","arguments":{"command":"enter"}}})
            self.assertTrue(data["result"]["isError"])
            send.assert_called_once_with("run enter")
