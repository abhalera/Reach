"""Reach for Windows. Qt owns the UI. A single worker owns the camera and input hook."""
import ctypes
import logging
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
import threading

import poc
from PySide6.QtCore import Qt, QTimer, QSettings, QRectF, QLockFile
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QShortcut, QKeySequence
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QHBoxLayout, QLabel, QMenu, QMessageBox, QPushButton,
    QDoubleSpinBox, QSystemTrayIcon, QVBoxLayout, QWidget,
)

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ["LOCALAPPDATA"]) / "ReachMouse"
ICON = str(ROOT / "reach.ico")
STYLE = """
QWidget {background:#101119;color:#f5f5fd;font:10pt 'Segoe UI';}
QLabel {background:transparent;}
QLabel#brand {font:700 18pt 'Segoe UI';}
QLabel#title {font:600 14pt 'Segoe UI';}
QLabel#small {color:#abb0c6;font:9pt 'Segoe UI';}
QLabel#tag {color:#b8aaff;font:700 9pt 'Segoe UI';}
QLabel#mode {background:#292738;color:#d6ceff;font-weight:600;border-radius:14px;padding:5px 14px;}
QFrame#panel {background:#1b1d29;border:1px solid #303243;border-radius:16px;}
QPushButton,QComboBox {background:#292c3d;border:1px solid #3c4054;border-radius:8px;padding:8px 13px;font-weight:600;}
QPushButton:hover,QComboBox:hover {background:#393c51;border-color:#777399;}
QPushButton:pressed {background:#46475c;}
QPushButton#main {background:#b4a2ff;color:#180f36;border-color:#b4a2ff;}
QPushButton#main:hover {background:#ccbfff;}
QPushButton#danger:enabled {background:#37232e;color:#ffabb6;border:1px solid #643446;}
QPushButton:disabled,QComboBox:disabled,QCheckBox:disabled {background:#202231;color:#81869b;border-color:#323443;}
QComboBox::drop-down {border:none;width:26px;}
QComboBox QAbstractItemView,QMenu {background:#242636;color:#ffffff;selection-background-color:#554394;padding:6px;}
QMenu::item {padding:7px 20px;}
QMenu::item:selected {background:#514281;}
QCheckBox {background:transparent;spacing:12px;padding:4px 0;}
QCheckBox::indicator {width:34px;height:20px;background:transparent;border:none;}
QToolTip {color:white;background:#242636;padding:5px;}
"""


def label(text, name=""):
    view = QLabel(text)
    view.setObjectName(name)
    view.setTextFormat(Qt.PlainText)
    return view


def button(text, callback, name=""):
    view = QPushButton(text)
    view.setObjectName(name)
    view.clicked.connect(callback)
    view.setCursor(Qt.PointingHandCursor)
    return view


def row(parent, *items):
    line = QHBoxLayout()
    line.setSpacing(10)
    for item in items:
        if item is None:
            line.addStretch()
        else:
            line.addWidget(item)
    parent.addLayout(line)
    return line


def card(parent, stretch=0):
    panel = QFrame()
    panel.setObjectName("panel")
    content = QVBoxLayout(panel)
    content.setContentsMargins(20, 19, 20, 19)
    content.setSpacing(12)
    parent.addWidget(panel, stretch)
    return content


