"""
mount.py — host-side IMU mounting-orientation correction
=========================================================
The GY-87 sits on a bracket, so its axes are NOT aligned with the plate's
spin axis.  Instead of guessing a rotation in firmware (and reflashing the
Mega every time the bracket changes), the correction is measured from real
data and applied here, on the laptop, to every packet the bridge emits.

Convention (body-frame / right-multiplication, same as physics.py)
------------------------------------------------------------------
    q_body = q_sensor ⊗ m          m = mount quaternion, unit, [w, x, y, z]
    v_body = m* ⊗ (0, v_sensor) ⊗ m   (applied to gyro and mag vectors)

so the vector part is an ordinary rotation by R = R(m*).

Calibration (see calibrate_mount.py)
------------------------------------
While the plate is turned by hand about the motor axis, the gyro vector
is (almost always) parallel to that axis.  The spin axis in the sensor
frame, u, is the principal direction of the gyro samples (PCA); its sign
is fixed by turning the plate COUNTER-CLOCKWISE viewed from above.
m is then chosen so that R(m*) maps u -> +Z, i.e. m = conj(q_uz) where
q_uz is the shortest rotation taking u onto +Z.

The rotation about Z itself (which plate edge the sensor X axis points
along) is not observable from spin data and does not matter for Z-spin.

The calibration is measured on the data AS RECEIVED, so any rotation the
firmware already applies is absorbed automatically (no reflash needed).
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
from dataclasses import dataclass, replace
from typing import Optional

import numpy as np

from core.packet import TelemetryPacket

log = logging.getLogger(__name__)

DEFAULT_PATH = "mount_calibration.json"

_Z = np.array([0.0, 0.0, 1.0])


# ── tiny quaternion helpers (Hamilton, [w, x, y, z]) ───────────────────────────
def _qmul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array([
        aw*bw - ax*bx - ay*by - az*bz,
        aw*bx + ax*bw + ay*bz - az*by,
        aw*by - ax*bz + ay*bw + az*bx,
        aw*bz + ax*by - ay*bx + az*bw,
    ])


def _qconj(q: np.ndarray) -> np.ndarray:
    return np.array([q[0], -q[1], -q[2], -q[3]])


def _rotate(q: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Rotate vector v by unit quaternion q:  q ⊗ (0,v) ⊗ q*."""
    return _qmul(_qmul(q, np.array([0.0, *v])), _qconj(q))[1:]


def quat_between_to_z(u: np.ndarray) -> np.ndarray:
    """Shortest-arc unit quaternion that rotates unit vector u onto +Z."""
    u = np.asarray(u, dtype=float)
    u = u / np.linalg.norm(u)
    c = float(u @ _Z)
    if c > 1.0 - 1e-12:
        return np.array([1.0, 0.0, 0.0, 0.0])
    if c < -1.0 + 1e-12:                       # exactly upside down: 180° about X
        return np.array([0.0, 1.0, 0.0, 0.0])
    q = np.array([1.0 + c, *np.cross(u, _Z)])
    return q / np.linalg.norm(q)


# ── estimation result ──────────────────────────────────────────────────────────
@dataclass
class AxisEstimate:
    axis_sensor : np.ndarray   # unit spin axis in the received sensor frame
    purity      : float        # fraction of gyro energy along that axis (1 = perfect)
    sign_ratio  : float        # |Σ ω·u| / Σ|ω·u|  (1 = turned one way only)
    rms_rate    : float        # rad/s, RMS gyro magnitude
    n           : int

    @property
    def ok(self) -> bool:
        return self.purity >= 0.90 and self.sign_ratio >= 0.5


