"""
physics.py — FlatSat physics verification engine
=================================================
Propagates satellite attitude using:

  1. Euler's rotational equations of motion
     ─────────────────────────────────────
     I · ω̇ = −ω × (I · ω) + τ

     where:
       I   = 3×3 inertia tensor  (kg·m²)
       ω   = angular velocity    (rad/s)  [body frame]
       τ   = external torque     (N·m)    [zero for FlatSat]

  2. Quaternion kinematics via the Jacobian
     ───────────────────────────────────────
     q̇ = J(q) · ω      (½ absorbed into J)

     where J(q) = ½·Ξ(q) is the 4×3 kinematic Jacobian:

              ⎡ −qx  −qy  −qz ⎤
     J(q) = ½⎢  qw  −qz   qy ⎥
              ⎢  qz   qw  −qx ⎥
              ⎣ −qy   qx   qw ⎦

     Derivation:
       A unit quaternion q = [qw, qx, qy, qz] represents attitude.
       Its time derivative satisfies:
           q̇ = ½ · q ⊗ [0, ω]     (body-frame, right-multiplication)

       Expanding the Hamilton product and collecting ω terms
       into a matrix gives J(q) = ½·Ξ(q) above.

     Origin of the ½ factor:
       The ½ is kinematic — it comes from differentiating cos(θ/2)
       in the parametrization q = [cos(θ/2), sin(θ/2)·n̂].
       It is NOT caused by the double-cover topology of S³→SO(3).

     Properties (J = ½·Ξ, |q|=1):
       · JᵀJ = ¼·I₃            (½ appears twice: once per transpose)
       · JJᵀ = ¼·(I₄ − qqᵀ)   (tangent-space projector, scaled by ¼)
       · rank = 3

  3. Fourth-order Runge-Kutta integration
     ──────────────────────────────────────
     State vector: x = [q, ω]  (7-dimensional)
     Integrated at each packet timestep (nominally 10 ms).

     k1 = f(x)
     k2 = f(x + dt/2 · k1)
     k3 = f(x + dt/2 · k2)
     k4 = f(x + dt   · k3)
     x_next = x + dt/6 · (k1 + 2k2 + 2k3 + k4)

     After each step the quaternion is re-normalized to prevent
     drift from the unit sphere caused by floating-point error.

Residual computation:
     q_residual = q_predicted ⊗ q_reported*
     residual_deg = 2 · arccos(|q_predicted · q_reported|)

     A clean stream produces residual ≈ 0°.
     An attack causes residual to grow — this is the detection signal.
"""

import math
import numpy as np
from dataclasses import dataclass
from typing import Optional

from core.packet import TelemetryPacket


# ── inertia tensor ─────────────────────────────────────────────────────────────
# FlatSat: uniform-rectangle approximation of the whole loaded plate
# I = m/12 · diag(b²+t², a²+t², a²+b²)
# Plate: 10" x 8" x 0.22" cast acrylic (~0.34 kg bare).  a along X (long), b along Y (short).
# Total spinning mass ~0.75 kg = plate 0.34 + 15000 mAh power bank ~0.30 + Mega ~0.04
#   + HC-05, GY-87, bracket, wiring, hardware ~0.07.  ESTIMATE: weigh the assembled
#   plate on a kitchen scale and update _MASS.  Real mass is non-uniform (power bank
#   dominates), so this is approximate; it only affects integrator="rk4" (the default
#   exact integrator takes omega from the gyro and ignores inertia).
_MASS = 0.75          # kg  total spinning mass (estimate, see above)
_A    = 0.254         # m   long side  (10")
_B    = 0.2032        # m   short side (8")
_T    = 0.00559       # m   0.22" acrylic (nominal 1/4" stock)

