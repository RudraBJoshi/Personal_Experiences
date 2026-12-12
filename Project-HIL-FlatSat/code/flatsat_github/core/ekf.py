"""
ekf.py — Extended Kalman Filter for attitude estimation
=========================================================
Fuses gyroscope (prediction step) and magnetometer (update step)
into a clean quaternion state estimate.

State vector: x = [q_w, q_x, q_y, q_z]  (unit quaternion)
Measurement:  z = [mag_x, mag_y, mag_z]  (normalized magnetometer)

The EKF provides a cleaner residual signal than raw sensor output
because it smooths gyro noise before handing off to the physics engine.

Usage:
    ekf = EKF()
    ekf.initialize(first_packet)
    for pkt in stream:
        q_est = ekf.update(pkt)
"""

import math
import numpy as np
from typing import Optional
from core.packet import TelemetryPacket


# ── default noise covariances (tuned for MPU-6050 + HMC5883L) ─────────────────
# Process noise Q: gyroscope noise variance (rad/s)²
Q_GYRO_VAR      = (math.radians(0.1))**2   # ~0.1 deg/s noise floor
# Measurement noise R: magnetometer noise variance (normalized counts)²
R_MAG_VAR       = 0.01 ** 2

# Magnetometer health gate: an update is skipped when its normalized innovation
# squared  yT S^-1 y  exceeds this (chi-square, 3 dof, 99.9 %).  A magnetometer
# that is distorted or has a dead axis then cannot pull the attitude estimate;
# the filter falls back to gyro-only prediction.  None disables the gate.
MAG_GATE_CHI2   = 16.27

