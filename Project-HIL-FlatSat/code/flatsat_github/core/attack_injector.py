"""
attack_injector.py — FlatSat attack injection pipeline
=======================================================
Sits between the serial bridge and the physics engine.
Intercepts TelemetryPackets and optionally replaces them with
spoofed data according to one of three attack modes.

Attack modes:
    "none"   — pass through unchanged (clean baseline)
    "freeze" — static freeze: repeat the last good packet indefinitely
    "drift"  — smooth drift: slowly rotate the reported attitude away from truth (the gyro is zeroed)
    "drift_consistent" — the same drift, but the reported gyro is adjusted so that gyro and attitude stay
               consistent with each other (a smart attacker: the physics residual stays ~0; only a cross-check
               with an independent sensor, such as the mag-vs-gyro check, can see it)
    "replay" — replay: record a window of packets then loop them

Usage:
    injector = AttackInjector()
    injector.set_mode("drift")

    for raw_pkt in bridge.stream():
        spoofed = injector.process(raw_pkt)
        physics_engine.update(spoofed)
"""

import copy
import math
import time
import numpy as np
from collections import deque
from dataclasses import dataclass, field
from typing import Optional, Literal

from core.packet import TelemetryPacket

AttackMode = Literal["none", "freeze", "drift", "drift_consistent", "replay"]