# ── mount correction ───────────────────────────────────────────────────────────
@dataclass(frozen=True)
class MountCorrection:
    m: tuple = (1.0, 0.0, 0.0, 0.0)      # (w, x, y, z)
    meta: Optional[dict] = None
    # Optional 2-D magnetometer correction for motion about the spin axis (body Z):
    #   [mx', my'] = W @ ([mx, my] - center)    mz unchanged
    # maps the measured ellipse onto a circle. See calibrate_mag.py / fit_mag_ellipse().
    mag_center: Optional[tuple] = None   # (cx, cy) counts, body frame
    mag_w: Optional[tuple] = None        # (w00, w01, w10, w11)

    # construction -------------------------------------------------------------
    @classmethod
    def identity(cls) -> "MountCorrection":
        return cls()

    @classmethod
    def from_spin_axis(cls, u, meta: Optional[dict] = None) -> "MountCorrection":
        q_uz = quat_between_to_z(np.asarray(u, dtype=float))
        m = _qconj(q_uz)
        return cls(tuple(float(x) for x in m), meta)

    @staticmethod
    def estimate_spin_axis(gyro: np.ndarray, min_rms_rad_s: float = 0.10) -> AxisEstimate:
        """
        gyro: (N, 3) rad/s samples taken while the plate is turned about the
        motor axis, COUNTER-CLOCKWISE viewed from above.
        """
        g = np.asarray(gyro, dtype=float)
        if g.ndim != 2 or g.shape[1] != 3 or len(g) < 5:
            raise ValueError("need an (N>=5, 3) array of gyro samples")
        rms = float(np.sqrt(np.mean(np.sum(g * g, axis=1))))
        if rms < min_rms_rad_s:
            raise ValueError(
                f"plate barely moved (RMS {math.degrees(rms):.1f}°/s); "
                f"turn it at least ~10°/s about the motor axis"
            )
        # principal direction of the gyro samples (eigenvector of ΣωωT)
        scatter = g.T @ g
        w, v = np.linalg.eigh(scatter)
        u = v[:, -1]
        purity = float(w[-1] / max(w.sum(), 1e-12))
        proj = g @ u
        denom = float(np.sum(np.abs(proj)))
        sign_ratio = abs(float(proj.sum())) / max(denom, 1e-12)
        if proj.sum() < 0:
            u = -u
        return AxisEstimate(u, purity, sign_ratio, rms, len(g))

    # application --------------------------------------------------------------
    @property
    def has_mag_cal(self) -> bool:
        return self.mag_center is not None and self.mag_w is not None

    @property
    def is_identity(self) -> bool:
        return self.m == (1.0, 0.0, 0.0, 0.0) and not self.has_mag_cal

    def with_mag(self, center, w) -> "MountCorrection":
        """Copy of this correction with the 2-D magnetometer ellipse->circle map set."""
        c = tuple(float(x) for x in center)
        ww = tuple(float(x) for x in np.asarray(w, dtype=float).reshape(4))
        return replace(self, mag_center=c, mag_w=ww)

    def without_mag(self) -> "MountCorrection":
        return replace(self, mag_center=None, mag_w=None)

    def correct_mag(self, mag_body) -> np.ndarray:
        """Apply the 2-D ellipse->circle map to a body-frame magnetometer vector."""
        v = np.array(mag_body, dtype=float)
        if self.has_mag_cal:
            W = np.array(self.mag_w, dtype=float).reshape(2, 2)
            v[:2] = W @ (v[:2] - np.array(self.mag_center, dtype=float))
        return v

    def rotate_vector(self, v) -> np.ndarray:
        """v_body = m* ⊗ v ⊗ m  =  rotation of v by m*."""
        return _rotate(_qconj(np.array(self.m)), np.asarray(v, dtype=float))

    def rotate_quaternion(self, q) -> np.ndarray:
        """q_body = q_sensor ⊗ m (renormalised)."""
        out = _qmul(np.asarray(q, dtype=float), np.array(self.m))
        return out / np.linalg.norm(out)

    def apply(self, pkt: TelemetryPacket) -> TelemetryPacket:
        if self.is_identity:
            return pkt
        q = self.rotate_quaternion(pkt.quaternion)
        g = self.rotate_vector(pkt.gyro)
        mg = self.correct_mag(self.rotate_vector(pkt.mag))
        clamp = lambda x: int(max(-32768, min(32767, round(float(x)))))
        return replace(
            pkt,
            q_w=float(q[0]), q_x=float(q[1]), q_y=float(q[2]), q_z=float(q[3]),
            gyro_x=float(g[0]), gyro_y=float(g[1]), gyro_z=float(g[2]),
            mag_x=clamp(mg[0]), mag_y=clamp(mg[1]), mag_z=clamp(mg[2]),
        )

    # persistence --------------------------------------------------------------
    def to_json(self, path: str = DEFAULT_PATH) -> None:
        data = {"m": list(self.m), "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                "convention": "q_body = q_sensor * m ; v_body = conj(m) * v * m"}
        if self.has_mag_cal:
            data["mag_center"] = list(self.mag_center)
            data["mag_w"] = list(self.mag_w)
        if self.meta:
            data.update(self.meta)
        with open(path, "w") as f:
            json.dump(data, f, indent=2)

    @classmethod
    def from_json(cls, path: str = DEFAULT_PATH) -> "MountCorrection":
        with open(path) as f:
            data = json.load(f)
        m = np.array(data["m"], dtype=float)
        if m.shape != (4,) or abs(np.linalg.norm(m) - 1.0) > 1e-3:
            raise ValueError(f"{path}: 'm' must be a unit quaternion, got {m}")
        m = m / np.linalg.norm(m)
        mc = cls(tuple(float(x) for x in m))
        if "mag_center" in data and "mag_w" in data:
            c, w = np.array(data["mag_center"], float), np.array(data["mag_w"], float)
            if c.shape != (2,) or w.shape != (4,) or not np.all(np.isfinite(c)) or not np.all(np.isfinite(w)):
                raise ValueError(f"{path}: bad mag calibration (center {c}, W {w})")
            mc = mc.with_mag(c, w)
        return mc


@dataclass
class MagEllipseFit:
    center    : np.ndarray    # (2,) counts
    w         : np.ndarray    # (2,2) ellipse -> circle map
    semi_major: float
    semi_minor: float
    z_mean    : float
    z_std     : float
    resid_pct : float         # std/mean of the corrected radius, % (inflated by sensor noise on the squashed axis)
    coverage  : int           # occupied angle bins out of 12
    n         : int
    half_diff_pct: float = 0.0   # disagreement between fits of the 1st and 2nd half of the data, %

    @property
    def ratio(self) -> float:
        return self.semi_major / max(self.semi_minor, 1e-9)

    @property
    def ok(self) -> bool:
        return (self.coverage >= 10 and self.semi_minor > 5.0 and self.ratio < 10.0
                and self.half_diff_pct < 20.0)


def _fit_ellipse_core(x: np.ndarray, y: np.ndarray):
    """Direct conic fit -> (center(2,), semi(2,) [major, minor], V(2,2) axes as columns)."""
    mx, my = x.mean(), y.mean()
    sc = max(float(np.std(x)), float(np.std(y)), 1e-9)
    u, v = (x - mx) / sc, (y - my) / sc
    D = np.c_[u * u, u * v, v * v, u, v, np.ones_like(u)]
    _, _, Vt = np.linalg.svd(D, full_matrices=False)
    A_, B_, C_, D_, E_, F_ = Vt[-1]
    M2 = np.array([[A_, B_ / 2], [B_ / 2, C_]])
    if np.linalg.det(M2) <= 0:
        raise ValueError("samples do not form an ellipse (turn the plate through full turns)")
    c = np.linalg.solve(2 * M2, -np.array([D_, E_]))
    k = c @ M2 @ c - F_
    if k < 0:                                            # fix the overall sign
        M2, k = -M2, -k
    lam, V = np.linalg.eigh(M2)
    if np.any(lam <= 0) or k <= 0:
        raise ValueError("samples do not form an ellipse (turn the plate through full turns)")
    semi = np.sqrt(k / lam) * sc                         # semi-axes in counts (aligned with V columns)
    return np.array([mx, my]) + c * sc, semi, V


def fit_mag_ellipse(mag_body: np.ndarray) -> MagEllipseFit:
    """
    Fit an ellipse to the (x, y) of body-frame magnetometer samples recorded while the plate
    turns about body Z, and return the map that turns it into a circle of radius = semi-major.

    Only valid for motion about the spin axis (the only motion in the experiments); the axial
    component (mz) is left untouched. The samples must be in time order and cover >= 2 turns so
    the two halves can be cross-checked.
    """
    B = np.asarray(mag_body, dtype=float)
    if B.ndim != 2 or B.shape[1] != 3 or len(B) < 30:
        raise ValueError("need an (N>=30, 3) array of body-frame mag samples")
    x, y = B[:, 0], B[:, 1]
    center, semi, V = _fit_ellipse_core(x, y)
    r0 = float(semi.max())
    W = r0 * (V @ np.diag(1.0 / semi) @ V.T)
    P = (np.c_[x, y] - center) @ W.T
    r = np.hypot(P[:, 0], P[:, 1])
    ang = np.arctan2(P[:, 1], P[:, 0])
    bins = np.histogram(ang, bins=12, range=(-math.pi, math.pi))[0]
    # repeatability: fit the two halves separately
    h = len(B) // 2
    try:
        c1, s1, _ = _fit_ellipse_core(x[:h], y[:h])
        c2, s2, _ = _fit_ellipse_core(x[h:], y[h:])
        rat1, rat2 = s1.max() / s1.min(), s2.max() / s2.min()
        d = max(abs(rat1 - rat2) / max(rat1, rat2),
                abs(s1.max() - s2.max()) / max(s1.max(), s2.max()),
                float(np.linalg.norm(c1 - c2)) / max(s1.max(), s2.max(), 1e-9))
        half_diff = 100.0 * d
    except ValueError:
        half_diff = 100.0
    return MagEllipseFit(center, W, float(semi.max()), float(semi.min()), float(B[:, 2].mean()),
                         float(B[:, 2].std()), float(100.0 * r.std() / max(r.mean(), 1e-9)),
                         int(np.count_nonzero(bins >= 2)), len(B), half_diff)


def load_mount(path: Optional[str] = None) -> Optional[MountCorrection]:
    """
    path given  -> load it (FileNotFoundError if missing: the user asked for it).
    path None   -> auto-load ./mount_calibration.json if present, else None.
    """
    if path is not None:
        mc = MountCorrection.from_json(path)
        log.info(f"Mount correction loaded from {path}: m={tuple(round(x, 4) for x in mc.m)}")
        return mc
    if os.path.exists(DEFAULT_PATH):
        mc = MountCorrection.from_json(DEFAULT_PATH)
        log.info(f"Mount correction auto-loaded from {DEFAULT_PATH}: "
                 f"m={tuple(round(x, 4) for x in mc.m)}")
        return mc
    return None
