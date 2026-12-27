"""
Keyboard Reach Mouse (Windows).

Uses MediaPipe for hand identity, ROI hint, and opposite-hand pinch toggle,
and tracks a high-contrast fingernail dot directly via grayscale-weighted
subpixel centroid estimation (with fallback landmark mode via [L]).
"""

from __future__ import annotations

import argparse
from collections import deque
import ctypes
from ctypes import wintypes
import json
import math
from pathlib import Path
from queue import Empty, SimpleQueue
import shutil
import subprocess
import threading
import time

# Establish Per-Monitor V2 DPI awareness before UIA/OpenCV initialize coordinates.
try:
    _dpi_u32 = ctypes.WinDLL("user32", use_last_error=True)
    _dpi_u32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    _dpi_u32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
    _dpi_u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    pass

import cv2
import mediapipe as mp
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision as mp_vision
import numpy as np

from snapper import SnapTarget, UISnapper
from scroll_motion import ScrollMotion


SCRIPT_DIR = Path(__file__).resolve().parent
MODEL_PATH = SCRIPT_DIR / "hand_landmarker.task"
REACH_LANDMARK_PATH = SCRIPT_DIR / "reach.json"
REACH_DOT_PATH = SCRIPT_DIR / "reach_dot.json"
CONFIG_PATH = SCRIPT_DIR / "config.json"

FINGERS = {
    "thumb": 4,
    "index": 8,
    "middle": 12,
    "ring": 16,
    "pinky": 20,
}
FINGER_KEYS = {
    ord("1"): "thumb",
    ord("2"): "index",
    ord("3"): "middle",
    ord("4"): "ring",
    ord("5"): "pinky",
}
HAND_MODES = ["Right", "Left"]
TRACKERS = ["dot", "landmark"]

# (name, min_cutoff, beta, d_cutoff, hold_px, free_px)
DOT_PRESETS = [
    ("raw", 6.0, 8.0, 3.0, 1.0, 4.0),
    ("crisp", 3.0, 5.0, 2.5, 2.5, 9.0),
    ("smooth", 1.8, 3.0, 2.0, 3.0, 11.0),
    ("steady", 1.0, 1.8, 1.5, 3.5, 13.0),
]
LANDMARK_PRESET = (0.16, 0.55, 0.8, 3.5, 14.0)

PINCH_ENTER = 0.34
PINCH_EXIT = 0.44
PINCH_COOLDOWN_S = 0.5
TYPING_GUARD_S = 0.35
DRAG_THRESHOLD_PX = 7.0
FINE_GAIN = 0.25
SNAP_MAX_SPEED_PX_S = 220.0
DOT_MAX_MISS_FRAMES = 6
STALE_FRAME_S = 0.25
CAPTURE_LOST_S = 4.0

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (0, 9), (9, 10), (10, 11), (11, 12),
    (0, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20),
    (5, 9), (9, 13), (13, 17),
]

# Win32 SendInput + WH_KEYBOARD_LL constants and structs
INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000

WH_KEYBOARD_LL = 13
WM_QUIT = 0x0012
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
LLKHF_INJECTED = 0x10

VK_SPACE = 0x20
VK_CONTROL = 0x11
DEFAULT_BINDINGS = "FDSAQ"
MOUSE_ACTIONS = ("left", "right", "scroll", "back", "forward")
VK_F3 = 0x72
VK_F8 = 0x77
VK_F9 = 0x78
VK_LSHIFT = 0xA0

TYPING_VKS = (
    set(range(0x30, 0x3A))      # 0-9
    | set(range(0x41, 0x5B))    # A-Z
    | set(range(0x60, 0x6A))    # Numpad 0-9
    | {0x08, 0x09, 0x0D, 0x20}  # Backspace, Tab, Enter, Space
    | set(range(0xBA, 0xC1))    # ; = , - . / `
    | set(range(0xDB, 0xDF))    # [ \ ] '
)

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", INPUT_UNION),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HANDLE
user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

_send_warned = False


def _send_mouse(dx: int = 0, dy: int = 0, flags: int = 0, data: int = 0) -> bool:
    global _send_warned
    inp = INPUT(
        type=INPUT_MOUSE,
        union=INPUT_UNION(mi=MOUSEINPUT(dx=dx, dy=dy, mouseData=data & 0xffffffff, dwFlags=flags, time=0, dwExtraInfo=0)),
    )
    ok = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) == 1
    if not ok and not _send_warned:
        print("Warning: SendInput failed (check UIPI / elevated target window)")
        _send_warned = True
    return ok


def move_mouse_pixel(x: int, y: int, screen_w: int, screen_h: int) -> bool:
    x = max(0, min(screen_w - 1, int(x)))
    y = max(0, min(screen_h - 1, int(y)))
    dx = ((2 * x + 1) * 65536) // (2 * screen_w)
    dy = ((2 * y + 1) * 65536) // (2 * screen_h)
    return _send_mouse(dx=dx, dy=dy, flags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE)


def mouse_left(down: bool) -> bool:
    return _send_mouse(flags=MOUSEEVENTF_LEFTDOWN if down else MOUSEEVENTF_LEFTUP)


def mouse_right(down: bool) -> bool:
    return _send_mouse(flags=MOUSEEVENTF_RIGHTDOWN if down else MOUSEEVENTF_RIGHTUP)


def emit_actions(actions):
    for action, delta in actions:
        if action in ("v", "h"):
            _send_mouse(flags=MOUSEEVENTF_WHEEL if action == "v" else MOUSEEVENTF_HWHEEL, data=delta)
        elif action == "middle":
            if _send_mouse(flags=MOUSEEVENTF_MIDDLEDOWN):
                _send_mouse(flags=MOUSEEVENTF_MIDDLEUP)
        elif action in ("back", "forward"):
            button = 1 if action == "back" else 2
            if _send_mouse(flags=MOUSEEVENTF_XDOWN, data=button):
                _send_mouse(flags=MOUSEEVENTF_XUP, data=button)


def ctrl_down():
    return bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)


class OneEuroFilter:
    """Adaptive low-pass filter: steady at rest, responsive on fast sweeps."""

    def __init__(self, min_cutoff: float = 3.0, beta: float = 5.0, d_cutoff: float = 2.5):
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self._x_prev: float | None = None
        self._dx_prev: float = 0.0
        self._t_prev: float | None = None

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / max(dt, 1e-6))

    def configure(self, min_cutoff: float, beta: float, d_cutoff: float) -> None:
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff

    def reset(self) -> None:
        self._x_prev = None
        self._dx_prev = 0.0
        self._t_prev = None

    def filter(self, x: float, t: float) -> float:
        if self._t_prev is None or self._x_prev is None:
            self._x_prev = x
            self._t_prev = t
            return x
        dt = max(t - self._t_prev, 1e-4)
        self._t_prev = t
        dx = (x - self._x_prev) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        dx_hat = a_d * dx + (1.0 - a_d) * self._dx_prev
        self._dx_prev = dx_hat
        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        a = self._alpha(cutoff, dt)
        x_hat = a * x + (1.0 - a) * self._x_prev
        self._x_prev = x_hat
        return x_hat


