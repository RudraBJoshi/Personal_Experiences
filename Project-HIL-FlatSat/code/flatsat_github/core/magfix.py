"""core/magfix.py - "virtual Z": rebuild a dead horizontal magnetometer axis from the working one.

Hardware fault (self-test 2026-11-18): sensor Z of the HMC5883L is dead (self-test 168 counts vs
243..575, still-plate noise +/-30, no response to rotation). On this mount the spin axis is sensor X,
so Y and Z are the two horizontal axes:
    y = oy + H*sin(theta)      z = oz + H*cos(theta)
Y is healthy, so (y-oy)/H gives sin(theta); cos(theta) = +/- sqrt(1 - sin^2). The sign comes from the
direction the plate turns (dy/dt = H*w*cos(theta)).

LIMITS (keep in the docs): this is derived from Y, not measured. It carries no information Y does not.
It is poorly conditioned where Y is near +/-H (cos ~ 0), and it needs the rotation sense (one bit).
It lets the heading be computed from ONE axis; it cannot add an independent check beyond Y.
"""
import math
from dataclasses import dataclass
import numpy as np


@dataclass
class VirtualZ:
    oy: float          # Y offset (hard iron), counts
    h: float           # horizontal field amplitude, counts
    sense: int = 1     # +1/-1: sign of the rotation (w) in the frame where y = H sin(theta)

    @staticmethod
    def fit(y, lo_pct=2.0, hi_pct=98.0):
        """Fit oy and H from a calibration spin that covers full turns (robust to spikes)."""
        y = np.asarray(y, float)
        lo, hi = np.percentile(y, [lo_pct, hi_pct])
        return VirtualZ(oy=float((hi + lo) / 2), h=float((hi - lo) / 2))

    def u(self, y):
        """sin(theta) estimate, clipped to [-1, 1]."""
        return np.clip((np.asarray(y, float) - self.oy) / self.h, -1.0, 1.0)

    def z(self, y, smooth=5, deadband=0.02):
        """Virtual Z (counts, offset removed) for a sequence of Y samples (time order)."""
        u = self.u(y)
        n = len(u)
        k = max(1, int(smooth))
        us = np.convolve(u, np.ones(k) / k, mode="same") if k > 1 else u
        du = np.gradient(us)
        sign = np.ones(n)
        last = 1.0
        for i in range(n):
            if abs(du[i]) > deadband * 0.1:       # hold the last sign when the slope is ~0
                last = math.copysign(1.0, du[i] * self.sense)
            sign[i] = last
        return self.h * sign * np.sqrt(1.0 - u * u)

    def heading_rad(self, y):
        """theta from (sin, cos) = (u, z/H); unwrap before differencing."""
        u = self.u(y)
        return np.arctan2(u, self.z(y) / self.h)


class MagGyroCheck:
    """Streaming mag-vs-gyro consistency residual using the virtual-Z heading.

    update(mag_y, gyro_angle_deg) -> residual_deg or None.
    gyro_angle_deg: the gyro-integrated angle about the spin axis (continuous, not wrapped), in the same
    sign convention as VirtualZ.sense (sense=-1 when the plate turns clockwise and the gyro angle falls).
    residual = (change in mag heading) - (change in gyro angle) over `window` samples; ~0 when consistent.
    Returns None until the window is full or while the plate is too slow (heading sign is ambiguous).
    armed: pass True only while the plate is COMMANDED to spin at steady speed (from the motor controller /
    commanded predictor, never from the gyro). During ramps, stops and rest the heading direction is ambiguous
    and the residual is large for reasons that are not attacks (measured: 90 of 1078 samples per clean run).
    """

    def __init__(self, vz: "VirtualZ", window: int = 45, min_rate_dps: float = 10.0,
                 smooth: int = 3, slope_thr: float = 0.004, dt: float = 1 / 15):
        self.vz, self.window, self.min_rate = vz, window, min_rate_dps
        self.smooth, self.slope_thr, self.dt = smooth, slope_thr, dt
        self.reset()

    def reset(self):
        from collections import deque
        self._u = deque(maxlen=self.smooth)
        self._prev_us = None
        self._sign = 1.0
        self._sign_known = False     # until the slope is seen, the heading branch is a guess
        self._hd_prev = None
        self._hd = 0.0
        self._hist = deque(maxlen=self.window + 1)   # (mag heading unwrapped deg, gyro angle deg)

    def update(self, mag_y: float, gyro_angle_deg: float, gyro_rate_dps: float, armed: bool = True):
        u = float(self.vz.u(mag_y))
        self._u.append(u)
        us = sum(self._u) / len(self._u)
        if self._prev_us is not None and abs(us - self._prev_us) > self.slope_thr:
            self._sign = math.copysign(1.0, (us - self._prev_us) * self.vz.sense)
            self._sign_known = True
        self._prev_us = us
        hd = math.degrees(math.atan2(us, self._sign * math.sqrt(max(0.0, 1.0 - us * us))))
        if self._hd_prev is None:
            self._hd = hd
        else:
            self._hd += (hd - self._hd_prev + 180.0) % 360.0 - 180.0
        self._hd_prev = hd
        if self._sign_known:
            # Samples taken before the rotation direction is known sit on a possibly wrong heading branch;
            # keeping them in the window gave an 88 deg first residual (and a false alarm) after every restart.
            self._hist.append((self._hd, gyro_angle_deg))
        if not armed or len(self._hist) <= self.window:
            return None
        (h0, g0), (h1, g1) = self._hist[0], self._hist[-1]
        # Gate on how fast the MAG heading moves, never on the gyro's own reported rate: a freeze attack
        # drives the gyro rate to zero and would otherwise switch the check off exactly when it is needed.
        mag_rate = abs(h1 - h0) / (self.window * self.dt)
        if max(mag_rate, abs(gyro_rate_dps)) < self.min_rate:
            return None
        return (h1 - h0) - (g1 - g0)
