"""Offline integration test. Use fake capture and keyboard, real tracking model and Qt."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import desktop
import poc


class DesktopTest(unittest.TestCase):
    def test_save_controls(self):
        app = desktop.QApplication.instance() or desktop.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            window = desktop.Window(Path(tmp))
            def configure():
                dialog = app.activeModalWidget()
                boxes = dialog.findChildren(desktop.Choice)
                boxes[2].setCurrentText("Z")
                dialog.findChild(desktop.QDoubleSpinBox).setValue(1.75)
                dialog.findChild(desktop.QDialogButtonBox).button(desktop.QDialogButtonBox.Save).click()
            desktop.QTimer.singleShot(30, configure)
            window.open_controls()
            self.assertEqual(window.control_values()["keys"], "FDZAQ")
            self.assertEqual(window.control_values()["speed"], 1.75)
            self.assertIn("Ctrl+Z", window.guide.text())
            window.tray.hide()
            window.timer.stop()

    def test_quit_after_tray_restore(self):
        app = desktop.QApplication.instance() or desktop.QApplication([])
        app.setQuitOnLastWindowClosed(False)
        with tempfile.TemporaryDirectory() as tmp:
            window = desktop.Window(Path(tmp))
            window.show()
            window.hide()
            window.tray_click(desktop.QSystemTrayIcon.Trigger)
            self.assertTrue(window.isVisible())
            timeout = desktop.QTimer()
            timeout.setSingleShot(True)
            timeout.timeout.connect(lambda: app.exit(1))
            timeout.start(2000)
            desktop.QTimer.singleShot(50, window.quit)
            self.assertEqual(app.exec(), 0)
            timeout.stop()

    def test_tracking(self):
        app = desktop.QApplication.instance() or desktop.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with patch.multiple(poc, CONFIG_PATH=folder/"config.json", REACH_DOT_PATH=folder/"reach_dot.json",
                                REACH_LANDMARK_PATH=folder/"reach.json"):
                window = desktop.Window(folder)
                window.import_files(desktop.ROOT)
                window.idle()
                self.assertFalse(window.session)
                self.assertEqual(window.finger.currentText(), poc.load_config()["finger"].title())
                args = poc.parse_args([])
                session = desktop.Session(args)
                events = []
                keys = poc.KeyMonitor()
                keys._hook = True
                keys.start = keys.stop = lambda: None
                commands = iter(["t", 27, "l", "p", "g", "h", "2", "q"])

                def show(frame, state):
                    events.append(state)
                    key = next(commands)
                    return ord(key) if isinstance(key, str) else key

                session.present = show
                image = poc.np.zeros((360,640,3), dtype=poc.np.uint8)
                class Capture:
                    def read(self, timeout):
                        return True, image.copy(), poc.time.perf_counter()
                    def release(self):
                        pass
                with patch.object(poc, "open_capture", return_value=Capture()), patch.object(poc,"KeyMonitor", return_value=keys), patch.object(poc, "_send_mouse", side_effect=AssertionError):
                    session.start()
                    session.join(20)
                    self.assertFalse(session.is_alive())
                    self.assertFalse(session.error, session.error)
                self.assertEqual([e["corner"] for e in events[:3]], [-1,0,-1])
                self.assertNotEqual(events[0]["tracker"],events[-1]["tracker"])
                self.assertEqual(events[-1]["finger"],"index")
                self.assertFalse(any(e["mouse"] for e in events))
                window.tray.hide()
                window.timer.stop()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