class Choice(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#b5b6cd"), 1.6))
        p.translate(self.width()-17, self.height()//2)
        p.drawLine(-4, -2, 0, 2)
        p.drawLine(0, 2, 4, -2)
        p.end()


class Switch(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.translate(0, self.height()//2 - 10)
        if not self.isEnabled():
            p.setOpacity(.45)
        p.setBrush(QColor("#77e6cb" if self.isChecked() else "#484b61"))
        p.drawRoundedRect(0, 0, 34, 20, 10, 10)
        p.setBrush(QColor("#143b37" if self.isChecked() else "#f2f1ff"))
        p.drawEllipse(17 if self.isChecked() else 3, 3, 14, 14)
        p.end()


class Viewfinder(QWidget):
    image = None
    message = "Camera off"

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#10121d"))
        p.drawRoundedRect(self.rect(), 10, 10)
        if self.image is not None:
            size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
            rect = QRectF(0, 0, size.width(), size.height())
            rect.moveCenter(QRectF(self.rect()).center())
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(rect, self.image)
        else:
            p.translate(self.width()/2, self.height()/2 - 22)
            p.setPen(QPen(QColor("#3b3d57"), 1.4))
            for y in range(3):
                for x in range(7):
                    selected = (x, y) == (4, 1)
                    p.setBrush(QColor("#a68cff" if selected else "#25283a"))
                    p.drawRoundedRect(QRectF(-120+x*34+y*4, -46+y*32, 28, 26), 6, 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#71f0d0"))
            p.drawEllipse(QRectF(28, -7, 12, 12))
            p.setPen(QColor("#c3c6dc"))
            p.drawText(QRectF(-210, 62, 420, 30), Qt.AlignCenter, self.message)
        p.end()


class Session(threading.Thread):
    def __init__(self, args):
        super().__init__(daemon=True)
        self.args = args
        self.commands = SimpleQueue()
        self.stop = threading.Event()
        self.panic = threading.Event()
        self.visible = True
        self.latest = None
        self.error = ""

    def discard_commands(self):
        while not self.commands.empty():
            self.commands.get_nowait()

    def present(self, frame, state):
        self.latest = (frame if self.visible else None, state)
        try:
            return self.commands.get_nowait()
        except Empty:
            return -1

    def run(self):
        try:
            poc.main(self.args, self)
        except Exception as exc:
            logging.exception("Tracking session ended")
            self.error = str(exc)


class Window(QWidget):
    def __init__(self, data):
        super().__init__()
        self.data = data
        self.prefs = QSettings(str(data / "desktop.ini"), QSettings.IniFormat)
        self.session = None
        self.last = None
        self.exiting = False
        self.setWindowTitle("Reach")
        self.resize(1050, 675)
        self.setMinimumSize(880, 595)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 20, 26, 20)
        layout.setSpacing(18)
        mark = label("")
        mark.setPixmap(QIcon(ICON).pixmap(40, 40))
        self.mode = label("Camera off", "mode")
        self.camera = Choice()
        self.camera.addItems([f"Camera {i}" for i in range(8)])
        self.camera.setCurrentIndex(self.prefs.value("camera", 0, int))
        self.camera.setToolTip("Camera 0 tries your Logi C270 via FFmpeg first. Other indices use OpenCV.")
        self.connect_btn = button("Start camera", self.toggle_camera, "main")
        self.controls_btn = button("Controls", self.open_controls)
        self.controls_btn.setToolTip("Scroll and key bindings are editable while the camera is off.")
        row(layout, mark, label("Reach", "brand"), self.mode, None, self.camera, self.controls_btn, self.connect_btn)
        body = QHBoxLayout()
        body.setSpacing(18)
        layout.addLayout(body, 1)
        left = card(body, 1)
        self.title = label("Camera preview", "title")
        self.stats = label("","small")
        row(left, self.title, None, self.stats)
        self.view = Viewfinder()
        self.view.setMinimumSize(330, 190)
        left.addWidget(self.view, 1)
        self.hint = label("", "small")
        self.hint.setWordWrap(True)
        self.hint.setMinimumHeight(38)
        left.addWidget(self.hint)
        self.calibrate = button("Calibrate reach", self.calibration)
        self.pointer = button("Enable mouse    F3", lambda: self.send("m"), "main")
        self.panic_btn = button("Stop    F9", self.panic_stop, "danger")
        row(left, self.calibrate, None, self.panic_btn, self.pointer)
        right = card(body)
        right.parentWidget().setFixedWidth(294)
        self.import_btn = button("Import setup", self.import_setup)
        row(right, label("Tracking", "title"), None, self.import_btn)
        self.inputs = []
        def selector(title, options, callback):
            right.addWidget(label(title, "small"))
            box = Choice()
            box.addItems(options)
            box.activated.connect(callback)
            right.addWidget(box)
            self.inputs.append(box)
            return box
        self.tracker = selector("Tracking method", ["Nail dot", "Finger landmark"], lambda i: self.change("tracker", poc.TRACKERS[i], "l"))
        self.finger = selector("Pointer finger", [x.title() for x in poc.FINGERS], lambda i: self.change("finger", list(poc.FINGERS)[i], str(i+1)))
        self.preset = selector("Dot smoothing", [x[0].title() for x in poc.DOT_PRESETS], lambda i: self.change("dot_preset_idx", i, 1000+i))
        self.hand = Choice()
        self.hand.addItems(poc.HAND_MODES)
        self.hand.activated.connect(lambda i: self.change("hand", poc.HAND_MODES[i], "h"))
        self.inputs.append(self.hand)
        row(right, label("Pointer hand", "small"), None, self.hand)
        right.addStretch()
        for name, title, key in [("pinch_toggle", "Opposite-hand pinch", "p"), ("snap_enabled", "Snap to controls", "g"),
                                 ("rotate", "Rotate 180°", "r"), ("mirror", "Mirror horizontally", "f")]:
            box = Switch(title)
            box.clicked.connect(lambda value, n=name, k=key: self.change(n, value, k))
            setattr(self, name, box)
            self.inputs.append(box)
            right.addWidget(box)
        self.guide = label("", "small")
        row(layout, self.guide, None,
            button("Hide to tray", self.hide_to_tray), button("Quit", self.quit))
        self.tray = QSystemTrayIcon(QIcon(ICON), self)
        self.menu = QMenu(self)
        self.menu.addAction("Open Reach", self.restore)
        self.tray_cam = self.menu.addAction("Start camera", self.toggle_camera)
        self.tray_mode = self.menu.addAction("Enable mouse", lambda: self.send("m"))
        self.tray_stop = self.menu.addAction("Emergency stop    F9", self.panic_stop)
        self.menu.addSeparator()
        self.menu.addAction("Quit Reach", self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_click)
        self.tray.show()
        self.tray.messageClicked.connect(self.restore)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(33)
        self.shortcuts = {}
        for k in "12345hmlpg,.trf":
            shortcut = QShortcut(QKeySequence(k), self, activated=lambda code=k: self.hotkey(code))
            self.shortcuts[k.upper()] = shortcut
        QShortcut(QKeySequence("Esc"), self, activated=lambda: self.send(27))
        self.idle()
        self.update_guide()

    def control_values(self):
        keys = str(self.prefs.value("control_keys", "FDSAQ")).upper()
        if len(keys) != 5 or len(set(keys)) != 5 or any(k not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" for k in keys):
            keys = "FDSAQ"
        try:
            speed = min(3.0, max(.25, float(self.prefs.value("scroll_speed", 1.0))))
        except (TypeError, ValueError):
            speed = 1.0
        return {"speed": speed,
                "natural": self.prefs.value("natural_scroll", False, bool),
                "momentum": self.prefs.value("scroll_momentum", True, bool),
                "keys": keys}

    def update_guide(self):
        k = self.control_values()["keys"]
        self.guide.setText(f"{k[0]}  Left click / drag     {k[1]}  Right click     {k[2]}  Tap for middle / hold to scroll     Ctrl+{k[2]}  Zoom\n"
                           f"{k[3]}  Back     {k[4]}  Forward     Shift  Fine aim     F9  Emergency stop")

    def open_controls(self):
        if self.session:
            return
        current = self.control_values()
        dialog = QDialog(self)
        dialog.setWindowTitle("Scroll and key controls")
        dialog.setMinimumWidth(390)
        outer = QVBoxLayout(dialog)
        form = QFormLayout()
        form.setSpacing(10)
        speed = QDoubleSpinBox()
        speed.setRange(.25, 3.0)
        speed.setSingleStep(.25)
        speed.setDecimals(2)
        speed.setSuffix("×")
        speed.setValue(current["speed"])
        form.addRow("Scroll speed", speed)
        natural = Switch("Reverse scroll direction")
        natural.setChecked(current["natural"])
        form.addRow("Natural scroll", natural)
        momentum = Switch("Continue briefly after release")
        momentum.setChecked(current["momentum"])
        form.addRow("Momentum", momentum)
        names = ("Left click", "Right click", "Scroll / tap middle", "Back", "Forward")
        combos = []
        keys = current["keys"]
        for title, key in zip(names, keys):
            combo = Choice()
            combo.addItems(list("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
            combo.setCurrentText(key)
            combo.setToolTip("Choose a unique A–Z key. These settings are available while the camera is off.")
            combos.append(combo)
            form.addRow(title, combo)
        outer.addLayout(form)
        note = label("Use five different letters. In mouse mode, Ctrl + your scroll key controls zoom and replaces that app shortcut.", "small")
        note.setWordWrap(True)
        outer.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        save_button = buttons.button(QDialogButtonBox.Save)
        def accept_unique_keys():
            if len({box.currentText() for box in combos}) != 5:
                note.setText("Each action needs a different A–Z letter.")
                return
            dialog.accept()
        save_button.clicked.connect(accept_unique_keys)
        buttons.rejected.connect(dialog.reject)
        outer.addWidget(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        chosen = "".join(box.currentText() for box in combos)
        self.prefs.setValue("scroll_speed", speed.value())
        self.prefs.setValue("natural_scroll", natural.isChecked())
        self.prefs.setValue("scroll_momentum", momentum.isChecked())
        self.prefs.setValue("control_keys", chosen)
        self.update_guide()

    def reload(self):
        self.cfg = poc.load_config()
        self.sync(self.cfg["hand"], self.cfg["finger"], self.cfg["tracker"], self.cfg["dot_preset_idx"],
                  self.cfg["pinch_toggle"], self.cfg["snap_enabled"],
                  self.prefs.value("rotate", True, bool), self.prefs.value("mirror", False, bool))

    def sync(self, hand, finger, tracker, preset, pinch, snap, rotate, mirror):
        self.hand.setCurrentText(hand)
        self.finger.setCurrentText(finger.title())
        self.tracker.setCurrentIndex(poc.TRACKERS.index(tracker))
        self.preset.setCurrentIndex(preset)
        self.preset.setEnabled(tracker == "dot" and self.tracker.isEnabled())
        for box, value in zip((self.pinch_toggle, self.snap_enabled, self.rotate, self.mirror), (pinch, snap, rotate, mirror)):
            box.setChecked(value)
        for name, value in (("rotate",rotate), ("mirror",mirror)):
            if self.prefs.value(name, None, bool) != value:
                self.prefs.setValue(name, value)

    def change(self, name, value, command):
        if self.session:
            self.send(command)
        else:
            if name in ("rotate","mirror"):
                self.prefs.setValue(name, value)
            else:
                self.cfg[name] = value
                poc.save_config(**self.cfg)
            self.idle()

    def import_setup(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose the folder containing your poc.py settings")
        if not folder:
            return
        try:
            self.import_files(Path(folder))
            self.idle()
            self.hint.setText("Setup imported. Keep the camera in its calibrated position.")
        except (ValueError, OSError, TypeError, AttributeError) as exc:
            QMessageBox.warning(self, "Import setup", str(exc))

    def import_files(self, folder):
        files = {}
        for name in ("config.json","reach_dot.json","reach.json"):
            path = folder / name
            if path.exists():
                obj = poc.load_json(path)
                if not obj:
                    raise ValueError(f"Invalid {name}")
                if name == "config.json":
                    if obj.get("tracker") not in poc.TRACKERS or not isinstance(obj.get("dot_preset_idx"), int):
                        raise ValueError("Invalid tracking settings")
                else:
                    points = poc.np.asarray(obj.get("corners"), dtype=float)
                    if points.shape != (4,2) or not ((points >= 0) & (points <= 1)).all():
                        raise ValueError(f"Invalid corners in {name}")
                    obj = {"corners": points.tolist()}
                files[name] = obj
        if not files:
            raise ValueError("Choose a folder containing config.json, reach_dot.json or reach.json.")
        for name, obj in files.items():
            poc.save_json(self.data / name, obj)

    def hotkey(self, key):
        if self.session and self.last and self.last[1]["corner"] < 0:
            self.send(key)

    def send(self, key):
        if self.session and not self.session.stop.is_set():
            self.session.commands.put(ord(key) if isinstance(key, str) else key)

    def calibration(self):
        self.send(27 if self.last and self.last[1]["corner"] >= 0 else "t")

    def panic_stop(self):
        if self.session:
            self.session.panic.set()

    def set_mode(self, text):
        if self.mode.text() == text and self.tray.toolTip():
            return
        self.mode.setText(text)
        self.tray.setToolTip("Reach  •  " + text)
        self.mode.setStyleSheet("background:#18443f;color:#82ffdb" if text == "Mouse active" else "")

    def controls(self, live, ready=False, busy=False):
        self.pointer.setEnabled(ready)
        self.tray_mode.setEnabled(ready)
        self.calibrate.setEnabled(live)
        self.panic_btn.setEnabled(live)
        self.tray_stop.setEnabled(live)
        self.import_btn.setEnabled(self.session is None)
        self.camera.setEnabled(self.session is None)
        self.controls_btn.setEnabled(self.session is None)
        self.controls_btn.setToolTip("Scroll and key bindings are editable while the camera is off." if self.session else "Configure scroll and key bindings.")
        bound = set(self.control_values()["keys"])
        for key, shortcut in self.shortcuts.items():
            shortcut.setEnabled(not self.session or key not in bound)
        for item in self.inputs:
            item.setEnabled(not busy)

    def idle(self):
        self.controls(False)
        self.reload()
        self.connect_btn.setEnabled(True)
        self.connect_btn.setText("Start camera")
        self.tray_cam.setText("Start camera")
        self.tray_cam.setEnabled(True)
        self.set_mode("Camera off")
        self.view.image = None
        self.view.message = "Camera off"
        self.view.update()
        self.title.setText("Camera preview")
        self.stats.clear()
        self.calibrate.setText("Calibrate reach")
        self.pointer.setText("Enable mouse    F3")
        self.tray_mode.setText("Enable mouse")
        saved = poc.load_reach(self.cfg["tracker"]) is not None
        self.hint.setText("Reach saved. Start the camera to check your tracking." if saved else
                          "Start the camera to map your reach, or import your existing setup from the project folder.")

    def toggle_camera(self):
        if self.session:
            self.session.stop.set()
            self.connect_btn.setEnabled(False)
            self.tray_cam.setEnabled(False)
            self.set_mode("Stopping")
            return
        args = poc.parse_args([])
        args.camera = self.camera.currentIndex()
        self.prefs.setValue("camera", args.camera)
        args.use_opencv = args.camera != 0
        args.no_rotate_180 = not self.rotate.isChecked()
        args.flip = self.mirror.isChecked()
        args.controls = self.control_values()
        self.session = Session(args)
        self.set_mode("Connecting")
        self.view.message = "Opening camera…"
        self.view.update()
        self.controls(False, busy=True)
        self.connect_btn.setText("Stop camera")
        self.tray_cam.setText("Stop camera")
        self.session.start()

    def refresh(self):
        worker = self.session
        if not worker:
            return
        if not worker.is_alive():
            self.session = self.last = None
            if self.exiting:
                self.tray.hide()
                QApplication.quit()
                return
            self.idle()
            if worker.error:
                self.view.message = "Camera unavailable"
                self.hint.setText(worker.error[:200])
                if not self.isVisible():
                    self.tray.showMessage("Reach stopped", worker.error[:200])
            return
        worker.visible = self.isVisible() and not self.isMinimized()
        current = worker.latest
        if worker.stop.is_set() or current is None or current is self.last:
            return
        self.last = current
        frame, s = current
        if frame is not None and worker.visible:
            h, w = frame.shape[:2]
            self.view.image = QImage(frame.data, w, h, frame.strides[0], QImage.Format_BGR888).copy()
            self.view.update()
        busy = s["corner"] >= 0
        self.controls(True, s["calibrated"] and not busy, busy)
        self.sync(*(s[k] for k in ("hand","finger","tracker","preset","pinch","snap","rotate","mirror")))
        self.calibrate.setText("Cancel setup" if busy else "Calibrate reach")
        action = "Disable mouse" if s["mouse"] else "Enable mouse"
        self.pointer.setText(action + "    F3")
        self.tray_mode.setText(action)
        self.set_mode("Safety stop" if s["panic"] else "Calibrating" if busy else "Mouse active" if s["mouse"] else "Keyboard mode")
        self.stats.setText(f'{s["fps"]:.0f} fps   ·   {s["jitter"]:.1f} px jitter')
        self.title.setText("Camera preview" if not busy else f'Reach setup    {s["corner"] + 1} / 4')
        if busy:
            corner = ["top left","top right","bottom right","bottom left"][s["corner"]]
            hint = f"Hold at the {corner} of your comfortable reach. Tap Space when ready. " + s["notice"]
            if not s["found"]:
                hint = f"Move to the {corner}. Waiting for your " + ("nail dot." if s["tracker"] == "dot" else "fingertip.")
        elif s["panic"]:
            hint = "Pointer stopped. Press F3 to rearm when ready."
        elif not s["seen"]:
            hint = f'Show your {s["hand"].lower()} hand with your wrist and fingertips visible.'
        elif not s["found"]:
            hint = "Looking for a dark 3–4 mm dot on your nail. For bare fingers, choose Finger landmark."
        elif not s["calibrated"]:
            hint = "Target detected. Choose Calibrate reach to map four corners at your own pace."
        elif s["mouse"]:
            hint = s["status"].capitalize() + "   ·   Typing switches back to keyboard mode."
        else:
            hint = "Target detected. Press F3" + (" or pinch with your other hand" if s["pinch"] else "") + " to start pointing."
        self.hint.setText(hint)

    def tray_click(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.restore()

    def restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def hide_to_tray(self):
        if QSystemTrayIcon.isSystemTrayAvailable():
            if self.last and self.last[1]["corner"] >= 0:
                self.send(27)
            self.hide()
            if not self.prefs.value("tray_tip", False, bool):
                self.tray.showMessage("Reach is in the tray", "Tracking continues if the camera is on. Right-click for controls or Quit.")
                self.prefs.setValue("tray_tip", True)
        else:
            self.showMinimized()

    def closeEvent(self, event):
        if self.exiting:
            event.accept()
            return
        event.ignore()
        self.hide_to_tray()

    def quit(self):
        self.exiting = True
        if self.session:
            self.toggle_camera()
        else:
            self.tray.hide()
            QApplication.quit()


def configure(data):
    data.mkdir(parents=True, exist_ok=True)
    poc.CONFIG_PATH = data / "config.json"
    poc.REACH_DOT_PATH = data / "reach_dot.json"
    poc.REACH_LANDMARK_PATH = data / "reach.json"


def main():
    if "--self-test" in sys.argv:
        import tempfile
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ["QT_QPA_FONTDIR"] = str(Path(os.environ["WINDIR"]) / "Fonts")
        with tempfile.TemporaryDirectory() as tmp:
            configure(Path(tmp))
            app = QApplication(sys.argv)
            app.setStyle("Fusion")
            app.setStyleSheet(STYLE)
            window = Window(Path(tmp))
            window.show()
            app.processEvents()
            assert not window.tray.icon().pixmap(32, 32).isNull()
            assert window.grab().save("Reach-preview.png")
            window.finger.activated.emit(1)
            assert poc.load_config()["finger"] == "index"
            window.tray.hide()
            options = poc.mp_vision.HandLandmarkerOptions(
                base_options=poc.mp_python.BaseOptions(model_asset_path=str(poc.MODEL_PATH)))
            with poc.mp_vision.HandLandmarker.create_from_options(options) as model:
                frame = poc.np.zeros((480, 640, 3), dtype=poc.np.uint8)
                assert not model.detect(poc.mp.Image(image_format=poc.mp.ImageFormat.SRGB, data=frame)).hand_landmarks
        return
    configure(DATA)
    logging.basicConfig(filename=str(DATA / "reach.log"), level=logging.WARNING)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Reach.Mouse")
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setWindowIcon(QIcon(ICON))
    app.setQuitOnLastWindowClosed(False)
    name = "ReachMouse-" + os.environ.get("USERNAME", "user")
    lock = QLockFile(str(DATA / "instance.lock"))
    if not lock.tryLock(0):
        socket = QLocalSocket()
        socket.connectToServer(name)
        socket.waitForConnected(1500)
        return
    window = Window(DATA)
    server = QLocalServer()
    def activate():
        server.nextPendingConnection().close()
        window.restore()
    server.newConnection.connect(activate)
    server.listen(name)
    window.show()
    app.exec()
    if window.session:
        window.session.stop.set()
        window.session.join(timeout=5)


if __name__ == "__main__":
    main()
