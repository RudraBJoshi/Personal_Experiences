"""
simulator.py — FlatSat sensor data simulator
=============================================
Generates a realistic stream of TelemetryPackets as if the Arduino were
streaming over UART.  Drop-in replacement for the serial bridge during
development — when hardware arrives, swap this for serial_bridge.py and
the rest of the pipeline is unchanged.

Usage:
    from core.simulator import Simulator
    sim = Simulator(motion="spin_z", rate_hz=100)
    for packet in sim.stream():
        # packet is a TelemetryPacket
        process(packet)

Motion profiles:
    "idle"       — stationary, slight sensor noise
    "spin_z"     — constant rotation around Z axis (yaw)
    "tumble"     — slow tumble around all axes
    "step"       — discrete 90° steps with pauses
"""

import time
import math
import random
import numpy as np
from typing import Iterator, Literal

from core.packet import TelemetryPacket, pack, unpack, PACKET_SIZE  # noqa: E402

# ── type alias ─────────────────────────────────────────────────────────────────
MotionProfile = Literal["idle", "spin_z", "tumble", "step"]

# ── magnetometer calibration constants (typical MPU-6050 / HMC5883L) ──────────
MAG_EARTH_FIELD = np.array([200.0, 50.0, 400.0])   # rough Earth field in counts