def soft_anchor(target: np.ndarray, anchor: np.ndarray | None, hold_px: float, free_px: float) -> np.ndarray:
    """Continuous screen-space deadband: zero jump when breaking away from rest."""
    if anchor is None:
        return target.copy()
    delta = target - anchor
    distance = float(np.linalg.norm(delta))
    if distance <= hold_px:
        return anchor
    if distance >= free_px:
        return target.copy()
    gain = (distance - hold_px) / max(free_px - hold_px, 1e-6)
    return anchor + gain * delta


def find_nail_dot(gray: np.ndarray, landmarks, tip_idx: int) -> tuple[float, float] | None:
    """
    Detect a dark fingernail marker surrounded by a lighter nail.
    Returns absolute subpixel camera coordinates, or None if missing/ambiguous.
    """
    h, w = gray.shape
    tip = np.array([landmarks[tip_idx].x * w, landmarks[tip_idx].y * h])
    dip = np.array([landmarks[tip_idx - 1].x * w, landmarks[tip_idx - 1].y * h])
    hint = tip + 0.25 * (dip - tip)
    cx, cy = np.rint(hint).astype(int)

    r = 36
    if cx < r or cy < r or cx + r >= w or cy + r >= h:
        return None
    x0, y0 = cx - r, cy - r
    roi = gray[y0:cy + r + 1, x0:cx + r + 1]
    blurred = cv2.GaussianBlur(roi, (3, 3), 0)
    _, binary = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)

    count, labels, stats, centers = cv2.connectedComponentsWithStats(binary, connectivity=8)
    image = roi.astype(np.float32)
    kernel = np.ones((3, 3), dtype=np.uint8)
    candidates: list[tuple[float, float]] = []

    for i in range(1, count):
        x, y, bw, bh, area = stats[i]
        if not 60 <= area <= 550:
            continue
        if min(bw, bh) < 0.5 * max(bw, bh):
            continue
        if area < 0.45 * bw * bh:
            continue
        if min(x, y, roi.shape[1] - x - bw, roi.shape[0] - y - bh) < 4:
            continue
        if np.linalg.norm(centers[i] - r) > 22:
            continue

        mask = (labels == i).astype(np.uint8)
        support = cv2.dilate(mask, kernel, iterations=1).astype(bool)
        ring = cv2.dilate(mask, kernel, iterations=4).astype(bool) & ~support
        if not np.any(ring):
            continue

        bg = float(np.percentile(image[ring], 25))
        fg = float(np.median(image[mask != 0]))
        contrast = bg - fg
        if contrast < 50.0:
            continue

        weights = np.clip((bg - image) / contrast, 0.0, 1.0) * support
        m = cv2.moments(weights, binaryImage=False)
        if m["m00"] <= 1e-6:
            continue
        candidates.append((float(x0 + m["m10"] / m["m00"]), float(y0 + m["m01"] / m["m00"])))

    return candidates[0] if len(candidates) == 1 else None


class KeyMonitor:
    """Global low-level keyboard hook with queued click transitions and clean ownership."""

    def __init__(self) -> None:
        self.last_typing_time = 0.0
        self.shift_down = False
        self.toggle_requested = False
        self.f9_panic = False
        self.space_pressed = False
        self.swallow_click_keys = False
        self.swallow_space = False
        self.bindings = dict(zip(map(ord, DEFAULT_BINDINGS), MOUSE_ACTIONS))
        self.click_events: SimpleQueue[tuple[str, bool, float, bool]] = SimpleQueue()
        self._owned_down: set[int] = set()
        self._f3_held = False
        self._f8_held = False
        self._space_held = False
        self._hook = None
        self._proc = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def mouse_key(self, vk, down, now):
        action = self.bindings.get(vk)
        if action is None:
            return False
        if vk in self._owned_down:
            if not down:
                self._owned_down.remove(vk)
                self.click_events.put((action, False, now, False))
            return True
        if not self.swallow_click_keys or not down:
            return False
        ctrl = ctrl_down()
        if (ctrl and action != "scroll") or any(user32.GetAsyncKeyState(k) & 0x8000 for k in (0x12, 0x5B, 0x5C)):
            return False
        self._owned_down.add(vk)
        self.click_events.put((action, True, now, ctrl))
        return True

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(timeout=1.0)

    def stop(self) -> None:
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        self._thread.join(timeout=1.0)

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()

        def callback(nCode: int, wParam: int, lParam: int) -> int:
            try:
                if nCode >= 0 and lParam:
                    kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if not (kb.flags & LLKHF_INJECTED):
                        vk = kb.vkCode
                        is_down = wParam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                        is_up = wParam in (WM_KEYUP, WM_SYSKEYUP)
                        now = time.perf_counter()

                        if vk == VK_LSHIFT:
                            self.shift_down = is_down

                        if vk == VK_F3:
                            if is_down and not self._f3_held:
                                self._f3_held = True
                                self.toggle_requested = True
                            elif is_up:
                                self._f3_held = False
                            return 1

                        if vk == VK_F8:
                            if is_down and not self._f8_held:
                                self._f8_held = True
                                self.toggle_requested = True
                            elif is_up:
                                self._f8_held = False
                            return 1

                        if vk == VK_F9:
                            if is_down:
                                self.f9_panic = True
                            return 1

                        if (self.swallow_space or self._space_held) and vk == VK_SPACE:
                            if is_down and not self._space_held:
                                self._space_held = True
                                self.space_pressed = True
                            elif is_up:
                                self._space_held = False
                            return 1

                        if self.mouse_key(vk, is_down, now):
                            return 1

                        if is_down and vk in TYPING_VKS:
                            self.last_typing_time = now
            except Exception:
                pass
            return user32.CallNextHookEx(self._hook, nCode, wParam, lParam)

        self._proc = HOOKPROC(callback)
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, None, 0)
        self._ready.set()
        if not self._hook:
            print("Warning: keyboard hook failed to install")
            return

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass

        user32.UnhookWindowsHookEx(self._hook)
        self._hook = None


def load_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def reach_path_for(tracker: str) -> Path:
    return REACH_DOT_PATH if tracker == "dot" else REACH_LANDMARK_PATH


def load_reach(tracker: str) -> list[list[float]] | None:
    data = load_json(reach_path_for(tracker))
    pts = data.get("corners") if data else None
    if isinstance(pts, list) and len(pts) == 4:
        return pts
    return None