INERTIA_TENSOR = np.diag([
    _MASS / 12.0 * (_B**2 + _T**2),   # Ixx — rotation about X (long axis, A)
    _MASS / 12.0 * (_A**2 + _T**2),   # Iyy — rotation about Y (short axis, B)
    _MASS / 12.0 * (_A**2 + _B**2),   # Izz — rotation about Z (normal to plate, motor axis)
    # Axis labels depend on chip orientation: verify the MPU-6050 X axis lies along
    # the 10" edge.  Ixx < Iyy < Izz holds for a flat plate (Z-spin is the major axis).
])
INERTIA_INV = np.linalg.inv(INERTIA_TENSOR)


# ── result dataclass ───────────────────────────────────────────────────────────
@dataclass
class PhysicsResult:
    timestamp_ms  : int
    predicted_q   : np.ndarray   # [w,x,y,z] from RK4
    reported_q    : np.ndarray   # [w,x,y,z] from sensor
    residual_q    : np.ndarray   # q_pred ⊗ q_reported*
    residual_deg  : float        # scalar angle between predicted and reported
    omega         : np.ndarray   # [wx,wy,wz] rad/s at this step
    jacobian      : np.ndarray   # 4×3 J(q) at this step — exposed for analysis
    initialized   : bool = True


# ══════════════════════════════════════════════════════════════════════════════
# QUATERNION MATH
# ══════════════════════════════════════════════════════════════════════════════

def quat_normalize(q: np.ndarray) -> np.ndarray:
    """Normalize quaternion to unit length. Returns identity if degenerate."""
    n = np.linalg.norm(q)
    return q / n if n > 1e-10 else np.array([1., 0., 0., 0.])


def quat_mult(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """
    Hamilton product a ⊗ b for quaternions [w,x,y,z].

    Not commutative: a ⊗ b ≠ b ⊗ a in general.
    Represents composition of rotations: first b, then a.
    """
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array([
        aw*bw - ax*bx - ay*by - az*bz,   # w
        aw*bx + ax*bw + ay*bz - az*by,   # x
        aw*by - ax*bz + ay*bw + az*bx,   # y
        aw*bz + ax*by - ay*bx + az*bw,   # z
    ])


def quat_conjugate(q: np.ndarray) -> np.ndarray:
    """q* = [qw, -qx, -qy, -qz].  For unit q, conjugate = inverse."""
    return np.array([q[0], -q[1], -q[2], -q[3]])


def quat_angular_distance_deg(q1: np.ndarray, q2: np.ndarray) -> float:
    """
    Geodesic angle between two unit quaternions on S³, in degrees.

    Uses |q1 · q2| to handle the double-cover (q and -q same rotation).
    Result is in [0°, 180°].
    """
    dot = float(np.clip(abs(np.dot(q1, q2)), 0.0, 1.0))
    return math.degrees(2.0 * math.acos(dot))


def quat_to_euler_deg(q: np.ndarray) -> tuple[float, float, float]:
    """
    Convert unit quaternion to Euler angles (roll, pitch, yaw) in degrees.
    Uses ZYX / aerospace convention.
    Exposed for dashboard display — not used in integration.
    """
    w, x, y, z = q
    roll  = math.degrees(math.atan2(2*(w*x + y*z), 1 - 2*(x*x + y*y)))
    sinp  = 2*(w*y - z*x)
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, sinp))))
    yaw   = math.degrees(math.atan2(2*(w*z + x*y), 1 - 2*(y*y + z*z)))
    return roll, pitch, yaw


# ══════════════════════════════════════════════════════════════════════════════
# JACOBIAN  J(q)
# ══════════════════════════════════════════════════════════════════════════════

