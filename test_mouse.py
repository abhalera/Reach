"""Exercise Windows event translation and the full tracking loop with synthetic input."""
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
import ctypes
import poc


class MouseTests(TestCase):
    def test_control_chords_are_reserved_only_for_zoom_in_mouse_mode(self):
        keys = poc.KeyMonitor()
        with patch.object(poc, "user32", NS(GetAsyncKeyState=lambda key: 0x8000 if key == poc.VK_CONTROL else 0)):
            self.assertFalse(keys.mouse_key(ord("S"), True, 1))
            keys.swallow_click_keys = True
            for letter in "FDAQ":
                self.assertFalse(keys.mouse_key(ord(letter), True, 2))
            self.assertTrue(keys.mouse_key(ord("S"), True, 3))
            self.assertEqual(keys.click_events.get_nowait(), ("scroll", True, 3, True))

    def test_native_events(self):
        sent = []
        def send(n, ptr, size):
            mi = ctypes.cast(ptr, ctypes.POINTER(poc.INPUT)).contents.union.mi
            sent.append((mi.dwFlags, mi.mouseData))
            return 1
        with patch.object(poc, "user32", NS(SendInput=send)):
            poc.emit_actions([("v", -120), ("h", 240), ("middle", 0), ("back", 0), ("forward", 0)])
        self.assertEqual(sent, [(0x800, 2**32-120), (0x1000, 240), (32,0), (64,0),
                                (128,1), (256,1), (128,2), (256,2)])

    def test_key_ownership(self):
        keys = poc.KeyMonitor()
        with patch.object(poc, "user32", NS(GetAsyncKeyState=lambda key: 0)):
            self.assertFalse(keys.mouse_key(ord("S"), True, 0))
            keys.swallow_click_keys = True
            for i in range(3):
                self.assertTrue(keys.mouse_key(ord("S"), True, i))
            keys.swallow_click_keys = False
            self.assertTrue(keys.mouse_key(ord("S"), False, 4))
            self.assertEqual(keys.click_events.get_nowait(), ("scroll", True, 0, False))
            self.assertEqual(keys.click_events.get_nowait(), ("scroll", False, 4, False))
            self.assertTrue(keys.click_events.empty())

    def test_scroll_freezes_then_resumes(self):
        events = []
        keys = poc.KeyMonitor()
        keys.start = keys.stop = lambda: None
        keys._hook = True
        now = lambda: 100 + n / 30
        frame = poc.np.zeros((360, 640, 3), dtype=poc.np.uint8)
        tip = NS(x=.5, y=.5)
        fake = NS(hand_landmarks=[[tip]*21], handedness=[[NS(category_name="Right")]])
        detector = NS(detect_for_video=lambda *args: fake, close=lambda: None)
        cap = NS(read=lambda **kwargs: (True,frame.copy(),now()), release=lambda: None)
        n = 0
        def present(frame, state):
            nonlocal n
            n += 1
            if n == 1:
                return ord("m")
            if n in (5, 20, 33, 44):
                keys.mouse_key(ord("Z"), n in (5, 33), now())
            if 6 <= n < 18:
                tip.y -= .015
            if 34 <= n < 43:
                tip.x += .02
            if 52 <= n <= 57:
                tip.x += .02
            if n == 58:
                keys.f9_panic = True
            return ord("q") if n >= 65 else -1
        args = poc.parse_args(["--tracker", "landmark", "--no-snap", "--no-pinch-toggle"])
        args.controls = {"keys":"FDZAQ","momentum":False}
        desktop = NS(present=present,stop=poc.threading.Event(),panic=poc.threading.Event(),discard_commands=lambda:None)
        def record(**kw):
            events.append((n, kw["flags"], kw.get("data",0)))
            return True
        with (patch.multiple(poc, user32=NS(GetSystemMetrics=lambda i:(1920,1080)[i], GetAsyncKeyState=lambda key:0),
                             time=NS(perf_counter=now), open_capture=lambda args:cap, KeyMonitor=lambda:keys,
                             load_reach=lambda tracker:[[0,0],[1,0],[1,1],[0,1]], _send_mouse=record),
              patch.object(poc.mp_vision.HandLandmarker,"create_from_options",return_value=detector)):
            poc.main(args, desktop)
        self.assertTrue(any(f==0x800 and d>0 for _,f,d in events))
        self.assertTrue(any(f==0x1000 and d>0 for _,f,d in events))
        self.assertFalse(any(f & 1 and 5<=i<52 for i,f,d in events))
        self.assertTrue(any(f & 1 and i>=52 for i,f,d in events))
        self.assertFalse(any(i>=58 for i,f,d in events))