def save_reach(corners: list[list[float]], tracker: str) -> None:
    save_json(reach_path_for(tracker), {"corners": corners, "tracker": tracker})


def load_config() -> dict:
    data = load_json(CONFIG_PATH) or {}
    return {
        "hand": data["hand"] if data.get("hand") in HAND_MODES else "Right",
        "finger": data["finger"] if data.get("finger") in FINGERS else "middle",
        "tracker": data["tracker"] if data.get("tracker") in TRACKERS else "dot",
        "dot_preset_idx": max(0, min(len(DOT_PRESETS) - 1, int(data.get("dot_preset_idx", 1)))),
        "pinch_toggle": bool(data.get("pinch_toggle", True)),
        "snap_enabled": bool(data.get("snap_enabled", True)),
    }


def save_config(hand: str, finger: str, tracker: str, dot_preset_idx: int, pinch_toggle: bool, snap_enabled: bool) -> None:
    save_json(CONFIG_PATH, {
        "hand": hand,
        "finger": finger,
        "tracker": tracker,
        "dot_preset_idx": dot_preset_idx,
        "pinch_toggle": pinch_toggle,
        "snap_enabled": snap_enabled,
    })


def build_homography(corners_norm: list[list[float]] | None, w: int, h: int) -> np.ndarray | None:
    if not corners_norm or len(corners_norm) != 4:
        return None
    src = np.array([[p[0] * w, p[1] * h] for p in corners_norm], dtype=np.float32)
    dst = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float32)
    return cv2.getPerspectiveTransform(src, dst)


def map_point(x: float, y: float, w: int, h: int, H: np.ndarray | None) -> tuple[float, float]:
    if H is None:
        return x / w, y / h
    pt = np.array([[[x, y]]], dtype=np.float32)
    mapped = cv2.perspectiveTransform(pt, H)[0, 0]
    return float(mapped[0]), float(mapped[1])


def dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def reach_corner(history, corners, w, h) -> tuple[list[float] | None, str]:
    """Reject moving or degenerate corner captures without replacing a good map."""
    if len(history) < 5:
        return None, "Hold still, then tap Space"
    center = np.median(history, axis=0)
    if np.median(np.linalg.norm(np.asarray(history) - center, axis=1)) > 5:
        return None, "Hold still, then tap Space"
    point = (center / [w, h]).tolist()
    points = np.asarray(corners + [point], dtype=np.float32) * np.float32([w, h])
    if any(dist(prev, center) < 25 for prev in points[:-1]):
        return None, "Too close to another corner"
    if len(points) == 4 and not cv2.isContourConvex(points):
        return None, "Check corner order or restart [T]"
    return point, ""


def pick_hand(result, desired_hand: str):
    if not result.hand_landmarks:
        return None, None
    for idx, landmarks in enumerate(result.hand_landmarks):
        label = "Unknown"
        if result.handedness and idx < len(result.handedness) and result.handedness[idx]:
            label = result.handedness[idx][0].category_name
        if label == desired_hand:
            return landmarks, label
    return None, None


def draw_hand(frame: np.ndarray, landmarks, w: int, h: int, track_idx: int) -> None:
    pts = [(int(lm.x * w), int(lm.y * h)) for lm in landmarks]
    for a, b in HAND_CONNECTIONS:
        cv2.line(frame, pts[a], pts[b], (180, 180, 180), 1, cv2.LINE_AA)
    for i, pt in enumerate(pts):
        if i == track_idx:
            cv2.circle(frame, pt, 8, (0, 255, 0), 2, cv2.LINE_AA)
        else:
            cv2.circle(frame, pt, 3, (220, 220, 220), -1, cv2.LINE_AA)


def blend_rect(frame: np.ndarray, x0: int, y0: int, x1: int, y1: int, alpha: float = 0.72) -> None:
    """In-place ROI darkening without copying the entire 720p frame."""
    h, w = frame.shape[:2]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        return
    roi = frame[y0:y1, x0:x1]
    roi[:] = (roi.astype(np.float32) * (1.0 - alpha) + 18.0 * alpha).astype(np.uint8)


def draw_inset_pad(frame: np.ndarray, uv: tuple[float, float] | None, active: bool) -> None:
    h, w = frame.shape[:2]
    pw, ph = 180, 100
    x0, y0 = w - pw - 14, h - ph - 14
    blend_rect(frame, x0, y0, x0 + pw, y0 + ph)
    border = (0, 220, 0) if active else (130, 130, 130)
    cv2.rectangle(frame, (x0, y0), (x0 + pw, y0 + ph), border, 1)
    cv2.putText(frame, "REACH PAD", (x0 + 6, y0 - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (210, 210, 210), 1)
    if uv is not None:
        px = int(x0 + max(0.0, min(1.0, uv[0])) * pw)
        py = int(y0 + max(0.0, min(1.0, uv[1])) * ph)
        cv2.circle(frame, (px, py), 6, (0, 255, 0) if active else (0, 200, 255), -1, cv2.LINE_AA)


class FFmpegCapture:
    """Streams live DirectShow MJPEG frames on a reader thread keeping only the newest frame."""

    def __init__(self, device_name: str, width: int, height: int, fps: int = 30) -> None:
        self.width = width
        self.height = height
        self.frame_bytes = width * height * 3
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise RuntimeError("ffmpeg not found on PATH")
        cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel", "error",
            "-f", "dshow",
            "-rtbufsize", "64M",
            "-vcodec", "mjpeg",
            "-video_size", f"{width}x{height}",
            "-framerate", str(fps),
            "-i", f"video={device_name}",
            "-f", "rawvideo",
            "-pix_fmt", "bgr24",
            "pipe:1",
        ]
        # Inherit stderr (never leave an unread PIPE that can stall ffmpeg).
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=None, bufsize=self.frame_bytes * 2,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
        self._lock = threading.Lock()
        self._latest: tuple[np.ndarray, float, int] | None = None
        self._seq = 0
        self._has_frame = threading.Event()
        self._eof = False
        self._stop = threading.Event()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        stdout = self._proc.stdout
        if stdout is None:
            with self._lock:
                self._eof = True
                self._has_frame.set()
            return
        while not self._stop.is_set():
            buf = stdout.read(self.frame_bytes)
            received_at = time.perf_counter()
            if len(buf) != self.frame_bytes:
                with self._lock:
                    self._eof = True
                    self._has_frame.set()
                return
            frame = np.frombuffer(buf, dtype=np.uint8).reshape((self.height, self.width, 3)).copy()
            with self._lock:
                self._seq += 1
                self._latest = (frame, received_at, self._seq)
                self._has_frame.set()

    def read(self, timeout: float = 0.1) -> tuple[bool, np.ndarray | None, float]:
        if not self._has_frame.wait(timeout=timeout):
            return False, None, 0.0
        with self._lock:
            item = self._latest
            self._latest = None
            if not self._eof:
                self._has_frame.clear()
        if item is None:
            return False, None, 0.0
        return True, item[0], item[1]

    def release(self) -> None:
        self._stop.set()
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._reader.join(timeout=1.0)


