"""core/rawlog.py - per-packet diagnostic log for the host pipeline (main.py --raw-log FILE.csv).

Written for the 2026-11-20 live run where the physics residual (host-integrated attitude vs the attitude the
Mega reports) crept from 0.4 to 4 deg in 100 s and then jumped by +66.8 and +49.2 deg inside single, normal
68 ms packet intervals. One row per packet shows both sides of that comparison, so the cause can be read off:

    gyro_*     what the pipeline saw (after attack injection), rad/s      gyro_dps   its magnitude
    sgyro_*    the same packet in the raw sensor frame (before the mount rotation)
    q_*        reported quaternion              pq_*  the host's predicted quaternion
    residual_deg / res_step_deg   residual and its change since the previous packet
    rep_step_deg   how far the REPORTED attitude moved since the previous packet
    exp_step_deg   how far the gyro says it should have moved (gyro_dps * dt)
    win_residual_deg   the windowed residual the detector actually sees (core/winresid.py); nan if not given
A residual step of more than `step_deg` in one packet also prints one console warning that says which side moved.
"""
from __future__ import annotations

import logging
import math
import time
from typing import Callable, Optional

from core.physics import quat_angular_distance_deg

COLUMNS = ["t_ms", "dt_ms", "wall_s", "gyro_x", "gyro_y", "gyro_z", "gyro_dps", "sgyro_x", "sgyro_y", "sgyro_z",
           "q_w", "q_x", "q_y", "q_z", "pq_w", "pq_x", "pq_y", "pq_z",
           "residual_deg", "res_step_deg", "rep_step_deg", "exp_step_deg", "cusum", "alert", "injected", "initialized",
           "win_residual_deg"]    # last: the windowed residual the detector actually sees (nan if not given)

log = logging.getLogger(__name__)


def verdict(rep_step: float, exp_step: float, margin: float = 15.0) -> str:
    """Which side of the comparison moved?"""
    if rep_step - exp_step > margin:
        return "the REPORTED quaternion jumped (firmware / sensor side)"
    if exp_step - rep_step > margin:
        return "the GYRO sample implies far more rotation than the reported attitude shows (gyro glitch or a clamp in the firmware)"
    return "both sides agree on this packet, so look at the timing and the earlier packets"


class RawPacketLog:
    def __init__(self, path: str, step_deg: float = 10.0, warn_every_s: float = 5.0,
                 clock: Callable[[], float] = time.monotonic, logger: logging.Logger = log):
        self.path, self.step_deg, self.warn_every_s, self._clock, self._log = path, step_deg, warn_every_s, clock, logger
        self._f = None
        self._closed = False
        self._t_start: Optional[float] = None
        self._prev_ts: Optional[int] = None
        self._prev_res = 0.0
        self._prev_q = None
        self._last_warn = -1e18
        self.rows = 0
        self.steps = 0

    def record(self, raw_pkt, pkt, result, alert=None, sensor_pkt=None, win_residual=None) -> None:
        """raw_pkt = bridge packet (pre-injection), pkt = pipeline packet (post-injection),
        result = PhysicsResult, alert = DetectionAlert or None, sensor_pkt = bridge.last_raw (sensor frame)."""
        if self._closed:
            return
        now = self._clock()
        if self._f is None:
            self._f = open(self.path, "w", buffering=1)
            self._f.write(",".join(COLUMNS) + "\n")
            self._t_start = now
        dt_ms = 0 if self._prev_ts is None else pkt.timestamp_ms - self._prev_ts
        gx, gy, gz = pkt.gyro_x, pkt.gyro_y, pkt.gyro_z
        dps = math.degrees(math.sqrt(gx * gx + gy * gy + gz * gz))
        s = sensor_pkt or raw_pkt
        rq, pq = result.reported_q, result.predicted_q
        rep_step = 0.0 if self._prev_q is None else quat_angular_distance_deg(self._prev_q, rq)
        exp_step = dps * max(dt_ms, 0) / 1000.0
        res = float(result.residual_deg)
        res_step = res - self._prev_res if result.initialized else 0.0
        injected = int(pkt is not raw_pkt and (pkt.gyro != raw_pkt.gyro or pkt.quaternion != raw_pkt.quaternion))
        vals = [pkt.timestamp_ms, dt_ms, now - self._t_start, gx, gy, gz, dps, s.gyro_x, s.gyro_y, s.gyro_z,
                *rq, *pq, res, res_step, rep_step, exp_step,
                (alert.cusum_stat if alert else 0.0), int(bool(alert and alert.triggered)), injected,
                int(bool(result.initialized)), float("nan") if win_residual is None else float(win_residual)]
        self._f.write(",".join(str(v) if isinstance(v, int) else f"{float(v):.6g}" for v in vals) + "\n")
        self.rows += 1
        if result.initialized and abs(res_step) > self.step_deg:
            self.steps += 1
            if now - self._last_warn >= self.warn_every_s:
                self._last_warn = now
                self._log.warning(
                    f"RESIDUAL STEP t={pkt.timestamp_ms}ms: {self._prev_res:.1f} -> {res:.1f} deg in one packet "
                    f"(dt={dt_ms}ms). Reported attitude moved {rep_step:.1f} deg; the gyro ({dps:.0f} dps) implies "
                    f"{exp_step:.1f} deg: {verdict(rep_step, exp_step)}")
        self._prev_ts, self._prev_res, self._prev_q = pkt.timestamp_ms, res, rq

    def close(self) -> None:
        self._closed = True
        if self._f is not None:
            self._f.close()
            self._f = None
