"""
Background Windows UI Automation target snapper.

Probes a small radial ring around the cursor on a dedicated COM thread (never
blocks the 30 FPS camera loop) and finds the nearest clickable UI control.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import threading
import time

import uiautomation as auto


CLICKABLE_TYPES = {
    50000: "Button",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Hyperlink",
    50007: "ListItem",
    50011: "MenuItem",
    50013: "RadioButton",
    50019: "TabItem",
    50024: "TreeItem",
    50031: "SplitButton",
}

MAX_W = 420
MAX_H = 160
MIN_W = 8
MIN_H = 8

# 8 compass offsets (scaled by ~0.62 * snap_radius) + center (0, 0)
PROBE_DIRS = [
    (0.0, 0.0),
    (1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0),
    (0.707, 0.707), (-0.707, 0.707), (0.707, -0.707), (-0.707, -0.707),
]


@dataclass(frozen=True)
class SnapTarget:
    tx: int
    ty: int
    rect: tuple[int, int, int, int]
    kind: str
    name: str
    dist_px: float


def target_point_for_rect(px: int, py: int, rect: tuple[int, int, int, int]) -> tuple[int, int]:
    """Center for compact buttons/icons; padded interior clamp for wide bars/tabs/inputs."""
    l, t, r, b = rect
    w, h = r - l, b - t
    if w <= 90 and h <= 50:
        return (l + r) // 2, (t + b) // 2
    pad_x = min(14, max(2, w // 6))
    pad_y = min(10, max(2, h // 6))
    cx = max(l + pad_x, min(r - pad_x, px))
    cy = max(t + pad_y, min(b - pad_y, py))
    return cx, cy


def dist_to_rect(px: int, py: int, rect: tuple[int, int, int, int]) -> float:
    l, t, r, b = rect
    dx = max(l - px, 0, px - r)
    dy = max(t - py, 0, py - b)
    return math.hypot(dx, dy)


class UISnapper:
    """Thread-safe async UIA control lookup near the current cursor position."""

    def __init__(self, radius_px: int = 28, poll_s: float = 0.08) -> None:
        self.radius_px = radius_px
        self.poll_s = poll_s
        self._lock = threading.Lock()
        self._query_pos: tuple[int, int] | None = None
        self._active = False
        self._last_target: SnapTarget | None = None
        self._last_seen_pos: tuple[int, int] | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.5)

    def set_query(self, px: int | None, py: int | None, active: bool) -> None:
        with self._lock:
            self._active = active
            self._query_pos = (px, py) if (px is not None and py is not None) else None
            if not active:
                self._last_target = None

    def get_target(self) -> SnapTarget | None:
        with self._lock:
            return self._last_target

    def resolve_snap(self, px: int, py: int, current_lock: SnapTarget | None = None) -> tuple[int, int, SnapTarget | None]:
        """Returns (out_x, out_y, active_target) using hysteresis breakaway."""
        if current_lock is not None:
            d_lock = dist_to_rect(px, py, current_lock.rect)
            if d_lock <= self.radius_px * 1.35:
                tx, ty = target_point_for_rect(px, py, current_lock.rect)
                return tx, ty, current_lock

        cand = self.get_target()
        if cand is not None:
            d = dist_to_rect(px, py, cand.rect)
            if d <= self.radius_px:
                tx, ty = target_point_for_rect(px, py, cand.rect)
                return tx, ty, cand
        return px, py, None

    def _run(self) -> None:
        try:
            with auto.UIAutomationInitializerInThread():
                while not self._stop.is_set():
                    with self._lock:
                        active = self._active
                        pos = self._query_pos
                    if not active or pos is None:
                        time.sleep(self.poll_s)
                        continue

                    px, py = pos
                    # Avoid redundant COM queries if cursor barely moved since last probe
                    if self._last_seen_pos is not None and math.hypot(px - self._last_seen_pos[0], py - self._last_seen_pos[1]) < 4:
                        time.sleep(self.poll_s)
                        continue

                    found = self._probe_near(px, py)
                    self._last_seen_pos = (px, py)
                    with self._lock:
                        if self._active:
                            self._last_target = found
                    time.sleep(self.poll_s)
        except Exception:
            # Never crash the app if UIA fails in the background
            with self._lock:
                self._last_target = None

    def _probe_near(self, px: int, py: int) -> SnapTarget | None:
        ring = self.radius_px * 0.62
        seen_rects: set[tuple[int, int, int, int]] = set()
        best: SnapTarget | None = None
        best_score = float("inf")

        for ox, oy in PROBE_DIRS:
            sx = int(round(px + ox * ring))
            sy = int(round(py + oy * ring))
            try:
                ctrl = auto.ControlFromPoint(sx, sy)
                if ctrl is None:
                    continue
                # Walk up at most 2 levels in case hit lands on inner text/icon child
                chosen = None
                cur = ctrl
                for _ in range(3):
                    if cur is None:
                        break
                    ctype = cur.ControlType
                    if ctype in CLICKABLE_TYPES:
                        chosen = cur
                        break
                    cur = cur.GetParentControl()
                if chosen is None:
                    continue
                if not chosen.IsEnabled or chosen.IsOffscreen:
                    continue
                br = chosen.BoundingRectangle
                rect = (int(br.left), int(br.top), int(br.right), int(br.bottom))
                if rect in seen_rects:
                    continue
                seen_rects.add(rect)
                w, h = rect[2] - rect[0], rect[3] - rect[1]
                if not (MIN_W <= w <= MAX_W and MIN_H <= h <= MAX_H):
                    continue
                d_edge = dist_to_rect(px, py, rect)
                if d_edge > self.radius_px:
                    continue
                tx, ty = target_point_for_rect(px, py, rect)
                # Prefer closer controls, slight tie-break toward smaller (more specific) controls
                score = d_edge + 0.02 * math.hypot(w, h)
                if score < best_score:
                    best_score = score
                    name = (chosen.Name or "").strip()
                    if len(name) > 28:
                        name = name[:27] + "…"
                    best = SnapTarget(
                        tx=tx,
                        ty=ty,
                        rect=rect,
                        kind=CLICKABLE_TYPES[chosen.ControlType],
                        name=name,
                        dist_px=d_edge,
                    )
            except Exception:
                continue
        return best
