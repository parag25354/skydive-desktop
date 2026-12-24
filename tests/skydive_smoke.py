"""Exercise a synthetic X11 desktop only under the disposable fixture launcher."""
import base64
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from time import sleep
from unittest.mock import Mock, patch

if os.environ.get("BRIDGE_CHILD") != str(os.getppid()) or not os.environ.get("DISPLAY", "").startswith(":"):
    sys.exit("Only run on the private test display.")

from noca_bridge.skydive_gui import QApplication, QImage, Window
from noca_bridge.portal import LockGuard


def call(name, **args):
    data = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    future = pool.submit(subprocess.check_output, [sys.executable, "-m", "noca_bridge.skydive", "mcp"],
                                     input=json.dumps(data).encode() + b"\n", timeout=9)
    while not future.done():
        QApplication.processEvents()
        sleep(0.005)
    return json.loads(future.result())["result"]


def check():
    app = QApplication([])
    assert call("skydive_view")["isError"]
    win = Window()
    win.listen()
    from PySide6.QtCore import QTimer
    def reject_unlimited():
        dialog = app.activeModalWidget()
        assert dialog.defaultButton().text().lower().find("cancel") >= 0
        accept = next(btn for btn in dialog.buttons() if "Accept" in btn.text())
        assert not accept.isEnabled() and not dialog.checkBox().isChecked()
        dialog.checkBox().click()
        assert accept.isEnabled()
        dialog.reject()
    QTimer.singleShot(10, reject_unlimited)
    assert not win.approve("Control", 0)
    assert not win.grant.remaining()
    win.approve = Mock(return_value=False)
    win.show()
    app.processEvents()
    app.processEvents()
    with patch("noca_bridge.portal.LockGuard", spec=LockGuard) as guard:
        guard.return_value.unlocked.return_value = True
        win.pick.click()
        assert win.live.isEnabled()
        win.live.click()
        assert not win.grant.remaining()
        win.approve.return_value = True
        win.duration.setCurrentIndex(win.duration.findData(15))
        win.live.click()
        assert 895 < win.grant.remaining() <= 900
        app.processEvents()
        assert win.pill.isVisible()
        win.showNormal()
        app.processEvents()
        assert not win.pill.isVisible() and win.power.isVisible()
        center = win.power.mapTo(win, win.power.rect().center())
        assert abs(center.x()-win.width()/2) < 2 and abs(center.y()-win.height()/2) < 22
        win.showMinimized()
        app.processEvents()
        assert win.pill.isVisible()
        frame = call("skydive_view")["content"][0]
        assert frame["mimeType"] == "image/jpeg"
        assert QImage.fromData(base64.b64decode(frame["data"])).size() == app.primaryScreen().size()
        guard.return_value.unlocked.return_value = False
        assert call("skydive_view")["isError"]
    from PIL import Image
    from noca_bridge.engine import Display
    from time import monotonic
    win.backend = "wayland"
    win.reset()
    with patch("noca_bridge.portal.Portal") as portal:
        transport = portal.return_value
        transport.display = Display(1, (0, 0), (310, 175))
        transport.valid.return_value = True
        transport.frame.side_effect = [Image.new("RGB", (310, 175), color)
                                       for color in ("red", "blue")]
        win.pick.click()
        deadline = monotonic() + 3
        while not win.live.isEnabled() and monotonic() < deadline:
            app.processEvents()
            sleep(0.01)
        assert win.live.isEnabled()
        assert portal.call_args.kwargs == {"capture_only": True}
        win.live.click()
        photo = call("skydive_view")["content"][0]
        assert QImage.fromData(base64.b64decode(photo["data"])).pixelColor(0, 0).blue() > 245
        win.stop.click()
        assert call("skydive_view")["isError"]
        assert transport.close.called
    with patch("noca_bridge.portal.Portal") as portal:
        transport = portal.return_value
        transport.display = Display(1, (0, 0), (310, 175))
        transport.valid.return_value = True
        transport.mouse = transport.keyboard = True
        transport.frame.return_value = Image.new("RGB", (310, 175), "red")
        win.control.click()
        deadline = monotonic() + 3
        while not win.live.isEnabled() and monotonic() < deadline:
            app.processEvents()
            sleep(.01)
        assert not win.once.isEnabled() and win.live.isEnabled()
        assert call("skydive_act", command="click 20 25")["isError"]
        win.live.click()
        assert "Control" in call("skydive_status")["content"][0]["text"]
        assert call("skydive_view")["content"][0]["type"] == "image"
        result = call("skydive_act", command="click 20 25")
        assert not result.get("isError") and result["content"][0]["type"] == "image"
        assert transport.send.call_count == 3
        assert not call("skydive_act", command="type chatgpt", returnFrame=False).get("isError")
        assert transport.send.call_count == 17
        win.pill.click()
        assert not win.pill.isVisible() and win.power.label == "OFF"
        assert call("skydive_act", command="enter")["isError"]
        assert transport.close.called
    sample = QImage(310, 175, QImage.Format_RGB32)
    sample.fill(0xff123456)
    app.clipboard().setImage(sample)
    win.paste.click()
    assert not win.live.isEnabled()
    assert call("skydive_view")["isError"]
    win.once.click()
    assert "One image" in call("skydive_status")["content"][0]["text"]
    result = call("skydive_view")["content"][0]
    assert QImage.fromData(base64.b64decode(result["data"])).size() == sample.size()
    assert call("skydive_view")["isError"]
    win.close()


if __name__ == "__main__":
    with ThreadPoolExecutor(1) as pool:
        check()