def jacobian(q: np.ndarray) -> np.ndarray:
    """
    Kinematic Jacobian J(q) — maps angular velocity ω to quaternion rate q̇.

        q̇ = J(q) · ω       (½ is absorbed into J)

    Shape: (4, 3)

    Derivation from q̇ = ½ · q ⊗ [0, ω]:
    ─────────────────────────────────────
    Let q = [qw, qx, qy, qz] and ω_pure = [0, wx, wy, wz].

    Hamilton product q ⊗ ω_pure expands to:

      q̇_w = ½(−qx·wx − qy·wy − qz·wz)
      q̇_x = ½( qw·wx − qz·wy + qy·wz)
      q̇_y = ½( qz·wx + qw·wy − qx·wz)
      q̇_z = ½(−qy·wx + qx·wy + qw·wz)

    Collecting ω = [wx, wy, wz]ᵀ into matrix form gives J = ½·Ξ:

              ⎡ −qx  −qy  −qz ⎤
    J(q) = ½ ⎢  qw  −qz   qy ⎥
              ⎢  qz   qw  −qx ⎥
              ⎣ −qy   qx   qw ⎦

    Origin of the ½ factor:
    ───────────────────────
    The ½ is a kinematic consequence of the quaternion parametrization.
    For rotation by angle θ about fixed axis n̂:
        q = [cos(θ/2),  sin(θ/2)·n̂]
    Differentiating: dqw/dt = −½·θ̇·sin(θ/2), which produces the ½.
    It does NOT come from the double-cover topology of S³→SO(3) —
    that is a separate (topological) fact and generates no factor in
    any differential equation.

    Convention:
    ───────────
    ω is body-frame angular velocity (as output by the MPU-6050 DMP).
    The equation q̇ = ½·q⊗ω_body uses right-multiplication by ω.
    The world-frame convention q̇ = ½·ω_world⊗q is DIFFERENT and
    would produce a different Jacobian matrix.

    Properties (for J = ½·Ξ, |q|=1):
    ──────────────────────────────────
      · JᵀJ  = ¼·I₃            (NOT I₃ — ½ factor applies twice)
      · JJᵀ  = ¼·(I₄ − q·qᵀ)  (projection onto tangent space of S³, scaled)
      · rank  = 3               (unit constraint removes one DOF)
      · shape = (4, 3)          (4 quaternion components, 3 angular velocity DOF)

    To recover the pure Ξ identities (ΞᵀΞ=I₃, ΞΞᵀ=I₄−qqᵀ), divide
    J by ½ before computing: Ξ = 2·J(q).
    """
    qw, qx, qy, qz = q
    return 0.5 * np.array([
        [-qx, -qy, -qz],
        [ qw, -qz,  qy],
        [ qz,  qw, -qx],
        [-qy,  qx,  qw],
    ])


def jacobian_check(q: np.ndarray, tol: float = 1e-10) -> dict:
    """
    Verify key mathematical properties of J(q).
    Returns a dict of {property: (expected, actual, passed)}.
    Useful for debugging and unit tests.

    IMPORTANT — factor-of-½ accounting:
    ─────────────────────────────────────
    This implementation absorbs the ½ into J so that q̇ = J(q)·ω
    (no explicit ½ at the call site).  J = ½·Ξ where Ξ is the
    pure kinematic matrix with unit-quaternion columns.

    The correct identities for J = ½·Ξ are therefore:

        JᵀJ = (½Ξ)ᵀ(½Ξ) = ¼·ΞᵀΞ = ¼·I₃
        JJᵀ = (½Ξ)(½Ξ)ᵀ = ¼·ΞΞᵀ = ¼·(I₄ − qqᵀ)

    NOT I₃ and (I₄ − qqᵀ) — those identities hold for the pure
    Ξ matrix only.  The ½ factor originates from differentiating
    cos(θ/2) in the quaternion parametrization q=[cos(θ/2), sin(θ/2)·n̂],
    NOT from the double-cover property of S³→SO(3).
    """
    J   = jacobian(q)
    JtJ = J.T @ J
    JJt = J @ J.T
    qqt = np.outer(q, q)
    I3  = np.eye(3)
    I4  = np.eye(4)

    return {
        "Jt_J_is_quarter_I3"          : (0.25*I3,        JtJ, np.allclose(JtJ, 0.25*I3,        atol=tol)),
        "J_Jt_is_quarter_I4_minus_qqt": (0.25*(I4-qqt),  JJt, np.allclose(JJt, 0.25*(I4-qqt),  atol=tol)),
        "rank_is_3"                   : (3,  np.linalg.matrix_rank(J), np.linalg.matrix_rank(J) == 3),
        "shape_is_4x3"                : ((4,3), J.shape, J.shape == (4,3)),
    }


