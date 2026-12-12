"""core/magstage.py - live mag-vs-gyro check stage for main.py (opt-in).

Uses the baseline JSON written by tune_baseline.py. Frame rule: mag input is the RAW sensor-frame Y
(bridge.last_raw), gyro input is the body-frame spin-axis rate of the packet AFTER attack injection.
`armed` comes only from what the host COMMANDED (never from the gyro): spin commanded, non-zero, and
`settle_s` elapsed since the command (the plate has finished ramping).
"""
import json
import logging
import time
from dataclasses import dataclass
from typing import Callable, Optional

from core.magfix import VirtualZ, MagGyroCheck

log = logging.getLogger(__name__)


@dataclass
class MagCheckResult:
    residual_deg: Optional[float]   # None while unarmed / window not full / plate too slow
    armed: bool
    cusum: float
    alarm: bool


class MagCheckStage:
    def __init__(self, baseline: dict, settle_s: float = 8.0,
                 clock: Callable[[], float] = time.monotonic,
                 autocal_s: Optional[float] = None):
        v, m = baseline["virtual_z"], baseline["mag_check"]
        self.vz = VirtualZ(oy=v["oy"], h=v["h"], sense=int(v["sense"]))
        self._base_oy, self._base_h = float(v["oy"]), float(v["h"])
        self._mk = lambda: MagGyroCheck(self.vz, window=int(m["window"]),
                                        min_rate_dps=float(m["min_rate_dps"]), dt=float(m["dt"]))
        self.chk = self._mk()
        self.cutoff = float(m["cutoff_deg"])
        c = baseline.get("cusum")
        self.k = float(c["k"]) if c else None
        self.threshold = float(c["threshold"]) if c else None
        if c is None:
            log.warning("mag check: no CUSUM in baseline, using a plain cutoff. Expect isolated false alarms "
                        "(~0.5% of samples) until tune_baseline.py is run on 20+ clean dynamic runs.")
        # Self-calibration: the Y offset and amplitude change between sessions (measured 2026-11-20:
        # offset -63.5 -> +24, amplitude 300 -> 335 counts), so refit them on the first autocal_s seconds
        # of armed steady spin (and at least one full turn) of every run. Sense is kept from the baseline.
        self.autocal_s = float(autocal_s if autocal_s is not None else m.get("autocal_s", 0.0) or 0.0)
        self._reset_cal()
        self.settle_s, self._clock = settle_s, clock
        self._cmd_dps = 0.0
        self._t_cmd = None
        self._angle = 0.0
        self._t_prev = None
        self._S = 0.0

    def _reset_cal(self):
        self._cal_y = []
        self._cal_t0 = None
        self._cal_a0 = 0.0
        self.calibrated = self.autocal_s <= 0.0

    @classmethod
    def from_json(cls, path, **kw):
        return cls(json.load(open(path)), **kw)

    def command(self, dps: float):
        """Call whenever the host sends SPIN <dps> (or STOP = 0)."""
        self._cmd_dps = float(dps)
        self._t_cmd = self._clock()
        self.chk = self._mk()
        self._S = 0.0
        self._reset_cal()
        if self.autocal_s > 0.0:
            self.vz.oy, self.vz.h = self._base_oy, self._base_h

    @property
    def armed(self) -> bool:
        return (self._cmd_dps != 0.0 and self._t_cmd is not None
                and self._clock() - self._t_cmd >= self.settle_s)

    def update(self, raw_mag_y: float, gyro_z_dps: float, t_s: float) -> MagCheckResult:
        if self._t_prev is not None:
            dt = t_s - self._t_prev
            if 0.0 < dt < 0.5:                      # ignore clock jumps / long gaps
                self._angle += gyro_z_dps * dt
        self._t_prev = t_s
        armed = self.armed
        if not self.calibrated:
            if armed:
                self._autocal_step(raw_mag_y, t_s)
            return MagCheckResult(None, armed, 0.0, False)
        r = self.chk.update(raw_mag_y, self._angle, gyro_z_dps, armed=armed)
        if r is None:
            if not armed:
                self._S = 0.0
            return MagCheckResult(None, armed, self._S, False)
        if self.k is not None:
            self._S = max(0.0, self._S + abs(r) - self.k)
            alarm = self._S > self.threshold
        else:
            alarm = abs(r) > self.cutoff
        return MagCheckResult(r, armed, self._S, alarm)

    def _autocal_step(self, y: float, t_s: float):
        if self._cal_t0 is None:
            self._cal_t0, self._cal_a0 = t_s, self._angle
        self._cal_y.append(float(y))
        if t_s - self._cal_t0 < self.autocal_s or abs(self._angle - self._cal_a0) < 360.0:
            return
        fit = VirtualZ.fit(self._cal_y)
        if not (50.0 <= fit.h <= 1000.0):
            log.warning(f"mag autocal rejected (H={fit.h:.0f} counts); is the plate spinning? restarting")
            self._cal_y, self._cal_t0 = [], None
            return
        self.vz.oy, self.vz.h = fit.oy, fit.h
        self.chk = self._mk()           # rebuilt around the same (mutated) VirtualZ; fresh window
        self._S = 0.0
        self.calibrated = True
        log.info(f"mag-vs-gyro self-calibrated on {len(self._cal_y)} samples: oy={fit.oy:.1f} H={fit.h:.1f} "
                 f"(baseline file: oy={self._base_oy:.1f} H={self._base_h:.1f})")
