"""One fixed, locally observed Plasma task. No browser driver or agent endpoint."""
from ctypes import CDLL, c_void_p, c_char_p, c_int, c_float, byref
from ctypes.util import find_library
from pathlib import Path
from secrets import choice
import re
from time import monotonic

from PIL import Image, ImageOps

from .engine import Blocked

LABELS = ("firstname", "lastname", "email", "address", "city")


def values():
    return (choice(("mira", "tess", "nico")), choice(("vale", "pike", "lake")),
            choice(("demo24", "demo56", "demo72")) + "@example.com",
            choice(("24 maple lane", "72 oak lane", "56 pine road")),
            choice(("mistvale", "pinewick", "oakbay")))


def valid_sample(value):
    return isinstance(value, str) and bool(re.fullmatch(
        r"(?:mira|tess|nico|vale|pike|lake|demo(?:24|56|72)@example[.]com|"
        r"24 maple lane|72 oak lane|56 pine road|mistvale|pinewick|oakbay)", value))


class Reader:
    """Local English OCR. Keep only the current word boxes in memory."""
    def __init__(self):
        library = find_library("tesseract") or "libtesseract.so.5.5"
        try:
            lib = CDLL(library)
        except OSError:
            raise Blocked("Install Tesseract and the English language pack first.") from None
        self.lib = lib
        for method in ("TessBaseAPICreate", "TessBaseAPIGetIterator",
                       "TessResultIteratorGetPageIterator", "TessResultIteratorGetUTF8Text"):
            getattr(lib, method).restype = c_void_p
        lib.TessResultIteratorConfidence.restype = c_float
        self.api = c_void_p(lib.TessBaseAPICreate())
        if not self.api or lib.TessBaseAPIInit3(self.api, None, b"eng"):
            self.close()
            raise Blocked("English text recognition unavailable.")
        lib.TessBaseAPISetVariable(self.api, b"debug_file", b"/dev/null")
        lib.TessBaseAPISetPageSegMode(self.api, 11)

    def close(self):
        if self.api:
            self.lib.TessBaseAPIDelete(self.api)
            self.api = None

    def words(self, image, box):
        view = image.crop(box).convert("L")
        if sum(view.histogram()[:110]) > view.width * view.height * 0.6:
            view = ImageOps.invert(view)
        scale = 2 if view.width < 1800 else 1
        if scale == 2:
            view = view.resize((view.width * scale, view.height * scale), Image.Resampling.BICUBIC)
        raw = view.tobytes()
        lib = self.lib
        lib.TessBaseAPISetImage(self.api, raw, *view.size, 1, view.width)
        iterator = None
        result = []
        try:
            if lib.TessBaseAPIRecognize(self.api, None):
                raise Blocked("Cannot verify the selected desktop.")
            iterator = c_void_p(lib.TessBaseAPIGetIterator(self.api))
            if not iterator:
                return []
            page = c_void_p(lib.TessResultIteratorGetPageIterator(iterator))
            level = 3  # RIL_WORD
            while True:
                loc = [c_int() for _ in range(4)]
                if (lib.TessResultIteratorConfidence(iterator, level) >= 35 and
                        lib.TessPageIteratorBoundingBox(page, level, *(byref(i) for i in loc))):
                    ptr = c_void_p(lib.TessResultIteratorGetUTF8Text(iterator, level))
                    if ptr:
                        try:
                            word = c_char_p(ptr.value).value.decode("utf8", "replace").lower()
                        finally:
                            lib.TessDeleteText(ptr)
                        x,y,r,b = [v.value//scale for v in loc]
                        result.append((word, x+box[0], y+box[1], r-x, b-y))
                if not lib.TessResultIteratorNext(iterator, level):
                    break
        finally:
            if iterator:
                lib.TessResultIteratorDelete(iterator)
            lib.TessBaseAPIClear(self.api)
        return result


def panel_icon(image):
    """Find the unique Brave application icon along an outer Plasma panel."""
    import numpy as np
    from scipy.ndimage import label, find_objects, binary_closing
    icon = next((p for p in (Path("/usr/share/icons/hicolor/48x48/apps/brave-browser.png"),
                             Path("/opt/brave.com/brave/product_logo_48.png")) if p.is_file()), None)
    if not icon:
        raise Blocked("The local Brave icon is unavailable. Check the native Brave package.")
    w, h = image.size
    # Search only the outer panel strips. Group neighboring teeth of the logo
    # even when Plasma has downscaled the white lines to subpixel widths.
    strips = [(0, 0, w, round(h*.09)), (0, round(h*.91), w, h),
              (0, 0, round(w*.06), h), (round(w*.94), 0, w, h)]
    with Image.open(icon) as art:
        template = art.convert("RGBA")
    refs = []
    for size in range(16, 105, 2):
        thumb = template.resize((size, size)).resize((24,24))
        ref = np.asarray(thumb, dtype=np.int16)
        use = ref[:,:,3] >= 207
        refs.append((size, ref[:,:,:3][use], use))
    points = set()
    for bounds in strips:
        strip = np.asarray(image.crop(bounds),dtype=np.int16)
        red, green, blue = strip.transpose(2,0,1)
        mask = (red>156) & (red-green>69) & (red-blue>100) & (green<165)
        components, _ = label(binary_closing(mask, structure=np.ones((3,3),bool)))
        for part in find_objects(components):
            if part is None:
                continue
            sy, sx = part
            width, height = sx.stop-sx.start, sy.stop-sy.start
            if not (14<=width<=104 and 15<=height<=104 and .58<width/height<1.31):
                continue
            cx = bounds[0]+(sx.start+sx.stop)//2
            cy = bounds[1]+(sy.start+sy.stop)//2
            for size, target, use in refs:
                if size<max(width,height)-3 or size>max(width,height)*1.33+3:
                    continue
                for dx in (-1,0,1):
                    for dy in (-1,0,1):
                        x, y = cx-size//2+dx, cy-size//2+dy
                        view = image.crop((x,y,x+size,y+size)).resize((24,24))
                        rgb = np.asarray(view, dtype=np.int16)[use]
                        error = abs(rgb-target).mean()
                        if error < 33:
                            points.add((cx,cy))
    if not points:
        raise Blocked("Brave icon unavailable. Show the full KDE panel on the chosen monitor and check the icon theme.")
    if len(points) != 1:
        raise Blocked("Multiple Brave icons are visible. Keep just one Brave window on the chosen panel.")
    return points.pop()


def address(reader, frame):
    w, h = frame.size
    words = reader.words(frame, (0, 0, w, min(h//4, 220)))
    for token, x, y, width, height in words:
        url = token.strip().removeprefix("https://").removeprefix("www.")
        if (url in {"formsmarts.com/registration-form-demo",
                    "formsmarts.com/registration-form-demo/",
                    "formsmarts.com/registration-form-demo#registration-form"}
                and x < w*.48 and 18 <= y <= min(160,h//5)):
            return x, y, width, height
    raise Blocked("Cannot verify formsmarts.com/registration-form-demo in the address bar. Check the active tab.")


def same_address(reader, frame, bar):
    x, y, width, height = bar
    region = (max(0,x-14),max(0,y-10),min(frame.width,x+width+15),y+height+11)
    words = reader.words(frame, region)
    for word, px, py, pw, ph in words:
        if abs(px-x) <= 3 and abs(py-y) <= 3 and abs(pw-width) <= 4 and abs(ph-height)<=3:
            url = word.strip().removeprefix("https://").removeprefix("www.")
            if url in {"formsmarts.com/registration-form-demo",
                       "formsmarts.com/registration-form-demo/",
                       "formsmarts.com/registration-form-demo#registration-form"}:
                return True
    return False


def fields(reader, frame, bar):
    """Require an ordered stack of labels and matching empty outlined inputs."""
    import numpy as np
    w, h = frame.size
    words = reader.words(frame, (0, bar[1]+bar[3]+8, w, h))
    groups = {}
    for word, x, y, width, height in words:
        key = re.sub("[^a-z]", "", word)
        if not key:
            continue
        for name in LABELS:
            if name == key:
                groups.setdefault(name, []).append((x,y,width,height))
        if key == "name":
            for prefix, px, py, pw, ph in words:
                if (prefix in ("first","last") and abs(py-y) < max(height,ph)*.5
                        and 0 <= x-px-pw <= 1.5*height):
                    groups.setdefault(prefix+"name", []).append((px,py,x+width-px,height))
    gray = np.asarray(frame.convert("L"), dtype=np.int16)
    found = []
    for name in LABELS:
        hits = groups.get(name, [])
        if len(hits) != 1:
            raise Blocked("Show the five labels from First Name to City. Adjust zoom or scrolling.")
        x, y, width, height = hits[0]
        if not 7 <= height <= 54:
            raise Blocked("Uncertain label size. Reset browser zoom.")
        boxes = set()
        for start, end in ((max(0,x-height*2), x+height*2),
                           (x+width+3, x+width+height*15)):
            for row in range(max(2,y-height*2), min(h-13,y+height*3)):
                line = gray[row, start:min(w,start+max(1100,height*44))]
                if len(line)<110:
                    continue
                edges = np.flatnonzero(abs(np.diff(line))>15)
                for j in edges[:10]:
                    left = int(j)+start+1
                    if left > end or left+110 >= w:
                        continue
                    if abs(int(gray[row,left])-int(gray[row,left+1]))>15:
                        continue
                    # Horizontal borders must span a complete input, with two vertical sides.
                    if np.ptp(gray[row,left+5:left+100]) > 12:
                        continue
                    if abs(int(gray[row,left+40])-int(gray[row+5,left+40])) < 15:
                        continue
                    limit = min(w-2,left+max(1000,55*height))
                    breaks = np.flatnonzero(abs(np.diff(gray[row,left+5:limit]))>15)
                    if not breaks.size or int(breaks[0])<108:
                        continue
                    right = left+5+int(breaks[0])+1
                    stops = np.flatnonzero(abs(gray[row+11:min(h,row+height*9),left+40]-gray[row,left+40])<12)
                    if not stops.size:
                        continue
                    bottom = row+11+int(stops[0])
                    if bottom-row<max(17,height*1.3) or right-left<height*8:
                        continue
                    inside = gray[row+4:bottom-3,left+6:right-6]
                    if not inside.size or np.ptp(inside)>12:
                        continue
                    if (min(abs(gray[(row+bottom)//2,left-2:left+3]-inside[0,0]).max(),
                            abs(gray[(row+bottom)//2,right-3:right+3]-inside[0,0]).max()) < 15
                            or np.ptp(gray[bottom,left+7:right-7])>14):
                        continue
                    if row<y+height and left<x+width:
                        continue
                    boxes.add((left,row,right,bottom))
        if not boxes:
            raise Blocked("Cannot verify five empty boxes. Keep empty fields visible at 100% zoom.")
        box=min(boxes, key=lambda b:abs(b[0]-x)+abs(b[1]-y-height))
        if found and (abs(box[0]-found[0][0])>10 or found[-1][3]>=box[1]):
            raise Blocked("Form order or alignment is uncertain. Stopped.")
        found.append(box)
    return found


def run(session, stop, log, reader_factory=Reader, *, foreground_only=False):
    """No user-supplied coordinates, text, navigation, Enter, or submit."""
    if not session.io.mouse or not session.io.keyboard:
        raise Blocked("Approve both mouse and keyboard in KDE for this test.")
    end = monotonic()+40
    def guard():
        if stop.is_set() or monotonic() > end:
            raise Blocked("Test stopped or timed out. Check the form.")
    def observe():
        guard()
        seen, image = session.observe()
        guard()
        return seen, image
    def wait():
        if stop.wait(.28):
            raise Blocked("Test stopped.")
    reader = reader_factory()
    try:
        # Let Plasma finish dismissing the sharing dialog before identifying the panel.
        if stop.wait(.55):
            raise Blocked("Demo cancelled.")
        seen, view = observe()
        try:
            bar = address(reader, view)
        except Blocked:
            if foreground_only:
                raise
            # Clicking again could minimize Brave. Only switch to Brave when
            # the demo is not already visible and the current desktop has
            # a uniquely recognizable taskbar icon.
            icon = panel_icon(view)
            session.dispatch(seen, "hover", icon, guard)
            wait()
            seen, view = observe()
            if panel_icon(view) != icon:
                raise Blocked("Brave moved or is obscured. Check the panel.")
            session.dispatch(seen, "click", icon, guard)
            log("Clicked the Brave panel icon through KDE")
            wait()
            seen, view = observe()
            bar = address(reader, view)
        else:
            log("The demo is visible. Keeping the current window open")
        boxes = fields(reader, view, bar)
        log("Recognized the demo address and five blank fields")
        for index, (box, value) in enumerate(zip(boxes, values())):
            left, top, right, bottom = box
            point = (left+min(45,(right-left)//3), (top+bottom)//2)
            session.dispatch(seen, "hover", point, guard)
            wait()
            seen, current = observe()
            if not same_address(reader,current,bar) or any(changed(view,current,b) for b in boxes[index:]):
                raise Blocked("Window or input target changed. Check the form.")
            session.dispatch(seen, "click", point, guard)
            wait()
            seen, focused = observe()
            if not same_address(reader,focused,bar) or not focused_blank(view,focused,box):
                raise Blocked("No visible focus change in the empty field. Stopped before typing.")
            session.dispatch(seen, "demo-text", value, guard)
            wait()
            seen, view = observe()
            if not same_address(reader,view,bar) or not verifies(reader,view,box,value):
                raise Blocked("Could not confirm the edit. No action was replayed.")
            log("Verified a fictional demo entry")
    finally:
        reader.close()


def changed(before, after, box):
    import numpy as np
    x,y,r,b = box
    if before.size != after.size:
        return True
    region = (max(0,x-24), max(0,y-19), min(before.width,r+16), min(before.height,b+10))
    a = np.asarray(before.crop(region).convert("L"), dtype=int)
    c = np.asarray(after.crop(region).convert("L"), dtype=int)
    return (abs(a-c)>18).mean()>.022


def focused_blank(before, after, box):
    import numpy as np
    x,y,r,b=box
    inner=(x+5,y+4,r-6,b-4)
    if min(r-x,b-y)<12:
        return False
    a=np.asarray(before.crop(inner).convert("L"),dtype=int)
    c=np.asarray(after.crop(inner).convert("L"),dtype=int)
    delta=abs(c-a)>24
    # A blinking caret must be visible near the left edge, inside the selected box.
    caret = delta[:, :max(8,(b-y)//2)]
    return (caret.sum(axis=0).max() >= max(5, (b-y)//5)
            and (caret.sum(axis=0)>0).sum() <= 4
            and delta[:, max(8,(b-y)//2):].sum() <= 12)


def verifies(reader, frame, box, value):
    x,y,r,b=box
    words=reader.words(frame,(x+2,y+2,r-2,b-2))
    return "".join(w[0] for w in words).replace(" ","").strip("|")==value.replace(" ","")



def run_interactive(foreground_only=False):
    from threading import Event
    from .doctor import diagnose
    from .engine import Session
    from .portal import Portal

    info = diagnose()
    if info.get("session") != "wayland" or info.get("desktop") != "KDE":
        raise Blocked("Use the test from your KDE Wayland session.")
    print("KDE will use the real pointer and try five fictional entries on the "
          "FormSmarts registration demo. No submission. Stop via the system sharing indicator.",
          flush=True)
    stop = Event()
    session = Session(Portal(stop, capture_only=False))
    try:
        run(session, stop, lambda msg: print(msg, flush=True), foreground_only=foreground_only)
        print("Verified five entries. Left the demo open without submitting.", flush=True)
    finally:
        stop.set()
        session.stop()