# ── quaternion math ────────────────────────────────────────────────────────────
def _quat_normalize(q: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(q)
    return q / n if n > 1e-10 else np.array([1., 0., 0., 0.])


def _quat_mult(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Hamilton product of two quaternions [w, x, y, z]."""
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array([
        aw*bw - ax*bx - ay*by - az*bz,
        aw*bx + ax*bw + ay*bz - az*by,
        aw*by - ax*bz + ay*bw + az*bx,
        aw*bz + ax*by - ay*bx + az*bw,
    ])


def _quat_from_axis_angle(axis: np.ndarray, angle_rad: float) -> np.ndarray:
    axis = axis / np.linalg.norm(axis)
    s = math.sin(angle_rad / 2)
    return np.array([math.cos(angle_rad / 2), axis[0]*s, axis[1]*s, axis[2]*s])


def _quat_rotate_vector(q: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Rotate vector v by quaternion q."""
    qv = np.array([0.0, v[0], v[1], v[2]])
    q_conj = np.array([q[0], -q[1], -q[2], -q[3]])
    return _quat_mult(_quat_mult(q, qv), q_conj)[1:]


# ── noise helpers ──────────────────────────────────────────────────────────────
def _gyro_noise(scale: float = 0.003) -> np.ndarray:
    """White noise on gyro (rad/s)."""
    return np.random.normal(0, scale, 3)


def _mag_noise(scale: float = 5.0) -> np.ndarray:
    """White noise on magnetometer (counts)."""
    return np.random.normal(0, scale, 3)


# ── motion profiles ────────────────────────────────────────────────────────────
class _IdleMotion:
    def __init__(self):
        self.q = np.array([1.0, 0.0, 0.0, 0.0])

    def step(self, dt: float):
        omega = _gyro_noise(0.002)
        return self.q.copy(), omega


class _SpinZMotion:
    """Constant rotation around Z axis at ~30 deg/s."""
    def __init__(self, rate_rad_s: float = math.radians(30)):
        self.q = np.array([1.0, 0.0, 0.0, 0.0])
        self.rate = rate_rad_s  # rad/s around Z

    def step(self, dt: float):
        omega = np.array([0.0, 0.0, self.rate]) + _gyro_noise()
        # integrate quaternion: q_dot = 0.5 * q ⊗ [0, ω]
        dq = 0.5 * _quat_mult(self.q, np.array([0.0, *omega])) * dt
        self.q = _quat_normalize(self.q + dq)
        return self.q.copy(), omega


class _TumbleMotion:
    """Slow tumble around all axes."""
    def __init__(self):
        self.q = np.array([1.0, 0.0, 0.0, 0.0])
        self.t = 0.0

    def step(self, dt: float):
        self.t += dt
        omega = np.array([
            math.radians(15) * math.sin(self.t * 0.7),
            math.radians(10) * math.cos(self.t * 0.5),
            math.radians(20) * math.sin(self.t * 0.3 + 1.0),
        ]) + _gyro_noise()
        dq = 0.5 * _quat_mult(self.q, np.array([0.0, *omega])) * dt
        self.q = _quat_normalize(self.q + dq)
        return self.q.copy(), omega


class _StepMotion:
    """Discrete 90° steps with 2s pauses."""
    def __init__(self):
        self.q = np.array([1.0, 0.0, 0.0, 0.0])
        self.t = 0.0
        self.target_q = self.q.copy()
        self.step_t = 0.0

    def step(self, dt: float):
        self.t += dt
        # every 3 seconds, snap to a new target orientation
        if (self.t - self.step_t) > 3.0:
            self.step_t = self.t
            axis = np.array([
                random.uniform(-1, 1),
                random.uniform(-1, 1),
                random.uniform(-1, 1),
            ])
            self.target_q = _quat_from_axis_angle(axis, math.radians(90))

        # slerp toward target
        dot = np.clip(np.dot(self.q, self.target_q), -1.0, 1.0)
        if abs(dot) > 0.9999:
            omega = _gyro_noise()
        else:
            theta = math.acos(abs(dot))
            omega = np.array([0.0, 0.0, theta / 0.1]) + _gyro_noise()
            dq = 0.5 * _quat_mult(self.q, np.array([0.0, *omega])) * dt
            self.q = _quat_normalize(self.q + dq)

        return self.q.copy(), omega


# ── main simulator class ───────────────────────────────────────────────────────
class Simulator:
    """
    Generates TelemetryPackets at a given rate.

    Parameters
    ----------
    motion : MotionProfile
        One of "idle", "spin_z", "tumble", "step"
    rate_hz : int
        Packets per second (default 100, matching firmware spec)
    realtime : bool
        If True, sleep between packets to match real timing.
        If False, generate as fast as possible (useful for testing).
    seed : int | None
        Random seed for reproducibility.
    """

    _PROFILES = {
        "idle":   _IdleMotion,
        "spin_z": _SpinZMotion,
        "tumble": _TumbleMotion,
        "step":   _StepMotion,
    }

    def __init__(
        self,
        motion: MotionProfile = "spin_z",
        rate_hz: int = 100,
        realtime: bool = True,
        seed: int | None = None,
    ):
        if seed is not None:
            random.seed(seed)
            np.random.seed(seed)

        self.rate_hz   = rate_hz
        self.dt        = 1.0 / rate_hz
        self.realtime  = realtime
        self._motion   = self._PROFILES[motion]()
        self._t_ms     = 0          # simulated time in milliseconds
        self._running  = False

    def next_packet(self) -> TelemetryPacket:
        """Generate a single packet and advance the simulation by one timestep."""
        q, omega = self._motion.step(self.dt)

        # Rotate Earth's magnetic field by current attitude to get sensor reading
        mag_vec = _quat_rotate_vector(q, MAG_EARTH_FIELD) + _mag_noise()
        mag_int = tuple(int(np.clip(v, -32768, 32767)) for v in mag_vec)

        pkt = TelemetryPacket(
            timestamp_ms=self._t_ms,
            q_w=float(q[0]), q_x=float(q[1]),
            q_y=float(q[2]), q_z=float(q[3]),
            gyro_x=float(omega[0]),
            gyro_y=float(omega[1]),
            gyro_z=float(omega[2]),
            mag_x=mag_int[0], mag_y=mag_int[1], mag_z=mag_int[2],
        )

        self._t_ms += int(self.dt * 1000)
        return pkt

    def stream(self, max_packets: int | None = None) -> Iterator[TelemetryPacket]:
        """
        Yield TelemetryPackets indefinitely (or up to max_packets).
        If realtime=True, sleeps between packets to match rate_hz.
        """
        self._running = True
        count = 0
        interval = self.dt

        while self._running:
            t0 = time.perf_counter()
            pkt = self.next_packet()
            yield pkt
            count += 1

            if max_packets is not None and count >= max_packets:
                break

            if self.realtime:
                elapsed = time.perf_counter() - t0
                sleep_s = interval - elapsed
                if sleep_s > 0:
                    time.sleep(sleep_s)

    def stop(self):
        self._running = False

    def as_bytes_stream(self, max_packets: int | None = None) -> Iterator[bytes]:
        """Yield raw packed bytes — useful for testing the parser."""
        for pkt in self.stream(max_packets=max_packets):
            yield pack(pkt)


# ── quick smoke test ───────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    profile = sys.argv[1] if len(sys.argv) > 1 else "spin_z"
    print(f"Simulator smoke test — profile: {profile}")
    print(f"Packet size: {PACKET_SIZE} bytes")
    print()

    sim = Simulator(motion=profile, rate_hz=100, realtime=False, seed=42)
    for i, pkt in enumerate(sim.stream(max_packets=5)):
        raw = pack(pkt)
        roundtrip = unpack(raw)
        ok = roundtrip is not None
        print(f"  [{i}] {pkt}")
        print(f"       packed={len(raw)}B  roundtrip={'OK' if ok else 'FAIL'}")

    print()
    print("All packets packed and round-tripped successfully." if ok else "ROUND-TRIP FAILED")
