"""
commanded.py - attitude prediction from the MOTOR COMMAND
=========================================================
The default PhysicsEngine integrates the *reported* gyro.  The reported gyro and the
reported quaternion come from the same packet, so an attacker who falsifies both
consistently leaves no residual.

This predictor never looks at the reported gyro.  It uses only what the host itself
commanded to the motor (SPIN / STOP, logged with their times) and propagates the
plate with Euler's rigid-body equations:

        I w' = -w x (I w) + tau,        tau = [0, 0, I_zz * alpha * sign(target - w_z)]

The motor torque is the one needed to ramp at the controller's acceleration alpha, so I_zz
cancels: the prediction does not depend on the (estimated) plate mass.  Attitude follows
q' = J(q) w, integrated exactly over each sub-step.

Residual        r = 2 acos |q_pred . q_reported|
Rate residual   w_z,reported - w_z,model          (deg/s, diagnostic)

Procedure (one run):
    1. pred = CommandedMotionPredictor(rate_sign=-1)          # + SPIN => w_z < 0
    2. pred.command(t_ms, dps) every time a SPIN / STOP is sent (t_ms on the Mega clock)
    3. trust window (before any attack):  calibrate with fit_rate_calibration(...)
       and call anchor(pkt) once to remove the ramp-timing offset
    4. feed every packet to update(pkt) and give result.residual_deg to the detector

Known blind spot: a replay whose length is a whole number of turns reproduces a physically
consistent attitude; no attitude-only check can see it.
"""

import math
from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np

from core.packet import TelemetryPacket
from core import physics as ph

DEFAULT_ACCEL_DPS2 = 90.0      # = 800 steps/s^2 at 1/16 microstepping (Nano firmware)
_MAX_SUBSTEP_S     = 0.01


@dataclass
class CommandedResult:
    timestamp_ms      : int
    predicted_q       : np.ndarray
    reported_q        : np.ndarray
    residual_deg      : float
    rate_residual_dps : float
    omega_model_dps   : float       # modelled spin rate about body Z (calibrated), deg/s
    anchored          : bool


class CommandedMotionPredictor:
    def __init__(
        self,
        rate_sign  : float = -1.0,                 # + SPIN (clockwise) gives negative body w_z
        accel_dps2 : float = DEFAULT_ACCEL_DPS2,
        scale      : float = 1.0,                  # gyro scale error, from fit_rate_calibration
        bias_dps   : Optional[Sequence[float]] = None,   # gyro bias xyz, from fit_rate_calibration
    ):
        if accel_dps2 <= 0:
            raise ValueError("accel_dps2 must be positive")
        self.rate_sign = float(rate_sign)
        self.accel     = math.radians(accel_dps2)           # rad/s^2
        self.scale     = float(scale)
        self.bias      = np.radians(np.asarray(bias_dps if bias_dps is not None else [0, 0, 0], float))
        self._izz      = float(ph.INERTIA_TENSOR[2, 2])
        self._cmds     : list = []                          # (t_ms, target dps or None)
        self._q        = np.array([1., 0., 0., 0.])
        self._w        = np.zeros(3)                        # rad/s, body, uncalibrated model
        self._last_ts  : Optional[int] = None
        self._anchored = False
        self._initialized = False

    # -- commands --------------------------------------------------------------
    def command(self, t_ms: float, dps: Optional[float]):
        """Record a SPIN (dps, positive = clockwise) or a STOP (dps = None) sent at t_ms."""
        self._cmds.append((float(t_ms), None if dps is None else float(dps)))
        self._cmds.sort(key=lambda c: c[0])

    def _target_rad_s(self, t_ms: float) -> float:
        tgt = 0.0
        for tc, d in self._cmds:
            if tc <= t_ms:
                tgt = 0.0 if d is None else math.radians(self.rate_sign * d)
            else:
                break
        return tgt

    # -- state -----------------------------------------------------------------
    def initialize(self, pkt: TelemetryPacket):
        self._q = ph.quat_normalize(np.array([pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z]))
        self._w = np.zeros(3)
        self._last_ts = pkt.timestamp_ms
        self._initialized = True

    def anchor(self, pkt: TelemetryPacket):
        """Snap the predicted attitude to the reported one. Call once, inside the trust window."""
        self._q = ph.quat_normalize(np.array([pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z]))
        self._anchored = True

    def _calibrated_omega(self, w: np.ndarray) -> np.ndarray:
        return np.array([0.0, 0.0, self.scale * w[2]]) + self.bias

    def _advance(self, t0_ms: float, t1_ms: float):
        n = max(1, int(math.ceil((t1_ms - t0_ms) / 1000.0 / _MAX_SUBSTEP_S)))
        dt = (t1_ms - t0_ms) / 1000.0 / n
        for i in range(n):
            t_mid = t0_ms + (i + 0.5) * dt * 1000.0
            target = self._target_rad_s(t_mid)
            err = target - self._w[2]
            if abs(err) <= self.accel * dt:
                tau_z = 0.0
                w_next = self._w.copy(); w_next[2] = target       # reached the commanded rate
            else:
                tau_z = self._izz * self.accel * math.copysign(1.0, err)
                _, w_next = ph.rk4_step(self._q, self._w, dt, np.array([0.0, 0.0, tau_z]))   # Euler dynamics
            w_avg = 0.5 * (self._calibrated_omega(self._w) + self._calibrated_omega(w_next))
            self._q, _ = ph.exact_step(self._q, w_avg, dt, np.zeros(3))
            self._w = w_next

    # -- main update -----------------------------------------------------------
    def update(self, pkt: TelemetryPacket) -> CommandedResult:
        if not self._initialized:
            self.initialize(pkt)
        else:
            if pkt.timestamp_ms > self._last_ts:
                self._advance(self._last_ts, pkt.timestamp_ms)
                self._last_ts = pkt.timestamp_ms
        q_rep = ph.quat_normalize(np.array([pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z]))
        res = ph.quat_angular_distance_deg(self._q, q_rep)
        w_model = math.degrees(self._calibrated_omega(self._w)[2])
        return CommandedResult(pkt.timestamp_ms, self._q.copy(), q_rep, res,
                               math.degrees(pkt.gyro_z) - w_model, w_model, self._anchored)

    @property
    def quaternion(self) -> np.ndarray:
        return self._q.copy()


def fit_rate_calibration(rest_pkts, steady_pkts, commanded_dps: float, rate_sign: float = -1.0):
    """
    Calibrate the gyro against the command, using TRUSTED packets only.

    rest_pkts   : packets with the plate stationary          -> gyro bias (x, y, z), deg/s
    steady_pkts : packets at constant commanded speed         -> scale = (mean w_z - bias_z)/(rate_sign * cmd)

    Returns (scale, bias_dps_xyz).
    """
    if len(rest_pkts) < 5 or len(steady_pkts) < 5:
        raise ValueError("need at least 5 packets in each window")
    rest = np.degrees(np.array([[p.gyro_x, p.gyro_y, p.gyro_z] for p in rest_pkts]))
    bias = rest.mean(axis=0)
    gz = np.degrees(np.array([p.gyro_z for p in steady_pkts])).mean()
    target = rate_sign * commanded_dps
    if abs(target) < 1e-6:
        raise ValueError("commanded_dps must be non-zero")
    scale = (gz - bias[2]) / target
    return float(scale), bias
