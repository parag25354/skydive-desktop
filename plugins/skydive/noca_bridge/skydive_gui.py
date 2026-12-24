"""The visible window is the only place a sharing grant can start."""
import math
import os
import signal
import time
from threading import Event, Lock

from PySide6.QtCore import QBuffer, QIODevice, QLockFile, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QImage, QPixmap, QPainter, QPen, QColor
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import (QApplication, QComboBox, QHBoxLayout, QLabel, QMessageBox, QCheckBox,
                               QPushButton, QVBoxLayout, QWidget, QStackedLayout)
from .doctor import session
from .engine import Blocked, Session
from .skydive import Grant, LIMIT, address, DURATIONS, duration
from .skydive_control import Control, parse


def jpeg(image):
    frame = image.scaledToWidth(1920, Qt.SmoothTransformation) if image.width() > 1920 else image
    if frame.height() > 1440:
        frame = frame.scaledToHeight(1440, Qt.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    if not frame.save(buffer, "JPEG", 88) or buffer.size() > LIMIT:
        raise Blocked("Try a smaller image.")
    return bytes(buffer.data())


class Monitor(QThread):
    ready = Signal(QImage)
    failed = Signal(str)
    acted = Signal(str)

    def __init__(self, control=False):
        super().__init__()
        self.control = control
        self._lock = Lock()
        self._command = None
        self._followup = False
        self._until = 0
        self.cancel = Event()
        self.wake = Event()

    def set_until(self, value):
        with self._lock:
            self._until = value

    def get_until(self):
        with self._lock:
            return self._until

    def enqueue(self, command, followup):
        with self._lock:
            self._command = command
            self._followup = followup
            self.wake.set()

    def request_frame(self):
        self.wake.set()

    def run(self):
        stream = None
        try:
            from .portal import Portal
            stream = Session(Portal(self.cancel, capture_only=not self.control))
            driver = Control()
            if self.control:
                if not stream.io.mouse or not stream.io.keyboard:
                    raise Blocked("Approve both pointer and keyboard for control.")
                stream.io.control = True

            def checkpoint():
                if self.cancel.is_set() or time.monotonic() >= self.get_until():
                    raise Blocked("Control stopped.")

            while not self.cancel.is_set():
                capture = True
                with self._lock:
                    command, self._command = self._command, None
                    followup, self._followup = self._followup, False
                    self.wake.clear()
                if command is not None:
                    checkpoint()
                    driver.apply(stream, command, checkpoint)
                    capture = followup
                    if capture:
                        if self.cancel.wait(0.09):
                            break
                        checkpoint()
                    else:
                        self.acted.emit("Done")
                if capture:
                    _, image = stream.observe()
                    frame = QImage(image.tobytes(), image.width, image.height,
                                   image.width * 3, QImage.Format_RGB888).copy()
                    if self.control and self.get_until():
                        checkpoint()
                        frame = frame.scaled(1280, 960, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                        driver.remember(image, (frame.width(), frame.height()))
                    self.ready.emit(frame)
                while not self.wake.wait(0.15):
                    stream.check()
                    with self._lock:
                        if self._command is not None:
                            break
        except Blocked as exc:
            self.failed.emit(str(exc))
        except Exception:
            self.failed.emit("Capture unavailable. Check the desktop portal or paste an image.")
        finally:
            if stream:
                stream.stop()


class Power(QPushButton):
    """A local stop switch. Only the user can start the approval flow."""
    def __init__(self, parent=None, flags=Qt.Widget):
        super().__init__("", parent, flags)
        self.setFixedSize(84, 84)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.update_state("OFF", 0)

    def update_state(self, label, progress):
        self.label, self.progress = label, progress
        self.setAccessibleName("Stop sharing" if progress else "Open screen picker")
        self.setToolTip("Stop sharing" if progress else "Choose a monitor")
        self.update()

    def hitButton(self, pos):
        return (pos.x() - 42)**2 + (pos.y() - 42)**2 <= 42**2

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        active = self.progress > 0
        color = QColor("#4ade80" if active else "#ff626c")
        painter.setBrush(QColor("#0c271b" if active else "#301319"))
        painter.setPen(QPen(QColor("#235439") if active else color, 3))
        painter.drawEllipse(4, 4, 76, 76)
        painter.setPen(QPen(color, 3, Qt.SolidLine, Qt.RoundCap))
        if active:
            painter.drawArc(4, 4, 76, 76, 90*16, -int(5760*self.progress))
            painter.setBrush(QColor("#ff626c"))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(36, 20, 12, 12, 2, 2)
        else:
            painter.drawArc(33, 17, 18, 18, 50*16, 260*16)
            painter.drawLine(42, 15, 42, 25)
        font = painter.font()
        font.setPixelSize(12)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(2, 38, 80, 20, Qt.AlignCenter, self.label)


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.grant = Grant()
        self.worker = self.screen = self.guard = self.frame = self.pending = None
        self.private_until = 0
        self.setWindowTitle("Skydive  ·  Linux screen sharing")
        self.resize(600, 548)
        self.setStyleSheet("""
            QWidget {background:#090a0d;color:#f6f7fb;font:14px sans-serif}
            QLabel#title {font-size:26px;font-weight:700}
            QLabel#status {color:#ff787e;font-weight:600}
            QLabel#status[phase="preview"] {color:#f3c878}
            QLabel#status[phase="live"] {color:#4ade80}
            QWidget#preview {background:#111419;border:1px solid #292e37;
                            border-radius:12px;color:#adb6c4}
            QPushButton,QComboBox {background:#20242c;border-radius:8px;
                                   padding:11px 14px;font-weight:600}
            QPushButton:hover {background:#323744}
            QPushButton#share {background:#4ade80;color:#06190d}
            QPushButton#stop {background:#50181f;color:#ff969d}
            QPushButton:disabled,QPushButton#share:disabled,QPushButton#stop:disabled
                {background:#17191f;color:#737987}
        """)
        body = QVBoxLayout(self)
        body.setContentsMargins(22, 20, 22, 20)
        body.setSpacing(12)
        top = QHBoxLayout()
        title = QLabel("Skydive")
        title.setObjectName("title")
        self.power = Power(self)
        self.power.clicked.connect(self.toggle)
        top.addWidget(title)
        top.addStretch()
        self.status = QLabel("Sharing off")
        self.status.setObjectName("status")
        top.addWidget(self.status)
        body.addLayout(top)
        stage = QWidget()
        stage.setObjectName("preview")
        stage.setMinimumSize(300, 175)
        self.pages = QStackedLayout(stage)
        self.pages.setContentsMargins(4, 4, 4, 4)
        center = QWidget()
        center.setStyleSheet("background:transparent;color:#bbc2cf")
        ring = QVBoxLayout(center)
        ring.setContentsMargins(14, 8, 14, 8)
        ring.setSpacing(10)
        ring.addStretch()
        ring.addWidget(self.power, 0, Qt.AlignCenter)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignCenter)
        ring.addWidget(self.message)
        ring.addStretch()
        self.pages.addWidget(center)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet("background:transparent")
        self.preview.setMinimumSize(1, 1)
        self.pages.addWidget(self.preview)
        body.addWidget(stage, 1)
        self.note = QLabel("Frames requested by Codex enter your chat. Anyone running as your Linux user can also read an active share.")
        self.note.setWordWrap(True)
        body.addWidget(self.note)
        sources = QHBoxLayout()
        self.backend = session(os.environ)
        self.screens = QComboBox()
        if self.backend == "x11" and QApplication.platformName() == "xcb":
            for screen in QApplication.screens():
                self.screens.addItem(screen.name(), screen)
                screen.geometryChanged.connect(self.changed)
            QApplication.instance().screenAdded.connect(self.changed)
            QApplication.instance().screenRemoved.connect(self.changed)
            sources.addWidget(self.screens)
        self.pick = QPushButton("Select monitor")
        self.pick.clicked.connect(self.select)
        sources.addWidget(self.pick)
        self.control = QPushButton("Share + control")
        self.control.clicked.connect(lambda: self.select(control=True))
        if self.backend == "wayland":
            sources.addWidget(self.control)
        else:
            self.control.hide()
        self.paste = QPushButton("Paste screenshot")
        self.paste.clicked.connect(self.clipboard)
        sources.addWidget(self.paste)
        body.addLayout(sources)
        limits = QHBoxLayout()
        self.limit_label = QLabel("Session limit")
        limits.addWidget(self.limit_label)
        limits.addStretch()
        self.duration = QComboBox()
        for minutes in DURATIONS:
            self.duration.addItem(duration(minutes) if minutes else "Unlimited (own risk)", minutes)
        limits.addWidget(self.duration)
        body.addLayout(limits)
        buttons = QHBoxLayout()
        self.once = QPushButton("Share once")
        self.once.clicked.connect(self.single)
        self.live = QPushButton("Start sharing")
        self.live.setObjectName("share")
        self.live.clicked.connect(self.share)
        self.stop = QPushButton("Stop")
        self.stop.setObjectName("stop")
        self.stop.clicked.connect(lambda: self.reset())
        for button in (self.once, self.live, self.stop):
            buttons.addWidget(button)
        body.addLayout(buttons)
        self.setup_widgets = [self.pick, self.paste, self.limit_label, self.duration,
                              self.once, self.live, self.stop]
        if self.backend == "wayland":
            self.setup_widgets.append(self.control)
        if self.screens.count():
            self.setup_widgets.append(self.screens)
        self.reset()
        self.pill = Power(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.pill.setAttribute(Qt.WA_ShowWithoutActivating)
        self.pill.setWindowTitle("Skydive · Stop sharing")
        self.pill.clicked.connect(lambda: self.reset())
        self.pill.installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(200)

    def listen(self):
        path = address()
        self.lock = QLockFile(path + ".lock")
        if not self.lock.tryLock(0):
            raise OSError("Skydive is already open.")
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        QLocalServer.removeServer(path)
        if not self.server.listen(path):
            raise OSError("Cannot open the local socket.")
        self.server.newConnection.connect(self.accept)

    def accept(self):
        client = self.server.nextPendingConnection()
        def disconnected():
            if self.pending is client:
                self.pending = None
                self.reset("Reader disconnected.")
            client.deleteLater()
        client.disconnected.connect(disconnected)
        timeout = QTimer(client)
        timeout.setSingleShot(True)
        timeout.timeout.connect(lambda: client.abort())
        timeout.start(6500)
        client.setReadBufferSize(96)
        client.readyRead.connect(lambda: self.handle(client))
        if client.canReadLine():
            self.handle(client)

    def handle(self, client):
        if not client.canReadLine():
            if client.bytesAvailable() >= 96:
                self.respond(client, b"Invalid action")
            return
        op = bytes(client.readLine())
        if op.startswith((b"act ", b"run ")):
            if (not self.grant.control or not self.grant.remaining() or self.pending is not None
                    or not self.worker or self.worker.cancel.is_set() or not self.worker.control):
                self.respond(client, b"Control unavailable")
                return
            try:
                command = op[4:-1].decode("ascii")
                parse(command)
            except ValueError:
                self.respond(client, b"Invalid action")
                return
            self.pending = client
            self.worker.enqueue(command, op.startswith(b"run "))
        elif op == b"panel\n":
            self.showNormal()
            self.raise_()
            self.activateWindow()
            self.respond(client, b"Panel open")
        elif op == b"stop\n":
            self.reset()
            self.respond(client, b"Stopped")
        elif op == b"status\n":
            self.respond(client, self.grant.status().encode())
        elif op == b"view\n" and self.grant.remaining() and self.pending is None:
            if self.grant.image:
                data = self.grant.take(None)
                self.reset()
                self.respond(client, data)
            elif self.worker:
                self.pending = client
                self.worker.request_frame()
            else:
                try:
                    self.respond(client, self.grant.take(lambda: jpeg(self.grab_monitor())))
                except Exception:
                    self.reset("Monitor unavailable. Paste a screenshot instead.")
                    self.respond(client)
        else:
            self.respond(client)

    def respond(self, client, data=None):
        if client.isValid():
            client.write(data or b"off")
            client.disconnectFromServer()

    def release(self):
        if self.pending is not None:
            client, self.pending = self.pending, None
            self.respond(client)
        if self.worker:
            self.worker.cancel.set()
            self.worker.wake.set()
        if self.guard:
            self.guard.close()
        self.guard = self.screen = None

    def reset(self, message="Choose one monitor or paste an image to preview it here."):
        if hasattr(self, "pill"):
            self.pill.hide()
        if self.isMinimized() and self.grant.until:
            self.showNormal()
        self.power.update_state("OFF", 0)
        for widget in self.setup_widgets:
            widget.show()
        self.duration.setEnabled(True)
        self.duration.setCurrentIndex(0)
        self.note.setText("Frames requested by Codex enter your chat. Programs running as your user can read an active share.")
        self.grant.clear()
        self.private_until = 0
        self.release()
        self.frame = None
        self.set_status("Sharing off", "off")
        self.pages.setCurrentIndex(0)
        self.preview.clear()
        self.message.setText(message)
        self.control.setEnabled(self.worker is None and self.backend == "wayland")
        self.live.setText("Start sharing")
        self.pick.setEnabled(self.worker is None and (self.backend == "wayland" or self.screens.count() > 0))
        self.screens.setEnabled(True)
        self.paste.setEnabled(True)
        self.once.setEnabled(False)
        self.live.setEnabled(False)
        self.stop.setEnabled(False)

    def changed(self, *_):
        if self.screen:
            self.reset("Displays changed. Reopen Skydive.")
        self.screens.clear()
        self.pick.setEnabled(False)

    def select(self, control=False):
        limit = self.duration.currentIndex()
        self.reset("Choose a monitor in the desktop dialog.")
        self.duration.setCurrentIndex(limit)
        self.private_until = time.monotonic() + 120
        self.stop.setEnabled(True)
        self.pick.setEnabled(False)
        self.control.setEnabled(False)
        self.screens.setEnabled(False)
        self.set_status("Private preview", "preview")
        self.power.update_state("CANCEL", 1)
        if self.backend == "wayland":
            self.worker = Monitor(control)
            self.worker.acted.connect(self.acted)
            self.worker.ready.connect(self.received)
            self.worker.failed.connect(self.failure)
            self.worker.finished.connect(self.finished)
            self.worker.start()
        elif self.backend == "x11" and self.screens.currentData():
            try:
                from .portal import LockGuard
                self.guard = LockGuard()
                self.screen = self.screens.currentData()
                self.show_frame(self.grab_monitor())
            except Exception:
                self.reset("Cannot verify an unlocked X11 monitor. Paste an image instead.")
        else:
            self.reset("Paste a screenshot from your desktop.")

    def grab_monitor(self):
        if not self.guard.unlocked() or self.screen not in QApplication.screens():
            raise Blocked("Monitor unavailable.")
        image = self.screen.grabWindow(0).toImage()
        if image.isNull() or not self.guard.unlocked():
            raise Blocked("Monitor unavailable.")
        return image

    def received(self, image):
        if not self.worker or self.worker.cancel.is_set():
            return
        if self.pending is not None:
            client, self.pending = self.pending, None
            try:
                self.respond(client, self.grant.take(lambda: jpeg(image)))
            except Blocked:
                self.respond(client)
                self.reset("Try a smaller image.")
        elif self.private_until:
            self.show_frame(image)

    def acted(self, result):
        if self.pending is not None and self.grant.control and self.grant.remaining():
            client, self.pending = self.pending, None
            self.respond(client, result.encode())

    def failure(self, message):
        if self.worker and not self.worker.cancel.is_set():
            self.reset(message)

    def finished(self):
        self.worker.deleteLater()
        self.worker = None
        if not self.private_until and not self.grant.remaining():
            self.pick.setEnabled(self.backend == "wayland")
            self.control.setEnabled(self.backend == "wayland")

    def clipboard(self):
        limit = self.duration.currentIndex()
        self.reset()
        self.duration.setCurrentIndex(limit)
        image = QApplication.clipboard().image()
        if image.isNull():
            self.reset("Copy a screenshot first, then click Paste screenshot.")
            return
        self.private_until = time.monotonic() + 120
        self.show_frame(image)

    def show_frame(self, image):
        try:
            self.frame = jpeg(image)
        except Blocked:
            self.reset("Try a smaller image.")
            return
        self.pages.setCurrentIndex(1)
        self.preview.setPixmap(QPixmap.fromImage(image).scaled(
            self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.set_status("Private preview", "preview")
        self.power.update_state("CANCEL", 1)
        if self.worker and self.worker.control and not self.worker.cancel.is_set():
            self.set_status("Control pending", "preview")
            self.live.setText("Review control")
            self.preview.setToolTip("Stop sharing from KDE or the Stop button.")
            self.note.setText("Allow mouse clicks and typing across your desktop. Any process running as your user can send input and read frames during this share.")
        else:
            self.once.setEnabled(True)
        self.live.setEnabled(bool(self.screen or self.worker and not self.worker.cancel.is_set()))
        self.stop.setEnabled(True)

    def set_status(self, label, phase):
        self.status.setText(label)
        if self.status.property("phase") != phase:
            self.status.setProperty("phase", phase)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)

    def toggle(self):
        if self.grant.until or self.private_until:
            self.reset()
        elif self.pick.isEnabled():
            self.pick.click()

    def approve(self, mode, minutes):
        box = QMessageBox(self)
        box.setWindowTitle("Skydive · Confirm sharing")
        box.setText(f"{mode}  ·  {duration(minutes)}" if minutes is not None else "Share this image once?")
        message = "Codex can request images that enter your chat. Programs running as your Linux user can also read this share."
        if mode == "Control":
            message += " Mouse clicks and typing can affect any focused app, even on other displays."
        if minutes == 0:
            message += " There is no timer. Access continues until stopped, the desktop locks or the session ends."
        box.setInformativeText(message)
        yes = box.addButton("Accept and start", QMessageBox.AcceptRole)
        cancel = box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        if minutes == 0:
            check = QCheckBox("I accept the risk of unlimited sharing.")
            box.setCheckBox(check)
            yes.setEnabled(False)
            check.toggled.connect(yes.setEnabled)
        box.exec()
        return box.clickedButton() == yes and (minutes != 0 or check.isChecked())

    def single(self):
        if (not self.frame or not self.approve("One image", None) or not self.frame
                or time.monotonic() >= self.private_until):
            return
        self.grant.allow(self.frame)
        self.release()
        self.active("One image ready for Codex")

    def share(self):
        minutes = self.duration.currentData()
        control = bool(self.worker and self.worker.control)
        if not self.live.isEnabled() or not self.approve("Control" if control else "View only", minutes):
            return
        if (not self.live.isEnabled() or not self.private_until or time.monotonic() >= self.private_until
                or self.duration.currentData() != minutes or self.worker and self.worker.cancel.is_set()):
            return
        self.grant.allow(control=control, minutes=minutes)
        if control:
            self.worker.set_until(self.grant.until)
        self.active("Click the circle to stop sharing.")
        self.showMinimized()
        self.sync_indicator()

    def active(self, message):
        self.private_until = 0
        self.frame = None
        self.pages.setCurrentIndex(0)
        self.preview.clear()
        self.message.setText(message)
        self.duration.setEnabled(False)
        if not self.grant.image:
            for widget in self.setup_widgets:
                widget.hide()
        for button in (self.once, self.live, self.pick, self.control, self.paste):
            button.setEnabled(False)
        self.tick()

    def tick(self):
        if self.guard and not self.guard.unlocked():
            self.reset("Desktop locked or disconnected.")
        elif self.grant.until:
            if self.grant.remaining():
                self.set_status("One image ready" if self.grant.image else "Control live" if self.grant.control else "Sharing live", "live")
                left = self.grant.remaining()
                if math.isinf(left):
                    label, fraction = "LIVE ∞", 1
                else:
                    seconds = math.ceil(left)
                    label = f"{seconds//60:02d}:{seconds%60:02d}"
                    fraction = left / self.grant.seconds
                self.power.update_state(label, fraction)
                self.pill.update_state(label, fraction)
            else:
                self.reset("Sharing expired.")
        elif self.private_until and time.monotonic() >= self.private_until:
            self.reset("Preview expired.")

    def sync_indicator(self):
        if hasattr(self, "pill"):
            floating = self.isVisible() and self.isMinimized() and self.grant.remaining() > 0
            self.pill.setVisible(floating)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.WindowStateChange:
            self.sync_indicator()

    def eventFilter(self, target, event):
        if target is getattr(self, "pill", None) and event.type() == event.Type.Close:
            self.reset()
        return super().eventFilter(target, event)

    def closeEvent(self, event):
        self.reset()
        if self.worker and not self.worker.wait(4000):
            event.ignore()
            QTimer.singleShot(300, self.close)
            return
        if hasattr(self, "server"):
            self.server.close()
        event.accept()


def run(control=False):
    app = QApplication([])
    window = Window()
    try:
        window.listen()
    except OSError as error:
        print(error)
        return 1
    signal.signal(signal.SIGINT, lambda *_: window.close())
    signal.signal(signal.SIGTERM, lambda *_: window.close())
    window.show()
    if control and window.backend == "wayland":
        QTimer.singleShot(350, window.control.click)
    return app.exec()