# ── quaternion helpers ─────────────────────────────────────────────────────────
def _quat_mult(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array([
        aw*bw - ax*bx - ay*by - az*bz,
        aw*bx + ax*bw + ay*bz - az*by,
        aw*by - ax*bz + ay*bw + az*bx,
        aw*bz + ax*by - ay*bx + az*bw,
    ])

def _quat_normalize(q: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(q)
    return q / n if n > 1e-10 else np.array([1., 0., 0., 0.])

def _quat_from_axis_angle(axis: np.ndarray, angle: float) -> np.ndarray:
    axis = axis / np.linalg.norm(axis)
    s = math.sin(angle / 2)
    return np.array([math.cos(angle / 2), axis[0]*s, axis[1]*s, axis[2]*s])

def _quat_conj(q: np.ndarray) -> np.ndarray:
    return np.array([q[0], -q[1], -q[2], -q[3]])

def _quat_from_rotvec(v: np.ndarray) -> np.ndarray:
    """Rotation vector (rad, axis * angle) -> unit quaternion."""
    ang = float(np.linalg.norm(v))
    if ang < 1e-12:
        return np.array([1., 0., 0., 0.])
    return _quat_from_axis_angle(v / ang, ang)

def _rotvec_from_quat(q: np.ndarray) -> np.ndarray:
    """Unit quaternion -> rotation vector (rad), shortest rotation."""
    q = _quat_normalize(q)
    if q[0] < 0:
        q = -q
    s = float(np.linalg.norm(q[1:]))
    if s < 1e-12:
        return np.zeros(3)
    return q[1:] / s * (2.0 * math.atan2(s, q[0]))

def _pkt_to_quat(pkt: TelemetryPacket) -> np.ndarray:
    return np.array([pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z])

def _apply_quat(pkt: TelemetryPacket, q: np.ndarray) -> TelemetryPacket:
    pkt = copy.copy(pkt)
    pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z = float(q[0]), float(q[1]), float(q[2]), float(q[3])
    return pkt


# ── attack state dataclass ─────────────────────────────────────────────────────
@dataclass
class AttackStats:
    mode            : str   = "none"
    packets_passed  : int   = 0
    packets_spoofed : int   = 0
    attack_start_ts : int   = 0     # timestamp_ms when attack began
    active          : bool  = False


# ── main injector ──────────────────────────────────────────────────────────────
class AttackInjector:
    """
    Pipeline stage that optionally spoofs telemetry packets.

    Parameters
    ----------
    replay_window : int
        Number of packets to record before looping in replay mode.
    drift_rate_deg_s : float
        Degrees per second to rotate the spoofed attitude in drift mode.
    drift_axis : tuple
        Unit vector axis to rotate around during drift attack.
    """

    def __init__(
        self,
        replay_window    : int   = 200,
        drift_rate_deg_s : float = 2.0,
        drift_axis       : tuple = (0.0, 0.0, 1.0),
    ):
        self._mode            : AttackMode = "none"
        self._replay_window   = replay_window
        self._drift_rate      = math.radians(drift_rate_deg_s)
        self._drift_axis      = np.array(drift_axis, dtype=float)
        self._drift_axis     /= np.linalg.norm(self._drift_axis)

        # freeze state
        self._frozen_pkt      : Optional[TelemetryPacket] = None

        # drift state
        self._drift_offset_q  = np.array([1., 0., 0., 0.])
        self._last_drift_ts   : Optional[int] = None
        self._prev_true_q     : Optional[np.ndarray] = None   # drift_consistent: previous TRUE quaternion

        # replay state
        self._replay_buf      : deque[TelemetryPacket] = deque(maxlen=replay_window)
        self._replay_recording : bool = True
        self._replay_idx      : int  = 0
        self._replay_list     : list[TelemetryPacket] = []

        self._attack_start_recorded : bool = False   # sentinel — avoids falsy t=0 bug
        self.stats = AttackStats()

    # ── mode control ──────────────────────────────────────────────────────────
    def set_mode(self, mode: AttackMode):
        """Switch attack mode. Resets mode-specific state and clears cumulative stats."""
        self._mode = mode
        self.stats.mode            = mode
        self.stats.active          = (mode != "none")
        self.stats.attack_start_ts = 0
        self.stats.packets_passed  = 0
        self.stats.packets_spoofed = 0
        self._attack_start_recorded = False

        # reset mode state
        self._frozen_pkt       = None
        self._drift_offset_q   = np.array([1., 0., 0., 0.])
        self._last_drift_ts    = None
        self._prev_true_q      = None
        self._replay_recording = True
        self._replay_idx       = 0
        self._replay_list      = []

    def set_drift_axis(self, axis: tuple):
        self._drift_axis = np.array(axis, dtype=float)
        self._drift_axis /= np.linalg.norm(self._drift_axis)

    def set_drift_rate(self, deg_per_s: float):
        self._drift_rate = math.radians(deg_per_s)

    @property
    def mode(self) -> AttackMode:
        return self._mode

    # ── main process method ────────────────────────────────────────────────────
    def process(self, pkt: TelemetryPacket) -> TelemetryPacket:
        """
        Process one packet through the injector.
        Returns the original packet (none mode) or a spoofed copy.
        """
        if self._mode == "none":
            self.stats.packets_passed += 1
            return pkt

        if not self._attack_start_recorded:
            self.stats.attack_start_ts      = pkt.timestamp_ms
            self._attack_start_recorded     = True

        # Snapshot whether this packet will be passed through unchanged BEFORE
        # dispatch mutates internal state. Two cases where dispatch returns the
        # original packet untampered:
        #   · replay recording window (_attack_replay returns pkt during fill)
        #   · drift initialization (first packet, _last_drift_ts is None)
        # Both should increment packets_passed, not packets_spoofed.
        is_passthrough = (
            (self._mode == "replay" and self._replay_recording) or
            (self._mode in ("drift", "drift_consistent") and self._last_drift_ts is None)
        )

        result = self._dispatch(pkt)

        if is_passthrough:
            self.stats.packets_passed += 1
        else:
            self.stats.packets_spoofed += 1

        return result

    def _dispatch(self, pkt: TelemetryPacket) -> TelemetryPacket:
        if self._mode == "freeze":
            return self._attack_freeze(pkt)
        elif self._mode == "drift":
            return self._attack_drift(pkt)
        elif self._mode == "drift_consistent":
            return self._attack_drift_consistent(pkt)
        elif self._mode == "replay":
            return self._attack_replay(pkt)
        return pkt

    # ── freeze attack ──────────────────────────────────────────────────────────
    def _attack_freeze(self, pkt: TelemetryPacket) -> TelemetryPacket:
        """
        Latch onto the first packet seen and repeat it forever.
        Timestamp still advances (attacker doesn't freeze the clock)
        so a pure timestamp check won't catch this.
        """
        if self._frozen_pkt is None:
            self._frozen_pkt = copy.copy(pkt)

        spoofed = copy.copy(self._frozen_pkt)
        spoofed.timestamp_ms = pkt.timestamp_ms   # advance timestamp
        return spoofed

    # ── drift attack ───────────────────────────────────────────────────────────
    def _attack_drift(self, pkt: TelemetryPacket) -> TelemetryPacket:
        """
        Smoothly rotate the reported quaternion away from truth at drift_rate deg/s.
        The gyro is zeroed to be inconsistent with the attitude change — this is
        the signature CUSUM detects: residual grows monotonically.
        """
        ts = pkt.timestamp_ms
        if self._last_drift_ts is None:
            self._last_drift_ts = ts
            return pkt  # first packet — no drift yet

        dt = (ts - self._last_drift_ts) / 1000.0
        self._last_drift_ts = ts

        # accumulate drift rotation
        delta_q = _quat_from_axis_angle(self._drift_axis, self._drift_rate * dt)
        self._drift_offset_q = _quat_normalize(
            _quat_mult(self._drift_offset_q, delta_q)
        )

        # apply accumulated offset to true quaternion
        true_q   = _pkt_to_quat(pkt)
        spoofed_q = _quat_normalize(_quat_mult(self._drift_offset_q, true_q))

        spoofed = _apply_quat(pkt, spoofed_q)
        # zero out gyro — attacker hides the rotation rate
        spoofed.gyro_x = 0.0
        spoofed.gyro_y = 0.0
        spoofed.gyro_z = 0.0
        return spoofed

    # ── drift attack with a consistent gyro ────────────────────────────────────
    def _attack_drift_consistent(self, pkt: TelemetryPacket) -> TelemetryPacket:
        """
        The same attitude drift as _attack_drift, but a smart attacker also corrects the reported gyro, so the
        reported quaternion and the reported gyro agree with each other and the physics residual stays ~0.

        Derivation (q_new = q_old (x) dq(omega, dt), body-frame omega, as in core/physics.exact_step; the drift
        offset is right-multiplied by delta each packet, as in _attack_drift):
            reported:  q_s(t+dt) = off(t) delta q_true(t) dq(omega dt)
            predicted: q_s(t) dq(omega_s dt) = off(t) q_true(t) dq(omega_s dt)
        These are equal when   dq(omega_s dt) = q_true(t)^-1 delta q_true(t) dq(omega dt),
        so the reported gyro is the rotation vector of that product divided by dt.  For a spin about the drift
        axis it reduces to omega + drift_rate along that axis.

        A gap (dt <= 0 or > 0.5 s, which the physics model also ignores) adds no drift for that packet.
        The mag channel is not touched, so an independent mag-vs-gyro check sees the drift grow.
        """
        ts = pkt.timestamp_ms
        q_true = _quat_normalize(_pkt_to_quat(pkt))
        if self._last_drift_ts is None:
            self._last_drift_ts = ts
            self._prev_true_q = q_true
            return pkt  # first packet — no drift yet

        dt = (ts - self._last_drift_ts) / 1000.0
        self._last_drift_ts = ts
        q_prev, self._prev_true_q = self._prev_true_q, q_true
        if dt <= 0.0 or dt > 0.5:
            dt = 0.0

        delta_q = _quat_from_axis_angle(self._drift_axis, self._drift_rate * dt)
        self._drift_offset_q = _quat_normalize(_quat_mult(self._drift_offset_q, delta_q))
        spoofed = _apply_quat(pkt, _quat_normalize(_quat_mult(self._drift_offset_q, q_true)))

        if dt > 0.0:
            omega = np.array([pkt.gyro_x, pkt.gyro_y, pkt.gyro_z], dtype=float)
            delta_body = _quat_mult(_quat_mult(_quat_conj(q_prev), delta_q), q_prev)
            step = _quat_mult(delta_body, _quat_from_rotvec(omega * dt))
            omega_s = _rotvec_from_quat(step) / dt
            spoofed.gyro_x, spoofed.gyro_y, spoofed.gyro_z = (float(omega_s[0]), float(omega_s[1]), float(omega_s[2]))
        return spoofed

    # ── replay attack ──────────────────────────────────────────────────────────
    def _attack_replay(self, pkt: TelemetryPacket) -> TelemetryPacket:
        """
        Record replay_window packets, then loop them.
        Timestamps advance normally; attitude is stale loop data.
        """
        if self._replay_recording:
            self._replay_buf.append(copy.copy(pkt))
            if len(self._replay_buf) >= self._replay_window:
                self._replay_recording = False
                self._replay_list = list(self._replay_buf)
                self._replay_idx  = 0
            return pkt  # still passing through during recording

        # Replay
        replayed = copy.copy(self._replay_list[self._replay_idx % len(self._replay_list)])
        replayed.timestamp_ms = pkt.timestamp_ms
        self._replay_idx += 1
        return replayed

    def __repr__(self) -> str:
        return (
            f"AttackInjector(mode={self._mode}, "
            f"passed={self.stats.packets_passed}, "
            f"spoofed={self.stats.packets_spoofed})"
        )
