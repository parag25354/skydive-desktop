"""Single-step desktop input for an explicitly approved live share."""
import re
from time import monotonic

from .engine import Blocked

KEYS = {"enter": 0xff0d, "tab": 0xff09, "backspace": 0xff08,
        "escape": 0xff1b, "down": 0xff54, "up": 0xff52}


def parse(command):
    if not isinstance(command, str):
        raise ValueError
    match = re.fullmatch(r"(click|move) ([0-9]{1,4}) ([0-9]{1,4})", command)
    if match:
        return match[1], (int(match[2]), int(match[3]))
    if re.fullmatch(r"type [a-z0-9 .@/_-]{1,64}", command):
        return "type", command[5:]
    if command in KEYS:
        return "press", KEYS[command]
    raise ValueError("Use click X Y, move X Y, type TEXT, enter, tab, backspace, escape, up or down.")


class Control:
    def __init__(self):
        self.reference = None
        self.deadline = 0

    def remember(self, image, size):
        self.reference = image
        self.size = size
        self.deadline = monotonic() + 45

    def apply(self, session, command, checkpoint):
        from PIL import ImageChops, ImageStat
        previous, self.reference = self.reference, None
        if previous is None or monotonic() >= self.deadline:
            raise Blocked("Read a fresh frame before acting.")
        action, value = parse(command)
        seen, current = session.observe()
        checkpoint()
        if current.size != previous.size or monotonic() >= self.deadline:
            raise Blocked("Display changed or frame expired.")
        if action in ("move", "click"):
            x, y = value
            w, h = self.size
            if x >= w or y >= h:
                raise Blocked("Target outside the shared image.")
            x, y = int((x + .5) * current.width / w), int((y + .5) * current.height / h)
            value = (x, y)
            region = (max(0, x-65), max(0, y-25), min(current.width, x+65), min(current.height, y+25))
            delta = ImageChops.difference(previous.crop(region), current.crop(region))
            if max(ImageStat.Stat(delta).mean) > 15:
                raise Blocked("Click target changed. Read the screen again.")
        else:
            delta = ImageChops.difference(previous.resize((160, 90)), current.resize((160, 90)))
            if max(ImageStat.Stat(delta).mean) > 5:
                raise Blocked("Screen changed. Read it again before typing.")
        session.dispatch(seen, "hover" if action == "move" else action, value, checkpoint)
