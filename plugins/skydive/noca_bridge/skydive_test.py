"""Verify real portal input exclusively inside a disposable local form."""
from threading import Event
from time import monotonic

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QVBoxLayout, QWidget
from .engine import Blocked, Session
from .kde_demo import values

COLORS = ("#28e2b7", "#71b5fa", "#facc77", "#d39bfd", "#fa8c99")


def locate(image, color):
    import numpy as np
    rgb = np.asarray(image, dtype=np.int16)
    target = np.array(list(bytes.fromhex(color[1:])), dtype=np.int16)
    mask = (abs(rgb[:, :, 0] - target[0]) < 9)
    for i in (1, 2):
        mask &= abs(rgb[:, :, i] - target[i]) < 9
    rows = np.flatnonzero(mask.sum(axis=1) > 240)
    if len(rows) < 2 or not 30 <= rows[-1] - rows[0] <= 220:
        raise Blocked("Keep the Skydive form fully visible on the chosen monitor.")
    y = int((rows[0] + rows[-1]) // 2)
    cols = np.flatnonzero(mask[y])
    if not len(cols) or not 250 <= cols[-1] - cols[0] <= 2200:
        raise Blocked("Field border hidden. Keep the form visible.")
    left, right = int(cols[0]), int(cols[-1])
    if not all(mask[r, left+12:right-12].mean() > .96 for r in (rows[0], rows[-1])):
        raise Blocked("Field obscured.")
    return (left + right) // 2, y


class Trial(QThread):
    done = Signal(str)

    def __init__(self):
        super().__init__()
        self.cancel = Event()
        self.clicked = [Event() for _ in COLORS]
        self.verified = [Event() for _ in COLORS]
        self.samples = values()
        self.expires = monotonic() + 90

    def guard(self):
        if self.cancel.is_set() or monotonic() >= self.expires:
            raise Blocked("Test stopped.")

    def run(self):
        connection = None
        try:
            from .portal import Portal
            connection = Session(Portal(self.cancel, capture_only=False))
            if not connection.io.mouse or not connection.io.keyboard:
                raise Blocked("Allow mouse and keyboard in the portal.")
            self.cancel.wait(.7)
            for i, color in enumerate(COLORS):
                self.guard()
                seen, image = connection.observe()
                point = locate(image, color)
                connection.dispatch(seen, "hover", point, self.guard)
                self.cancel.wait(.22)
                seen, image = connection.observe()
                if locate(image, color) != point:
                    raise Blocked("Form moved. Stopped.")
                connection.dispatch(seen, "click", point, self.guard)
                if not self.clicked[i].wait(1):
                    raise Blocked("The form did not receive the click.")
                seen, image = connection.observe()
                if locate(image, color) != point:
                    raise Blocked("Field moved. Stopped.")

                def focused():
                    self.guard()
                    if not self.clicked[i].is_set():
                        raise Blocked("Field lost focus.")

                connection.dispatch(seen, "demo-text", self.samples[i], focused)
                if not self.verified[i].wait(1):
                    raise Blocked("Could not verify the edit. Check the form.")
            result = "Verified all five fields. Control ended."
        except Blocked as exc:
            result = str(exc)
        except Exception as exc:
            result = f"Control stopped ({type(exc).__name__})."
        finally:
            if connection:
                connection.stop()
        self.done.emit(result)


class Field(QLineEdit):
    def __init__(self, trial, index):
        super().__init__()
        self.trial = trial
        self.index = index
        self.setStyleSheet(f"border:4px solid {COLORS[index]};background:#13161c;padding:9px")
        self.setFocusPolicy(Qt.ClickFocus)
        self.textChanged.connect(self.check)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == Qt.LeftButton and self.hasFocus() and not self.text():
            self.trial.clicked[self.index].set()

    def focusOutEvent(self, event):
        self.trial.clicked[self.index].clear()
        super().focusOutEvent(event)

    def check(self, text):
        expected = self.trial.samples[self.index]
        if self.trial.clicked[self.index].is_set() and not expected.startswith(text):
            print("Field", self.index+1, "differs at character", len(text), flush=True)
            self.trial.cancel.set()
        if text == expected:
            self.trial.verified[self.index].set()


def run():
    app = QApplication([])
    form = QWidget()
    form.setWindowTitle("Skydive · Local control test")
    form.setStyleSheet("QWidget{background:#090b10;color:#f2f5fa;font-size:16px}")
    layout = QVBoxLayout(form)
    layout.setContentsMargins(30, 25, 30, 25)
    trial = Trial()
    title = QLabel("Skydive   /   Mouse and keyboard")
    title.setStyleSheet("font-size:24px;font-weight:bold")
    layout.addWidget(title)
    label = QLabel("Choose this monitor. Keep this window visible.")
    layout.addWidget(label)
    for i, caption in enumerate(("First name", "Last name", "Email", "Street", "City")):
        layout.addWidget(QLabel(caption))
        layout.addWidget(Field(trial, i))
    progress = QLabel("Local test   ·   No submission")
    layout.addWidget(progress)
    form.resize(580, 610)
    app.setQuitOnLastWindowClosed(False)
    app.lastWindowClosed.connect(trial.cancel.set)
    timer = QTimer()
    def tick():
        if not form.isVisible():
            trial.cancel.set()
            if not trial.isRunning():
                app.quit()
        elif trial.isRunning():
            progress.setText("Local test   ·   " + str(sum(v.is_set() for v in trial.verified)) +
                             " of 5 verified" + " ." * (int(monotonic() * 5) % 4))
    timer.timeout.connect(tick)
    timer.start(180)
    def finish(message):
        print(sum(v.is_set() for v in trial.verified), "of 5.", message, flush=True)
        label.setText(message)
        progress.setText(f"{sum(v.is_set() for v in trial.verified)} of 5 verified   ·   Close to dismiss")
        QTimer.singleShot(9000, form.close)
    trial.done.connect(finish)
    form.show()
    QTimer.singleShot(400, trial.start)
    return app.exec()
