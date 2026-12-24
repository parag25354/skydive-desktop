"""One approved monitor per connection. No action queue and no event replay."""
from dataclasses import dataclass
import math
from threading import Event, Lock
from time import monotonic


class Blocked(RuntimeError):
    """Only fixed, non-personal messages may reach the diagnostics UI."""


@dataclass(frozen=True)
class Display:
    node: int
    origin: tuple[int, int] | None
    size: tuple[int, int] | None
    serial: int | None = None
    rotation: int = 0

    def local(self, point, pixels):
        """Map a displayed, already oriented video frame to portal-local units."""
        if self.size is None or self.origin is None or self.rotation not in (0, 90, 180, 270):
            raise Blocked("Missing monitor geometry. Reconnect and select a whole monitor.")
        w, h = pixels
        width, height = self.size
        x, y = point
        if min(w, h, width, height) <= 0 or not (0 <= x < w and 0 <= y < h):
            raise Blocked("Point outside the approved stream.")
        # ScreenCast size is in compositor coordinates. PipeWire pixels may differ.
        if abs(w * height - h * width) > 2 * max(w, h, width, height):
            raise Blocked("Uncertain orientation or crop. Reconnect.")
        return ((x + 0.5) * width / w, (y + 0.5) * height / h)

    def desktop(self, point, pixels):
        return tuple(math.floor(p + o) for p, o in zip(self.local(point, pixels), self.origin))


@dataclass(frozen=True)
class Observation:
    epoch: int
    number: int
    timestamp: float
    display: Display
    pixels: tuple[int, int]


class Session:
    def __init__(self, transport):
        self.io = transport
        self.stopped = Event()
        self.busy = Lock()
        self.epoch = 0
        self.latest = None
        self.initial = transport.display
        self.shape = None
        self.number = 0

    def stop(self):
        if self.stopped.is_set():
            return
        self.stopped.set()
        self.latest = None
        self.epoch += 1
        self.io.close()

    def check(self):
        try:
            valid = not self.stopped.is_set() and self.io.valid() and self.io.display == self.initial
        except Exception:
            self.stop()
            raise Blocked('Session check failed. Reconnect.') from None
        if not valid:
            self.stop()
            raise Blocked("Sharing stopped, locked or changed. Reconnect and observe again.")

    def observe(self):
        with self.busy:
            self.latest = None
            for attempt in range(3):
                self.check()
                try:
                    image = self.io.frame()
                    break
                except TimeoutError:
                    self.epoch += 1
                    if attempt == 2:
                        self.stop()
                        raise Blocked("No fresh frame. Check PipeWire and reconnect.") from None
                except Exception:
                    self.stop()
                    raise
            self.check()
            if self.shape and self.shape != image.size:
                self.stop()
                raise Blocked("Stream dimensions changed. Reconnect.")
            self.shape = image.size
            self.number += 1
            self.latest = Observation(self.epoch, self.number, monotonic(), self.io.display, image.size)
            return self.latest, image

    def dispatch(self, seen, action, value, checkpoint=lambda: None):
        # Never wait in a queue behind another input or a capture.
        if not self.busy.acquire(False):
            raise Blocked("Busy. Take a new observation.")
        try:
            self.check()
            if seen is None or seen is not self.latest or seen.epoch != self.epoch or (
                seen.display != self.io.display or monotonic() - seen.timestamp > 2
            ):
                raise Blocked("Observation expired. Capture again.")
            self.latest = None
            if action == "center" and self.io.mouse and value is None:
                w, h = seen.pixels
                target = seen.display.local((w // 2, h // 2), seen.pixels)
                events = [("move", target)]
            elif action == "hover" and self.io.mouse:
                target = seen.display.local(value, seen.pixels)
                events = [("move", target)]
            elif action in ("press", "type") and self.io.keyboard and getattr(self.io, "control", False):
                from .skydive_control import KEYS, parse
                if action == "press" and value in KEYS.values():
                    codes = [value]
                elif action == "type" and isinstance(value, str):
                    try:
                        parse("type " + value)
                    except ValueError:
                        raise Blocked("Unsupported text.") from None
                    codes = list(map(ord, value))
                else:
                    raise Blocked("Unsupported input.")
                events = [("key", (code, state)) for code in codes for state in (1, 0)]
            elif action == "demo-text" and self.io.keyboard:
                from .kde_demo import valid_sample
                if not valid_sample(value):
                    raise Blocked("Only fictional demo values are allowed.")
                events = [("key", (ord(c), state)) for c in value for state in (1, 0)]
            elif action == "click" and self.io.mouse:
                position = seen.display.local(value, seen.pixels)
                events = [("move", position), ("button", (272, 1)), ("button", (272, 0))]
            elif action == "text" and self.io.keyboard and value == "noca":
                events = [("key", (ord(c), state)) for c in value for state in (1, 0)]
            else:
                raise Blocked("This action or grant is unavailable.")
            for kind, args in events:
                checkpoint()
                self.check()
                if monotonic() - seen.timestamp > 2:
                    raise Blocked("Input expired.")
                self.io.send(kind, *args)
        except Exception:
            # An acknowledgement can be lost after submission. Never replay.
            self.stop()
            raise
        finally:
            self.busy.release()