# ── quaternion math ────────────────────────────────────────────────────────────
def _quat_normalize(q: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(q)
    return q / n if n > 1e-10 else np.array([1., 0., 0., 0.])

def _quat_mult(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array([
        aw*bw - ax*bx - ay*by - az*bz,
        aw*bx + ax*bw + ay*bz - az*by,
        aw*by - ax*bz + ay*bw + az*bx,
        aw*bz + ax*by - ay*bx + az*bw,
    ])

def _omega_matrix(omega: np.ndarray) -> np.ndarray:
    """4×4 skew-symmetric Omega matrix for quaternion propagation."""
    wx, wy, wz = omega
    return np.array([
        [ 0,  -wx, -wy, -wz],
        [wx,    0,  wz, -wy],
        [wy,  -wz,   0,  wx],
        [wz,   wy, -wx,   0],
    ]) * 0.5

def _quat_to_rot(q: np.ndarray) -> np.ndarray:
    """3×3 rotation matrix from unit quaternion."""
    w, x, y, z = q
    return np.array([
        [1-2*(y*y+z*z),   2*(x*y-w*z),   2*(x*z+w*y)],
        [  2*(x*y+w*z), 1-2*(x*x+z*z),   2*(y*z-w*x)],
        [  2*(x*z-w*y),   2*(y*z+w*x), 1-2*(x*x+y*y)],
    ])


# ── EKF ───────────────────────────────────────────────────────────────────────
class EKF:
    """
    Extended Kalman Filter for attitude estimation.

    State:       q  ∈ ℝ⁴  (unit quaternion)
    Process:     gyroscope integration (predict step)
    Measurement: magnetometer heading  (update step)

    Parameters
    ----------
    q_var : float
        Gyroscope process noise variance (rad/s)².
    r_var : float
        Magnetometer measurement noise variance.
    mag_ref : np.ndarray | None
        Reference Earth magnetic field vector in body frame at initialization.
        If None, estimated from first magnetometer reading.
    """

    def __init__(
        self,
        q_var   : float              = Q_GYRO_VAR,
        r_var   : float              = R_MAG_VAR,
        mag_ref : Optional[np.ndarray] = None,
        use_mag : bool               = True,
        mag_gate_chi2 : Optional[float] = MAG_GATE_CHI2,
        mag_max_corr_deg : Optional[float] = None,
    ):
        self._q       = np.array([1., 0., 0., 0.])
        self._P       = np.eye(4) * 0.01      # state covariance
        self._Q       = np.eye(4) * q_var     # process noise
        self._R       = np.eye(3) * r_var     # measurement noise
        self._mag_ref : Optional[np.ndarray] = mag_ref
        self._initialized = False
        self._last_ts : Optional[int] = None
        self.use_mag       = use_mag
        self._gate         = mag_gate_chi2
        self._max_corr     = mag_max_corr_deg   # None = no limit
        self.mag_updates   = 0      # magnetometer updates applied
        self.mag_rejected  = 0      # updates skipped by the health gate

    def initialize(self, pkt: TelemetryPacket):
        """Seed EKF from first packet."""
        self._q       = _quat_normalize(
            np.array([pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z])
        )
        self._last_ts = pkt.timestamp_ms

        # Estimate reference mag field from first reading
        if self._mag_ref is None:
            mag_raw = np.array([pkt.mag_x, pkt.mag_y, pkt.mag_z], dtype=float)
            n = np.linalg.norm(mag_raw)
            self._mag_ref = mag_raw / n if n > 1 else np.array([1., 0., 0.])

        self._initialized = True

    def update(self, pkt: TelemetryPacket) -> np.ndarray:
        """
        Run one predict + update cycle.
        Returns the estimated quaternion [w, x, y, z].
        """
        if not self._initialized:
            self.initialize(pkt)
            return self._q.copy()

        dt = (pkt.timestamp_ms - self._last_ts) / 1000.0
        self._last_ts = pkt.timestamp_ms
        if dt <= 0:
            return self._q.copy()

        omega = np.array([pkt.gyro_x, pkt.gyro_y, pkt.gyro_z])

        # ── predict step ──────────────────────────────────────────────────────
        # State transition: q_k|k-1 = (I + Ω·dt)·q_k-1
        F   = np.eye(4) + _omega_matrix(omega) * dt
        q_p = _quat_normalize(F @ self._q)

        # Propagate covariance: P = F·P·Fᵀ + Q
        P_p = F @ self._P @ F.T + self._Q * dt

        # ── update step (magnetometer) ────────────────────────────────────────
        if not self.use_mag:
            self._q = q_p
            self._P = P_p
            return self._q.copy()
        mag_raw = np.array([pkt.mag_x, pkt.mag_y, pkt.mag_z], dtype=float)
        mag_n   = np.linalg.norm(mag_raw)
        if mag_n < 1.0:
            # Degenerate magnetometer reading — skip update
            self._q = q_p
            self._P = P_p
            return self._q.copy()

        mag_meas = mag_raw / mag_n

        # Predicted measurement: rotate reference field by predicted attitude
        R_mat     = _quat_to_rot(q_p)
        mag_pred  = R_mat @ self._mag_ref
        mag_pred /= max(np.linalg.norm(mag_pred), 1e-10)

        # Innovation
        y = mag_meas - mag_pred

        # Measurement Jacobian H (3×4) — numerical approximation
        eps  = 1e-5
        H    = np.zeros((3, 4))
        for i in range(4):
            q_plus  = q_p.copy(); q_plus[i]  += eps
            q_minus = q_p.copy(); q_minus[i] -= eps
            mp  = _quat_to_rot(_quat_normalize(q_plus))  @ self._mag_ref
            mm  = _quat_to_rot(_quat_normalize(q_minus)) @ self._mag_ref
            H[:, i] = (mp - mm) / (2 * eps)

        # Kalman gain: K = P·Hᵀ·(H·P·Hᵀ + R)⁻¹
        S = H @ P_p @ H.T + self._R
        S_inv = np.linalg.inv(S)

        # Health gate: skip a magnetometer update whose innovation is implausibly large
        if self._gate is not None and float(y @ S_inv @ y) > self._gate:
            self.mag_rejected += 1
            self._q = q_p
            self._P = P_p
            return self._q.copy()
        K = P_p @ H.T @ S_inv

        # State update
        q_new = _quat_normalize(q_p + K @ y)

        # Correction-size limit.  The gyro prediction is accurate over a single step (its
        # error is a few thousandths of a degree), so a legitimate magnetometer correction is
        # tiny.  A large implied correction means the magnetometer is wrong, and accepting it
        # (or clipping it and accepting it every step) walks the estimate away from the truth.
        if self._max_corr is not None:
            dot = float(np.clip(abs(np.dot(q_p, q_new)), 0.0, 1.0))
            if math.degrees(2.0 * math.acos(dot)) > self._max_corr:
                self.mag_rejected += 1
                self._q = q_p
                self._P = P_p
                return self._q.copy()

        self.mag_updates += 1
        self._q = q_new
        self._P = (np.eye(4) - K @ H) @ P_p

        return self._q.copy()

    def reset(self):
        self._q           = np.array([1., 0., 0., 0.])
        self._P           = np.eye(4) * 0.01
        self._initialized = False
        self._last_ts     = None
        self._mag_ref     = None   # force re-estimation from first packet on next run
        self.mag_updates  = 0
        self.mag_rejected = 0

    @property
    def quaternion(self) -> np.ndarray:
        return self._q.copy()