class OpenCVCapture:
    """Thin wrapper matching FFmpegCapture's (ok, frame, received_at) API."""

    def __init__(self, cap: cv2.VideoCapture) -> None:
        self._cap = cap

    def read(self, timeout: float = 0.1) -> tuple[bool, np.ndarray | None, float]:
        ok, frame = self._cap.read()
        return ok, frame, time.perf_counter()

    def release(self) -> None:
        self._cap.release()


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Keyboard Reach Mouse")
    p.add_argument("--camera", type=int, default=0, help="Camera index for OpenCV fallback")
    p.add_argument("--device", type=str, default="Logi C270 HD WebCam", help="DirectShow camera name for ffmpeg")
    p.add_argument("--use-opencv", action="store_true", help="Force OpenCV capture instead of ffmpeg dshow")
    p.add_argument("--width", type=int, default=1280, help="Capture width")
    p.add_argument("--height", type=int, default=720, help="Capture height")
    p.add_argument("--hand", choices=HAND_MODES, default=None, help="Pointer hand (overrides config.json)")
    p.add_argument("--finger", choices=list(FINGERS), default=None, help="Pointer finger (overrides config.json)")
    p.add_argument("--tracker", choices=TRACKERS, default=None, help="dot or landmark (overrides config.json)")
    p.add_argument("--flip", action="store_true", help="Enable horizontal mirror flip")
    p.add_argument("--no-rotate-180", action="store_true", help="Disable 180-degree rotation")
    p.add_argument("--no-pinch-toggle", action="store_true", help="Disable opposite-hand pinch toggle")
    p.add_argument("--no-snap", action="store_true", help="Disable UI Automation magnetic snapping")
    return p.parse_args(argv)


def open_capture(args: argparse.Namespace):
    if not args.use_opencv and shutil.which("ffmpeg"):
        cand = FFmpegCapture(args.device, args.width, args.height, fps=30)
        ok, frame, _ = cand.read(timeout=3.0)
        if ok and frame is not None:
            print(f"Opened '{args.device}' via ffmpeg dshow ({args.width}x{args.height} MJPG)")
            return cand
        cand.release()
        print("ffmpeg dshow failed; falling back to OpenCV...")

    for backend_name, backend in [("DSHOW", cv2.CAP_DSHOW), ("MSMF", cv2.CAP_MSMF), ("ANY", cv2.CAP_ANY)]:
        cand = cv2.VideoCapture(args.camera, backend)
        if cand.isOpened():
            cand.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cand.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
            cand.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
            cand.set(cv2.CAP_PROP_FPS, 30)
            ok, frame = cand.read()
            if ok and frame is not None and frame.std() > 1.0:
                print(f"Opened camera {args.camera} via {backend_name}")
                return OpenCVCapture(cand)
            cand.release()
    raise RuntimeError(
        f"Could not capture valid frames from '{args.device}' / camera {args.camera}. "
        "Close any app using the webcam or unplug/replug it."
    )


