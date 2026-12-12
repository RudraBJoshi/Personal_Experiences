"""core/spinwatch.py - detects "motor commanded but the plate is not turning" (HW-101).

Fed with the RAW gyro spin rate (before attack injection, so a gyro-freeze attack cannot trip it).
After `settle_s` of commanded spin it needs `window_s` of samples; if the median |rate| over that
window is below `min_fraction` of the commanded rate, it fires once.
"""
from __future__ import annotations

import statistics
import time
from collections import deque
from typing import Callable, Deque, Optional, Tuple


class SpinWatch:
    def __init__(self, settle_s: float = 8.0, window_s: float = 4.0, min_fraction: float = 0.25,
                 clock: Callable[[], float] = time.monotonic):
        self.settle_s, self.window_s, self.min_fraction, self._clock = settle_s, window_s, min_fraction, clock
        self._cmd: Optional[float] = None
        self._t0 = 0.0
        self._win: Deque[Tuple[float, float]] = deque()
        self.fired = False
        self.last_median: Optional[float] = None

    def command(self, dps: Optional[float]) -> None:
        """A new spin command (or None / 0 = stopped): restart the settle timer."""
        self._cmd = None if not dps else abs(float(dps))
        self._t0 = self._clock()
        self._win.clear()
        self.fired = False

    @property
    def active(self) -> bool:
        return self._cmd is not None and self._clock() - self._t0 >= self.settle_s

    def update(self, gyro_dps: float) -> bool:
        """Feed one sample. True exactly once, when the plate is judged not to be turning."""
        if self._cmd is None or self.fired:
            return False
        now = self._clock()
        if now - self._t0 < self.settle_s:
            return False
        self._win.append((now, abs(float(gyro_dps))))
        while self._win and now - self._win[0][0] > self.window_s:
            self._win.popleft()
        if now - self._win[0][0] < 0.9 * self.window_s or len(self._win) < 5:
            return False
        self.last_median = statistics.median(v for _t, v in self._win)
        if self.last_median < self.min_fraction * self._cmd:
            self.fired = True
            return True
        return False