# ══════════════════════════════════════════════════════════════════════════════
# EULER EQUATIONS  +  RK4 STATE DERIVATIVE
# ══════════════════════════════════════════════════════════════════════════════

def euler_domega(omega: np.ndarray, torque: np.ndarray) -> np.ndarray:
    """
    Euler's rotational equation of motion:
        ω̇ = I⁻¹ · (−ω × (I·ω) + τ)

    For FlatSat τ = 0 (no actuators), so:
        ω̇ = −I⁻¹ · (ω × (I·ω))

    The term ω × (I·ω) is the gyroscopic (Euler) term — it captures
    how angular momentum couples across axes for a non-spherical body.
    For a symmetric body (Ixx=Iyy=Izz) this term vanishes.
    For the rectangular FlatSat plate, Izz > Ixx ≈ Iyy so spin about
    Z (yaw, motor axis) is stable; spin about X or Y causes precession.
    """
    Iw = INERTIA_TENSOR @ omega
    return INERTIA_INV @ (-np.cross(omega, Iw) + torque)


def state_derivative(
    q     : np.ndarray,
    omega : np.ndarray,
    torque: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Full state derivative f(q, ω):
        dq/dt = J(q) · ω          (quaternion kinematics)
        dω/dt = I⁻¹(−ω×(Iω) + τ) (Euler's equation)

    Returns (dq, dω).
    """
    dq     = jacobian(q) @ omega
    domega = euler_domega(omega, torque)
    return dq, domega


def rk4_step(
    q     : np.ndarray,
    omega : np.ndarray,
    dt    : float,
    torque: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """
    One RK4 step integrating the coupled (q, ω) state.

    Sub-step intermediates (q2, q3, q4) are kept as raw linear combinations
    in ℝ⁴ — no quat_normalize() is applied mid-step.  This preserves the
    formal 4th-order accuracy of the method: projecting onto S³ between
    evaluations changes the ODE being solved and degrades the order.
    quat_normalize() is applied only once to the final aggregated q_next,
    which corrects floating-point drift off the unit sphere without
    corrupting the slope estimates.

    Returns (q_next, omega_next).
    """
    # k1
    dq1, dw1 = state_derivative(q, omega, torque)

    # k2 — midpoint using k1 slope (raw, no projection)
    q2 = q + 0.5 * dt * dq1
    w2 = omega + 0.5 * dt * dw1
    dq2, dw2 = state_derivative(q2, w2, torque)

    # k3 — midpoint using k2 slope (raw, no projection)
    q3 = q + 0.5 * dt * dq2
    w3 = omega + 0.5 * dt * dw2
    dq3, dw3 = state_derivative(q3, w3, torque)

    # k4 — endpoint using k3 slope (raw, no projection)
    q4 = q + dt * dq3
    w4 = omega + dt * dw3
    dq4, dw4 = state_derivative(q4, w4, torque)

    # Weighted average — normalize only here to correct floating-point drift
    q_next = quat_normalize(q + (dt / 6.0) * (dq1 + 2*dq2 + 2*dq3 + dq4))
    w_next = omega          + (dt / 6.0) * (dw1 + 2*dw2 + 2*dw3 + dw4)

    return q_next, w_next


def exact_step(
    q     : np.ndarray,
    omega : np.ndarray,
    dt    : float,
    torque: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Exact closed-form quaternion integration for constant angular velocity.

    For constant ω over interval dt, the exact solution to q̇ = J(q)·ω is:

        q(t+dt) = q(t) ⊗ Δq(dt)

    where the rotation increment is:

        Δq = [cos(|ω|·dt/2),  sin(|ω|·dt/2) · ω̂]

    This is norm-preserving by construction (no renormalization needed),
    O(1) cost, and exact for constant ω — unlike RK4 which is only 4th-order.

    For the FlatSat at 100 Hz with slow motor rotation (~0.5 rad/s),
    ω changes negligibly over 10 ms, making this essentially exact.

    ω passthrough:
    ──────────────
    PhysicsEngine.update() unconditionally overwrites self._omega with the
    latest gyro telemetry at the end of every step, so any ω propagation
    here is immediately discarded.  The pipeline is a gyro-driven kinematic
    filter — the inertia tensor and Euler dynamics (ω̇ = I⁻¹(…)) are
    redundant in this data path.  omega is therefore returned unchanged;
    euler_domega() and rk4_step() are not called.  If you later decouple
    q-propagation from gyro updates (e.g. for prediction-only intervals),
    re-enable the RK4 ω update from the commented line below.

    Returns (q_next, omega_next).
    """
    wmag = float(np.linalg.norm(omega))

    if wmag < 1e-10:
        # No rotation — identity increment
        q_next = q.copy()
    else:
        what       = omega / wmag
        half_angle = wmag * dt / 2.0
        dq = np.array([
            math.cos(half_angle),
            math.sin(half_angle) * what[0],
            math.sin(half_angle) * what[1],
            math.sin(half_angle) * what[2],
        ])
        q_next = quat_normalize(quat_mult(q, dq))

    # ω is passed through unchanged — gyro telemetry overwrites it every step.
    # To re-enable Euler dynamics: _, w_next = rk4_step(q, omega, dt, torque)
    return q_next, omega.copy()


# ══════════════════════════════════════════════════════════════════════════════
# PHYSICS ENGINE
# ══════════════════════════════════════════════════════════════════════════════

class PhysicsEngine:
    """
    Maintains a physics-based attitude state and computes residuals
    against incoming sensor packets.

    Internal state: (q, ω) — unit quaternion + angular velocity
    Updated every packet via the selected integrator.

    Parameters
    ----------
    dt : float
        Nominal integration timestep in seconds. Overridden by actual
        packet timestamp difference when available.
    torque : np.ndarray
        External torque vector in body frame (N·m).
        Zero for FlatSat — no actuators.
    history_len : int
        Max number of PhysicsResults to keep in memory (0 = unlimited).
    integrator : str
        "exact"  — closed-form matrix exponential (default, recommended).
                   Exact for constant ω over dt; best for FlatSat.
        "rk4"    — 4th-order Runge-Kutta. Use if ω changes rapidly.
    """

    def __init__(
        self,
        dt          : float      = 0.01,
        torque      : np.ndarray = None,
        history_len : int        = 1000,
        integrator  : str        = "exact",
        omega_rule  : str        = "current",
    ):
        if omega_rule not in ("current", "previous", "trapezoid"):
            raise ValueError(f"omega_rule must be 'current', 'previous' or 'trapezoid', got {omega_rule!r}")
        self.omega_rule  = omega_rule
        self.dt          = dt
        self.torque      = torque if torque is not None else np.zeros(3)
        self.history_len = history_len

        if integrator not in ("exact", "rk4"):
            raise ValueError(f"integrator must be 'exact' or 'rk4', got {integrator!r}")
        self._integrator = exact_step if integrator == "exact" else rk4_step

        self._q           = np.array([1., 0., 0., 0.])
        self._omega       = np.zeros(3)
        self._last_ts     : Optional[int] = None
        self._initialized = False
        self.history      : list[PhysicsResult] = []

    # ── initialization ─────────────────────────────────────────────────────────
    def initialize(self, pkt: TelemetryPacket):
        """Seed engine state from the first packet."""
        self._q           = quat_normalize(np.array([pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z]))
        self._omega       = np.array([pkt.gyro_x, pkt.gyro_y, pkt.gyro_z])
        self._last_ts     = pkt.timestamp_ms
        self._initialized = True

    # ── main update ────────────────────────────────────────────────────────────
    def update(self, pkt: TelemetryPacket) -> PhysicsResult:
        """
        Process one telemetry packet:
          1. RK4-propagate (q, ω) forward by dt
          2. Compute residual vs reported attitude
          3. Update ω from gyro (trust sensor for angular rate)
          4. Return PhysicsResult

        The state update strategy is deliberate:
          - q  : keep the physics prediction (don't correct from sensor)
          - ω  : update from gyro each step (gyro is trustworthy short-term)
        This means attitude error accumulates if the sensor is spoofed —
        exactly the signal we want to detect.
        """
        if not self._initialized:
            self.initialize(pkt)
            result = PhysicsResult(
                timestamp_ms = pkt.timestamp_ms,
                predicted_q  = self._q.copy(),
                reported_q   = self._q.copy(),
                residual_q   = np.array([1., 0., 0., 0.]),
                residual_deg = 0.0,
                omega        = self._omega.copy(),
                jacobian     = jacobian(self._q),
                initialized  = False,
            )
            self._store(result)
            return result

        # ── timestep ──────────────────────────────────────────────────────────
        dt = (pkt.timestamp_ms - self._last_ts) / 1000.0
        if dt <= 0 or dt > 0.5:
            dt = self.dt          # clamp: ignore dropouts > 500 ms
        self._last_ts = pkt.timestamp_ms

        # ── RK4 / exact integration ───────────────────────────────────────────
        # Which gyro sample drives the step from the previous packet to this one.
        # The firmware builds every reported quaternion with that packet's OWN gyro
        # sample, so "current" reproduces it exactly.  "previous" (the original rule)
        # lags by one packet and leaves a permanent offset of  dw*dt  (2.0 deg for a
        # 30 deg/s speed change at 15 Hz) after every change of speed.
        omega_now = np.array([pkt.gyro_x, pkt.gyro_y, pkt.gyro_z])
        if self._integrator is exact_step:
            if   self.omega_rule == "current":   omega_step = omega_now
            elif self.omega_rule == "trapezoid": omega_step = 0.5 * (self._omega + omega_now)
            else:                                omega_step = self._omega
        else:
            omega_step = self._omega                    # RK4 propagates omega itself
        q_pred, omega_pred = self._integrator(self._q, omega_step, dt, self.torque)

        # ── Jacobian at predicted state ───────────────────────────────────────
        J = jacobian(q_pred)

        # ── residual ──────────────────────────────────────────────────────────
        q_reported   = quat_normalize(np.array([pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z]))
        q_residual   = quat_normalize(quat_mult(q_pred, quat_conjugate(q_reported)))
        residual_deg = quat_angular_distance_deg(q_pred, q_reported)

        # ── state update ──────────────────────────────────────────────────────
        self._q     = q_pred
        self._omega = np.array([pkt.gyro_x, pkt.gyro_y, pkt.gyro_z])

        result = PhysicsResult(
            timestamp_ms = pkt.timestamp_ms,
            predicted_q  = q_pred,
            reported_q   = q_reported,
            residual_q   = q_residual,
            residual_deg = residual_deg,
            omega        = self._omega.copy(),
            jacobian     = J,
        )
        self._store(result)
        return result

    # ── accessors ─────────────────────────────────────────────────────────────
    @property
    def state(self) -> tuple[np.ndarray, np.ndarray]:
        """Current (q, ω) state."""
        return self._q.copy(), self._omega.copy()

    @property
    def euler_deg(self) -> tuple[float, float, float]:
        """Current attitude as (roll, pitch, yaw) in degrees."""
        return quat_to_euler_deg(self._q)

    @property
    def residuals(self) -> list[float]:
        """Time series of residual_deg values from history."""
        return [r.residual_deg for r in self.history if r.initialized]

    def reset(self):
        """Reset state — call between experiments."""
        self._q           = np.array([1., 0., 0., 0.])
        self._omega       = np.zeros(3)
        self._last_ts     = None
        self._initialized = False
        self.history.clear()

    # ── internal ──────────────────────────────────────────────────────────────
    def _store(self, result: PhysicsResult):
        self.history.append(result)
        if self.history_len > 0 and len(self.history) > self.history_len:
            self.history.pop(0)

    def __repr__(self) -> str:
        r, p, y = self.euler_deg
        return (
            f"PhysicsEngine("
            f"roll={r:.1f}° pitch={p:.1f}° yaw={y:.1f}° "
            f"|ω|={np.linalg.norm(self._omega):.3f} rad/s)"
        )
