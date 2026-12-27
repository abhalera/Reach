"""Two-axis wheel gesture motion with quantized Windows wheel output."""

from __future__ import annotations

import math


class ScrollMotion:
    """Convert aim movement into wheel units and optional release momentum.

    ``pos`` is an (x, y) screen-pixel position with positive y downward.
    Returned wheel deltas are signed multiples of 120.
    """

    _PIXELS_PER_NOTCH = 60.0
    _LOCK_DISTANCE = 9.0
    _LOCK_RATIO = 1.35
    _TAP_MAX_TIME = 0.38
    _TAP_RADIUS = 8.0
    _MOMENTUM_TAU = 0.19
    _MOMENTUM_MIN = 90.0  # wheel units per second
    _MOMENTUM_MAX_TIME = 0.85
    _MAX_VELOCITY = 4800.0

    def __init__(self, speed: float = 1.0, natural: bool = False, momentum: bool = True):
        self.speed = max(0.01, float(speed))
        self.natural = bool(natural)
        self.momentum = bool(momentum)
        self.reset()

    @property
    def active(self) -> bool:
        return self._active

    @property
    def inertia(self) -> bool:
        return self._inertia

    def reset(self) -> None:
        self._active = False
        self._inertia = False
        self._zoom = False
        self._axis: str | None = None
        self._start_time = self._last_time = 0.0
        self._start_pos = self._last_pos = (0.0, 0.0)
        self._travel_x = self._travel_y = 0.0
        self._path_length = 0.0
        self._velocity = 0.0  # quantized wheel units per second, signed
        self._residual = 0.0
        self._inertia_elapsed = 0.0

    def begin(self, now: float, pos: tuple[float, float], zoom: bool = False) -> None:
        self.reset()
        self._active = True
        self._zoom = bool(zoom)
        self._start_time = self._last_time = float(now)
        self._start_pos = self._last_pos = (float(pos[0]), float(pos[1]))

    def update(self, now: float, pos: tuple[float, float]) -> list[tuple[str, int]]:
        if not self._active:
            return []
        now = float(now)
        current = (float(pos[0]), float(pos[1]))
        dt = now - self._last_time
        if dt <= 0:
            return []
        dx, dy = current[0] - self._last_pos[0], current[1] - self._last_pos[1]
        self._last_time, self._last_pos = now, current
        self._travel_x += dx
        self._travel_y += dy
        self._path_length += math.hypot(dx, dy)

        if self._axis is None and math.hypot(self._travel_x, self._travel_y) >= self._LOCK_DISTANCE:
            if self._zoom:
                self._axis = "v"
            elif abs(self._travel_x) >= abs(self._travel_y) * self._LOCK_RATIO:
                self._axis = "h"
            elif abs(self._travel_y) >= abs(self._travel_x) * self._LOCK_RATIO:
                self._axis = "v"
            else:
                self._axis = "h" if abs(self._travel_x) > abs(self._travel_y) else "v"

        if self._axis is None:
            return []
        movement = dy if self._axis == "v" else dx
        # Fast hand motion earns a larger wheel response while slow motion stays precise.
        sample_dt = max(dt, 0.008)
        px_rate = abs(movement) / sample_dt
        gain = 1.0 + min(2.0, px_rate / 1800.0)
        sign = -1.0 if self.natural else 1.0
        delta = movement * (120.0 / self._PIXELS_PER_NOTCH) * self.speed * gain * sign
        if self._axis == "v":
            delta = -delta  # swipe up produces positive wheel motion by default
        self._velocity = max(-self._MAX_VELOCITY, min(
            self._MAX_VELOCITY, self._velocity * 0.55 + (delta / sample_dt) * 0.45
        ))
        return self._emit(self._axis, delta)

    def end(self, now: float) -> list[tuple[str, int]]:
        if not self._active:
            return []
        now = float(now)
        duration = max(0.0, now - self._start_time)
        travel = math.hypot(self._travel_x, self._travel_y)
        events: list[tuple[str, int]] = []
        if (not self._zoom and self._path_length <= self._TAP_RADIUS
                and travel <= self._TAP_RADIUS and duration <= self._TAP_MAX_TIME):
            events.append(("middle", 0))
        self._active = False
        self._inertia_elapsed = 0.0
        self._inertia = bool(
            self.momentum and not self._zoom and self._axis is not None
            and abs(self._velocity) >= self._MOMENTUM_MIN
        )
        if not self._inertia:
            self._velocity = 0.0
            self._residual = 0.0
        return events

    def tick(self, now: float) -> list[tuple[str, int]]:
        if not self._inertia or self._axis is None:
            return []
        dt = max(0.0, min(float(now) - self._last_time, 0.1))
        if dt <= 0:
            return []
        self._last_time = float(now)
        self._inertia_elapsed += dt
        decay = math.exp(-dt / self._MOMENTUM_TAU)
        average_velocity = self._velocity * (1.0 + decay) * 0.5
        events = self._emit(self._axis, average_velocity * dt)
        self._velocity *= decay
        if (abs(self._velocity) < self._MOMENTUM_MIN or
                self._inertia_elapsed >= self._MOMENTUM_MAX_TIME):
            self._inertia = False
            self._velocity = 0.0
            self._residual = 0.0
        return events

    def _emit(self, axis: str, delta: float) -> list[tuple[str, int]]:
        total = self._residual + delta
        units = int(abs(total) // 120.0) * (1 if total >= 0 else -1)
        self._residual = total - units * 120.0
        return [(axis, units * 120)] if units else []