def main(args=None, desktop=None) -> None:
    args = args or parse_args()
    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"Missing model file: {MODEL_PATH}")

    cfg = load_config()
    hand_mode = args.hand or cfg["hand"]
    track_finger = args.finger or cfg["finger"]
    tracker = args.tracker or cfg["tracker"]
    dot_preset_idx = cfg["dot_preset_idx"]
    pinch_toggle_enabled = False if args.no_pinch_toggle else cfg["pinch_toggle"]
    snap_enabled = False if args.no_snap else cfg["snap_enabled"]
    rotate_180 = not args.no_rotate_180
    flip_h = args.flip

    cap = open_capture(args)
    options = mp_vision.HandLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_path=str(MODEL_PATH)),
        running_mode=mp_vision.RunningMode.VIDEO,
        num_hands=2,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
        min_tracking_confidence=0.5,
    )
    try:
        landmarker = mp_vision.HandLandmarker.create_from_options(options)
    except Exception:
        cap.release()
        raise

    key_mon = KeyMonitor()
    controls = getattr(args, "controls", {})
    bindings = controls.get("keys", DEFAULT_BINDINGS)
    if len(bindings) == len(set(bindings)) == 5 and bindings.isascii() and bindings.isalpha():
        key_mon.bindings = dict(zip(map(ord, bindings.upper()), MOUSE_ACTIONS))
    scroll = ScrollMotion(controls.get("speed", 1.), controls.get("natural", False), controls.get("momentum", True))
    zooming = False
    # After scrolling, resume at the frozen cursor. Unwind the offset only with movement.
    reanchor = False
    parked_at = None
    scroll_offset = np.zeros(2)
    key_mon.start()
    if desktop and not key_mon._hook:
        key_mon.stop()
        landmarker.close()
        cap.release()
        raise RuntimeError("Keyboard shortcuts unavailable. Restart Reach to retry.")

    snapper = UISnapper(radius_px=28)
    snapper.start()
    snap_lock: SnapTarget | None = None

    window = "Keyboard Reach Mouse"
    if desktop is None:
        cv2.namedWindow(window, cv2.WINDOW_NORMAL)

    reach_norm = load_reach(tracker)
    cached_H: np.ndarray | None = None
    cached_shape: tuple[int, int] | None = None
    calibrating = False
    reach_clicks: list[list[float]] = []
    reach_history: deque[tuple[float, float]] = deque(maxlen=5)
    reach_notice = ""

    screen_w = max(user32.GetSystemMetrics(0), 1)
    screen_h = max(user32.GetSystemMetrics(1), 1)

    def current_filter_params() -> tuple[float, float, float, float, float]:
        if tracker == "dot":
            _, mc, beta, dc, hold_px, free_px = DOT_PRESETS[dot_preset_idx]
            return mc, beta, dc, hold_px, free_px
        return LANDMARK_PRESET

    mc, beta, dc, _, _ = current_filter_params()
    fx = OneEuroFilter(mc, beta, dc)
    fy = OneEuroFilter(mc, beta, dc)
    lm_history: deque[tuple[float, float]] = deque(maxlen=3)

    aim_px: np.ndarray | None = None
    last_sent_px: tuple[int, int] | None = None
    prev_aim_px: np.ndarray | None = None

    # Fine-aim (anchored absolute, no Windows relative accel mismatch)
    fine_active = False
    fine_origin_screen: np.ndarray | None = None
    fine_origin_aim: np.ndarray | None = None
    release_offset = np.zeros(2, dtype=np.float64)

    # Click / drag state machine
    left_held = False
    right_held = False
    dragging = False
    click_screen_px: np.ndarray | None = None
    click_aim_px: np.ndarray | None = None

    # Dot tracking state (no silent landmark fallback)
    dot_miss_frames = 0
    dot_reacq_streak = 0
    dot_last_pos: tuple[float, float] | None = None

    # Mode & safety interlocks
    mouse_enabled = False
    panic_latched = False
    # Pinch starts unarmed until an open hand is observed.
    pinch_armed = False
    pinch_close_streak = 0
    pinch_open_streak = 0
    last_pinch_toggle_t = 0.0

    # Metrics (actual emitted cursor jitter & real throughput)
    emitted_buf: deque[tuple[int, int]] = deque(maxlen=20)
    frame_dts: deque[float] = deque(maxlen=30)
    last_frame_t = time.perf_counter()
    last_ts_ms = -1
    prev_t = time.perf_counter()
    last_age_ms = 0.0

    def release_buttons() -> None:
        nonlocal left_held, right_held, dragging, click_screen_px, click_aim_px
        if left_held:
            mouse_left(False)
            left_held = False
        if right_held:
            mouse_right(False)
            right_held = False
        dragging = False
        click_screen_px = None
        click_aim_px = None

    def reset_filters() -> None:
        nonlocal reanchor, parked_at
        scroll.reset()
        reanchor = False
        parked_at = None
        scroll_offset[:] = 0
        nonlocal aim_px, last_sent_px, prev_aim_px, fine_active, fine_origin_screen, fine_origin_aim
        nonlocal snap_lock, dot_miss_frames, dot_reacq_streak, dot_last_pos
        aim_px = None
        last_sent_px = None
        prev_aim_px = None
        fine_active = False
        fine_origin_screen = None
        fine_origin_aim = None
        release_offset[:] = 0.0
        snap_lock = None
        dot_miss_frames = 0
        dot_reacq_streak = 0
        dot_last_pos = None
        snapper.set_query(None, None, False)
        fx.reset()
        fy.reset()
        lm_history.clear()
        emitted_buf.clear()

    def set_mouse(enabled: bool, clear_panic: bool = False) -> None:
        nonlocal mouse_enabled, panic_latched
        if clear_panic:
            panic_latched = False
        if panic_latched:
            enabled = False
        mouse_enabled = enabled and not calibrating and cached_H is not None
        key_mon.swallow_click_keys = mouse_enabled
        if not mouse_enabled:
            release_buttons()
            reset_filters()

    def persist() -> None:
        save_config(hand_mode, track_finger, tracker, dot_preset_idx, pinch_toggle_enabled, snap_enabled)

    def finish_scroll(when=None):
        nonlocal reanchor, fine_active
        if scroll.active:
            reanchor = True
            fine_active = False
            release_offset[:] = 0
            fx.reset()
            fy.reset()
            lm_history.clear()
        if when is None:
            scroll.reset()
        else:
            emit_actions(scroll.end(when))

    def handle_control_events(allow_clicks: bool) -> None:
        nonlocal zooming
        nonlocal left_held, right_held, dragging, click_screen_px, click_aim_px
        # Always service panic / toggle even when camera stalls.
        if key_mon.f9_panic or (desktop and desktop.panic.is_set()):
            if desktop:
                desktop.panic.clear()
                desktop.discard_commands()
            key_mon.toggle_requested = False
            key_mon.f9_panic = False
            panic_latched_local = True
            nonlocal panic_latched, calibrating, reach_clicks
            panic_latched = panic_latched_local
            calibrating = False
            reach_clicks = []
            key_mon.swallow_space = key_mon.space_pressed = False
            set_mouse(False)
            while True:
                try:
                    key_mon.click_events.get_nowait()
                except Empty:
                    break
            return

        if key_mon.toggle_requested:
            key_mon.toggle_requested = False
            set_mouse(not mouse_enabled, clear_panic=not mouse_enabled)

        if not allow_clicks or (scroll.inertia and ctrl_down()):
            finish_scroll()
        # Drain queued click transitions so short taps are never missed.
        while True:
            try:
                action, is_down, when, ctrl = key_mon.click_events.get_nowait()
            except Empty:
                break
            allowed = allow_clicks and mouse_enabled and not panic_latched
            if action == "scroll":
                if is_down and allowed and not (left_held or right_held) and aim_px is not None:
                    zooming = ctrl
                    snap_lock_clear()
                    scroll.begin(when, aim_px, zoom=ctrl)
                elif not is_down and scroll.active:
                    finish_scroll(when if allowed else None)
                continue
            if is_down and allowed:
                finish_scroll()
            if action in ("back", "forward"):
                if is_down and allowed and not (left_held or right_held):
                    emit_actions([(action, 0)])
            elif action == "left":
                if is_down:
                    if allow_clicks and mouse_enabled and not panic_latched and not left_held:
                        click_screen_px = np.array(last_sent_px, dtype=np.float64) if last_sent_px else None
                        click_aim_px = aim_px.copy() if aim_px is not None else None
                        dragging = False
                        snap_lock_clear()
                        if mouse_left(True):
                            left_held = True
                elif left_held:
                    mouse_left(False)
                    left_held = False
                    dragging = False
                    click_screen_px = None
                    click_aim_px = None
            elif action == "right":
                if is_down:
                    if allow_clicks and mouse_enabled and not panic_latched and not right_held:
                        snap_lock_clear()
                        if mouse_right(True):
                            right_held = True
                elif right_held:
                    mouse_right(False)
                    right_held = False

    def snap_lock_clear() -> None:
        nonlocal snap_lock
        snap_lock = None
        snapper.set_query(None, None, False)

    try:
        while True:
            now_poll = time.perf_counter()
            if desktop and desktop.stop.is_set():
                break
            handle_control_events(allow_clicks=(now_poll - last_frame_t) <= STALE_FRAME_S)

            ok, frame, received_at = cap.read(timeout=0.1)
            if not ok or frame is None:
                # Keep servicing panic/clicks/keys even if camera stops delivering.
                if (time.perf_counter() - last_frame_t) > STALE_FRAME_S:
                    release_buttons()
                if (time.perf_counter() - last_frame_t) > CAPTURE_LOST_S:
                    raise RuntimeError("Lost camera feed (>4s without frames).")
                if desktop is None:
                    cv2.waitKey(1)
                continue

            last_frame_t = received_at
            if rotate_180:
                frame = cv2.rotate(frame, cv2.ROTATE_180)
            if flip_h:
                frame = cv2.flip(frame, 1)

            h, w = frame.shape[:2]
            if cached_shape != (w, h):
                cached_H = build_homography(reach_norm, w, h)
                cached_shape = (w, h)

            now = time.perf_counter()
            dt = max(now - prev_t, 1e-4)
            prev_t = now
            frame_dts.append(dt)
            fps = len(frame_dts) / max(sum(frame_dts), 1e-4)

            key_mon.swallow_space = calibrating
            key_mon.swallow_click_keys = mouse_enabled and not calibrating and not panic_latched

            # Typing immediately exits Mouse Mode to prevent false typing-induced movement.
            typing_recent = (now - key_mon.last_typing_time) < TYPING_GUARD_S
            if mouse_enabled and typing_recent:
                set_mouse(False)

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
            ts_ms = max(last_ts_ms + 1, int(now * 1000))
            last_ts_ms = ts_ms
            result = landmarker.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ts_ms)

            # Service any click/panic that arrived during MediaPipe inference.
            handle_control_events(allow_clicks=(time.perf_counter() - received_at) <= STALE_FRAME_S)

            # Draw calibrated reach box
            if reach_norm and len(reach_norm) == 4:
                poly = np.array([[int(p[0] * w), int(p[1] * h)] for p in reach_norm], dtype=np.int32)
                cv2.polylines(frame, [poly], True, (255, 80, 255), 2, cv2.LINE_AA)
            if calibrating:
                for i, p in enumerate(reach_clicks):
                    pt = (int(p[0] * w), int(p[1] * h))
                    cv2.circle(frame, pt, 8, (255, 80, 255), -1)
                    cv2.putText(frame, str(i + 1), (pt[0] + 8, pt[1] - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 80, 255), 2)

            # Opposite-hand thumb+index pinch toggle (starts unarmed, blocked when panic latched)
            toggle_label = "Left" if hand_mode == "Right" else "Right"
            toggle_lms, _ = pick_hand(result, toggle_label)
            toggle_pinch_ratio: float | None = None
            toggle_pinched = False
            if pinch_toggle_enabled and toggle_lms is not None and not calibrating and not panic_latched:
                tw = (toggle_lms[0].x * w, toggle_lms[0].y * h)
                tm = (toggle_lms[9].x * w, toggle_lms[9].y * h)
                t_scale = max(dist(tw, tm), 1.0)
                t_thumb = (toggle_lms[4].x * w, toggle_lms[4].y * h)
                t_index = (toggle_lms[8].x * w, toggle_lms[8].y * h)
                toggle_pinch_ratio = dist(t_thumb, t_index) / t_scale
                toggle_pinched = toggle_pinch_ratio < PINCH_ENTER

                if pinch_armed:
                    if toggle_pinch_ratio < PINCH_ENTER:
                        pinch_close_streak += 1
                        if pinch_close_streak >= 2:
                            pinch_armed = False
                            pinch_close_streak = 0
                            pinch_open_streak = 0
                            if not typing_recent and (now - last_pinch_toggle_t) >= PINCH_COOLDOWN_S:
                                set_mouse(not mouse_enabled)
                                last_pinch_toggle_t = now
                    else:
                        pinch_close_streak = 0
                else:
                    if toggle_pinch_ratio > PINCH_EXIT:
                        pinch_open_streak += 1
                        if pinch_open_streak >= 2:
                            pinch_armed = True
                            pinch_open_streak = 0
                    else:
                        pinch_open_streak = 0

                p_col = (0, 255, 0) if mouse_enabled else ((0, 120, 255) if toggle_pinched else (0, 200, 255))
                p1, p2 = (int(t_thumb[0]), int(t_thumb[1])), (int(t_index[0]), int(t_index[1]))
                cv2.line(frame, p1, p2, p_col, 3 if toggle_pinched else 2, cv2.LINE_AA)
                cv2.circle(frame, p1, 6, p_col, -1, cv2.LINE_AA)
                cv2.circle(frame, p2, 6, p_col, -1, cv2.LINE_AA)
            else:
                pinch_close_streak = 0
                pinch_open_streak = 0
                if toggle_lms is None:
                    pinch_armed = False

            # Pointer hand + measurement selection (never silently fall back from dot to landmark)
            track_idx = FINGERS[track_finger]
            landmarks, _ = pick_hand(result, hand_mode)
            measurement: tuple[float, float] | None = None
            dot_ok = False
            uv: tuple[float, float] | None = None
            active_intent = False
            status = f"Show {hand_mode} hand"
            status_color = (160, 160, 160)

            if landmarks is not None:
                draw_hand(frame, landmarks, w, h, track_idx)
                if tracker == "dot":
                    det = find_nail_dot(gray, landmarks, track_idx)
                    if det is not None:
                        if dot_miss_frames > 0:
                            # Require 2 consistent frames on reacquisition after loss.
                            if dot_last_pos is not None and dist(det, dot_last_pos) < 18.0:
                                dot_reacq_streak += 1
                            else:
                                dot_reacq_streak = 1
                            dot_last_pos = det
                            if dot_reacq_streak >= 2:
                                dot_miss_frames = 0
                                dot_reacq_streak = 0
                                measurement = det
                                dot_ok = True
                        else:
                            measurement = det
                            dot_last_pos = det
                            dot_ok = True
                        cv2.circle(frame, (round(det[0]), round(det[1])), 12, (0, 255, 255), 2, cv2.LINE_AA)
                    else:
                        dot_miss_frames += 1
                        dot_reacq_streak = 0
                        if dot_miss_frames > DOT_MAX_MISS_FRAMES:
                            release_buttons()
                            snap_lock_clear()
                else:
                    measurement = (landmarks[track_idx].x * w, landmarks[track_idx].y * h)
                    dot_ok = True

                if measurement is not None:
                    tx, ty = measurement
                    if calibrating:
                        reach_history.append((tx, ty))
                        if key_mon.space_pressed:
                            key_mon.space_pressed = False
                            point, reach_notice = reach_corner(reach_history, reach_clicks, w, h)
                            if point is not None:
                                reach_clicks.append(point)
                                reach_history.clear()
                            if len(reach_clicks) == 4:
                                reach_norm = list(reach_clicks)
                                save_reach(reach_norm, tracker)
                                cached_H = build_homography(reach_norm, w, h)
                                calibrating = False
                                reach_clicks = []
                                reach_notice = ""
                                reset_filters()
                    uv = map_point(tx, ty, w, h, cached_H)
            else:
                reach_history.clear()
                dot_miss_frames = min(dot_miss_frames + 1, DOT_MAX_MISS_FRAMES + 1)
                dot_reacq_streak = 0
                if calibrating:
                    key_mon.space_pressed = False
                if dot_miss_frames > DOT_MAX_MISS_FRAMES:
                    release_buttons()
                    snap_lock_clear()

            if panic_latched:
                status = "PANIC LATCHED (press F3 to re-enable)"
                status_color = (0, 80, 255)
            elif calibrating:
                status = f"CALIBRATING {tracker.upper()} REACH"
                status_color = (255, 80, 255)
            elif cached_H is None:
                status = f"Press [T] to calibrate {tracker} reach (4 corners + Space)"
                status_color = (255, 80, 255)
            elif not mouse_enabled:
                status = f"KEYBOARD MODE ({toggle_label} pinch or F3 for Mouse)"
                status_color = (255, 220, 0)
            elif tracker == "dot" and landmarks is not None and not dot_ok:
                status = "DOT LOST (holding cursor)" if dot_miss_frames <= DOT_MAX_MISS_FRAMES else "DOT MISSING (paused)"
                status_color = (0, 200, 255)
            elif landmarks is not None:
                active_intent = True
                if scroll.active or scroll.inertia:
                    status = "ZOOM" if zooming else "SCROLLING"
                    status_color = (80, 255, 180)
                elif left_held:
                    status = "DRAGGING" if dragging else "CLICK HOLD (frozen)"
                    status_color = (0, 255, 180)
                elif key_mon.shift_down:
                    status = "MOUSE MODE [FINE 0.25x]"
                    status_color = (80, 255, 180)
                else:
                    status = f"MOUSE [{tracker.upper()}]"
                    status_color = (0, 255, 0)

            # Cursor update (freeze on click down; continuous soft_anchor; anchored absolute fine-aim)
            if active_intent and uv is not None:
                _, _, _, hold_px, free_px = current_filter_params()
                if tracker == "dot":
                    su = fx.filter(float(np.clip(uv[0], 0.0, 1.0)), now)
                    sv = fy.filter(float(np.clip(uv[1], 0.0, 1.0)), now)
                else:
                    lm_history.append(uv)
                    au, av = np.clip(np.median(lm_history, axis=0), 0.0, 1.0)
                    su = fx.filter(float(au), now)
                    sv = fy.filter(float(av), now)

                target_px = np.array([su * (screen_w - 1), sv * (screen_h - 1)], dtype=np.float64)
                aim_px = soft_anchor(target_px, None if reanchor else aim_px, hold_px, free_px)
                # Always allow exact screen edges to override hold deadband.
                if target_px[0] <= 1.0 or target_px[0] >= screen_w - 2.0:
                    aim_px[0] = target_px[0]
                if target_px[1] <= 1.0 or target_px[1] >= screen_h - 2.0:
                    aim_px[1] = target_px[1]

                if reanchor:
                    parked_at = aim_px.copy()
                    if last_sent_px is not None:
                        scroll_offset = np.asarray(last_sent_px) - aim_px
                    reanchor = False
                    prev_aim_px = None
                aim_speed = float(np.linalg.norm(aim_px - prev_aim_px)) / dt if prev_aim_px is not None else 0.0
                prev_aim_px = aim_px.copy()

                # Check click/drag rules BEFORE emitting cursor move.
                if parked_at is not None and dist(aim_px, parked_at) > 18:
                    parked_at = None
                    if scroll.inertia:
                        scroll.reset()
                if scroll.active:
                    if ctrl_down() == zooming:
                        emit_actions(scroll.update(time.perf_counter(), aim_px))
                    else:
                        finish_scroll()
                elif scroll.inertia:
                    emit_actions(scroll.tick(time.perf_counter()))
                elif right_held:
                    pass  # Freeze throughout right click
                elif left_held and click_screen_px is not None and click_aim_px is not None:
                    d_click = aim_px - click_aim_px
                    if not dragging and float(np.linalg.norm(d_click)) >= DRAG_THRESHOLD_PX:
                        dragging = True
                    if dragging:
                        out = np.clip(click_screen_px + d_click, [0, 0], [screen_w - 1, screen_h - 1])
                        px, py = int(round(out[0])), int(round(out[1]))
                        if last_sent_px != (px, py) and not panic_latched:
                            if move_mouse_pixel(px, py, screen_w, screen_h):
                                last_sent_px = (px, py)
                                last_age_ms = (time.perf_counter() - received_at) * 1000.0
                elif parked_at is not None:
                    pass
                elif key_mon.shift_down:
                    snap_lock_clear()
                    if not fine_active:
                        fine_active = True
                        base = last_sent_px if last_sent_px is not None else (int(round(aim_px[0])), int(round(aim_px[1])))
                        fine_origin_screen = np.array(base, dtype=np.float64)
                        fine_origin_aim = aim_px.copy()
                    out = np.clip(
                        fine_origin_screen + FINE_GAIN * (aim_px - fine_origin_aim),
                        [0, 0], [screen_w - 1, screen_h - 1],
                    )
                    px, py = int(round(out[0])), int(round(out[1]))
                    if last_sent_px != (px, py) and not panic_latched:
                        if move_mouse_pixel(px, py, screen_w, screen_h):
                            last_sent_px = (px, py)
                            last_age_ms = (time.perf_counter() - received_at) * 1000.0
                else:
                    if fine_active:
                        fine_active = False
                        if last_sent_px is not None:
                            release_offset = np.array(last_sent_px, dtype=np.float64) - aim_px - scroll_offset
                        fine_origin_screen = None
                        fine_origin_aim = None

                    # Smoothly decay any fine-mode release offset instead of jumping back.
                    if float(np.linalg.norm(release_offset)) > 0.5:
                        release_offset *= 0.85
                    else:
                        release_offset[:] = 0.0

                    # No time-based drift toward the finger after a scroll.
                    distance = float(np.linalg.norm(scroll_offset))
                    if distance:
                        scroll_offset *= max(0., 1. - .4 * aim_speed * dt / distance)
                    unsnapped = np.clip(aim_px + release_offset + scroll_offset, [0, 0], [screen_w - 1, screen_h - 1])
                    raw_px, raw_py = int(round(unsnapped[0])), int(round(unsnapped[1]))
                    px, py = raw_px, raw_py

                    if snap_enabled and not left_held and not right_held:
                        snapper.set_query(raw_px, raw_py, True)
                        if aim_speed < SNAP_MAX_SPEED_PX_S or snap_lock is not None:
                            tx_s, ty_s, snap_lock = snapper.resolve_snap(raw_px, raw_py, snap_lock)
                            if snap_lock is not None:
                                px, py = tx_s, ty_s
                    else:
                        snap_lock_clear()

                    if last_sent_px != (px, py) and not panic_latched:
                        if move_mouse_pixel(px, py, screen_w, screen_h):
                            last_sent_px = (px, py)
                            last_age_ms = (time.perf_counter() - received_at) * 1000.0

                if last_sent_px is not None:
                    emitted_buf.append(last_sent_px)
            elif not mouse_enabled or dot_miss_frames > DOT_MAX_MISS_FRAMES:
                reset_filters()
            elif scroll.active or scroll.inertia:
                finish_scroll()

            # Emitted cursor jitter (real screen px std dev, NOT raw landmark jitter)
            jitter_px = 0.0
            if len(emitted_buf) >= 5:
                arr = np.asarray(emitted_buf, dtype=np.float64)
                jitter_px = float(np.hypot(arr[:, 0].std(), arr[:, 1].std()))

            if desktop:
                key = desktop.present(frame, dict(
                    mouse=mouse_enabled, panic=panic_latched, hand=hand_mode, finger=track_finger,
                    tracker=tracker, preset=dot_preset_idx, pinch=pinch_toggle_enabled, snap=snap_enabled,
                    calibrated=cached_H is not None, corner=len(reach_clicks) if calibrating else -1,
                    notice=reach_notice, seen=landmarks is not None, found=dot_ok, status=status,
                    fps=fps, jitter=jitter_px, rotate=rotate_180, mirror=flip_h))
                if calibrating and key != 27:
                    key = -1
            else:
                p_str = (
                    f"{toggle_label} pinch: {'ON' if pinch_toggle_enabled else 'OFF'} [P]"
                    + (f" ({toggle_pinch_ratio:.2f})" if toggle_pinch_ratio is not None else "")
                )
                if tracker == "dot":
                    p_name = DOT_PRESETS[dot_preset_idx][0]
                    d_state = "OK" if dot_ok else "MISS"
                    trk_line = f"Tracker: DOT ({d_state}) [L] | Filter: {p_name} ({dot_preset_idx + 1}/{len(DOT_PRESETS)}) [,/.] | [LShift]=Fine"
                else:
                    trk_line = "Tracker: LANDMARK (rock) [L] | [LShift]=Fine"

                if snap_enabled and snap_lock is not None:
                    lbl = f"{snap_lock.name} ({snap_lock.kind})" if snap_lock.name else snap_lock.kind
                    snap_str = f"SNAP: {lbl} [G]"
                    snap_col = (120, 255, 160)
                else:
                    snap_str = f"SNAP: {'ON (r=' + str(snapper.radius_px) + 'px)' if snap_enabled else 'OFF'} [G]"
                    snap_col = (220, 220, 255) if snap_enabled else (170, 170, 170)

                hud_lines = [
                    (f"STATUS: {status}", status_color),
                    (f"Mouse: {'ON' if mouse_enabled else 'OFF'} [F3/Pinch] | Panic [F9] | FPS: {fps:.1f} | Age: {last_age_ms:.0f}ms | OutJit: {jitter_px:.1f}px", (240, 240, 240)),
                    (f"Pointer: {hand_mode} [H] / {track_finger} [1-5] | {p_str}", (240, 240, 240)),
                    (trk_line, (220, 220, 255)),
                    (snap_str, snap_col),
                    ("[T] calib reach (+Space x4) | [X] clear | [R] rot180 | [F] flip | [Q] quit", (200, 200, 200)),
                ]
                if mouse_enabled:
                    hud_lines.append(("[F] left click / drag (7px) | [D] right click", (220, 255, 220)))
                if calibrating:
                    corner_lbl = ["TOP-LEFT", "TOP-RIGHT", "BOTTOM-RIGHT", "BOTTOM-LEFT"][len(reach_clicks)]
                    hud_lines.insert(0, (f"{tracker.upper()} REACH {len(reach_clicks) + 1}/4: Hold at {corner_lbl}, tap [SPACE]", (255, 80, 255)))
                    if reach_notice:
                        hud_lines.insert(1, (reach_notice, (0, 200, 255)))

                panel_h = 22 * len(hud_lines) + 14
                blend_rect(frame, 8, 8, min(w - 8, 780), 8 + panel_h)
                for idx, (text, color) in enumerate(hud_lines):
                    cv2.putText(frame, text, (16, 28 + idx * 22), cv2.FONT_HERSHEY_SIMPLEX, 0.52, color, 1, cv2.LINE_AA)

                draw_inset_pad(frame, uv, active_intent)
                cv2.imshow(window, frame)

                key = cv2.waitKey(1) & 0xFF
            if key == ord("q") or (key == 27 and not desktop):
                break
            elif key == 27 and calibrating:
                calibrating = False
                reach_clicks = []
                key_mon.swallow_space = key_mon.space_pressed = False
            elif key in FINGER_KEYS:
                track_finger = FINGER_KEYS[key]
                persist()
                set_mouse(False)
            elif key == ord("h"):
                hand_mode = HAND_MODES[(HAND_MODES.index(hand_mode) + 1) % len(HAND_MODES)]
                pinch_armed = False
                persist()
                set_mouse(False)
            elif key == ord("l"):
                tracker = "landmark" if tracker == "dot" else "dot"
                reach_norm = load_reach(tracker)
                cached_H = build_homography(reach_norm, w, h)
                mc, beta, dc, _, _ = current_filter_params()
                fx.configure(mc, beta, dc)
                fy.configure(mc, beta, dc)
                persist()
                set_mouse(False)
            elif key == ord("p"):
                pinch_toggle_enabled = not pinch_toggle_enabled
                pinch_armed = False
                pinch_close_streak = 0
                pinch_open_streak = 0
                persist()
            elif key == ord("g"):
                snap_enabled = not snap_enabled
                snap_lock_clear()
                persist()
            elif key in (ord(","), ord(".")) or 1000 <= key < 1000 + len(DOT_PRESETS):
                if tracker == "dot":
                    step = 1 if key == ord(".") else -1
                    dot_preset_idx = key - 1000 if key >= 1000 else max(0, min(len(DOT_PRESETS) - 1, dot_preset_idx + step))
                    mc, beta, dc, _, _ = current_filter_params()
                    fx.configure(mc, beta, dc)
                    fy.configure(mc, beta, dc)
                    persist()
                    reset_filters()
            elif key == ord("t"):
                set_mouse(False)
                calibrating = True
                reach_clicks = []
                reach_history.clear()
                reach_notice = ""
                key_mon.space_pressed = False
            elif key == ord("x"):
                set_mouse(False)
                calibrating = False
                reach_clicks = []
                reach_norm = None
                cached_H = None
                rp = reach_path_for(tracker)
                if rp.exists():
                    rp.unlink()
            elif key == ord("m"):
                set_mouse(not mouse_enabled, clear_panic=not mouse_enabled)
            elif key == ord("r"):
                rotate_180 = not rotate_180
                set_mouse(False)
            elif key == ord("f"):
                flip_h = not flip_h
                set_mouse(False)
    finally:
        release_buttons()
        snapper.stop()
        key_mon.stop()
        landmarker.close()
        cap.release()
        if desktop is None:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
