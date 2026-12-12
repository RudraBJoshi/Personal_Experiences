"""
test_mount.py — IMU mount-correction tests
"""
import json
import math
import os
import tempfile

import numpy as np

from core.mount import (MountCorrection, load_mount, quat_between_to_z,
                        _qmul, _qconj, _rotate, DEFAULT_PATH)
from core.packet import TelemetryPacket
from core.serial_bridge import SerialBridge

Z = np.array([0.0, 0.0, 1.0])


def _rand_unit_quat(rng):
    q = rng.normal(size=4)
    return q / np.linalg.norm(q)


def _z_rot(theta):
    return np.array([math.cos(theta / 2), 0.0, 0.0, math.sin(theta / 2)])


def _spin_profile(n=200, back_and_forth=False):
    """Body angular rate about +Z (rad/s) and the integrated angle (dt = 1/15 s)."""
    dt = 1.0 / 15.0
    t = np.arange(n) * dt
    w = 1.0 + 0.4 * np.sin(2 * math.pi * 0.3 * t)          # ~57 deg/s, varying
    if back_and_forth:
        w = np.where(t < t[-1] / 2, w, -0.3 * w)             # mostly CCW, brief reversal
    theta = np.cumsum(w) * dt
    return w, theta


def test_identity_passthrough():
    print("test_identity_passthrough ... ", end="", flush=True)
    pkt = TelemetryPacket(100, 0.5, 0.5, 0.5, 0.5, 0.1, 0.2, 0.3, 10, 20, 30)
    out = MountCorrection.identity().apply(pkt)
    assert out is pkt
    print("OK")


def test_quat_between_to_z():
    print("test_quat_between_to_z ... ", end="", flush=True)
    rng = np.random.default_rng(0)
    vecs = [rng.normal(size=3) for _ in range(50)]
    vecs += [Z, -Z, np.array([1e-9, 0, 1.0]), np.array([1e-9, 0, -1.0]),
             np.array([1.0, 0, 0]), np.array([0, -1.0, 0])]
    for v in vecs:
        u = v / np.linalg.norm(v)
        q = quat_between_to_z(u)
        assert abs(np.linalg.norm(q) - 1) < 1e-9
        assert np.allclose(_rotate(q, u), Z, atol=1e-7), f"u={u}"
    print("OK")


def test_recovers_random_mounting_gyro():
    print("test_recovers_random_mounting_gyro ... ", end="", flush=True)
    rng = np.random.default_rng(1)
    for _ in range(25):
        m_true = _rand_unit_quat(rng)
        w, _ = _spin_profile(back_and_forth=bool(rng.integers(0, 2)))
        # sensor gyro = rotation of the body gyro:  v_s = m v_b m*
        gyro_s = np.array([_rotate(m_true, [0, 0, wi]) for wi in w])
        gyro_s += rng.normal(0, 0.003, gyro_s.shape)            # sensor noise
        est = MountCorrection.estimate_spin_axis(gyro_s)
        assert est.ok, f"purity={est.purity:.3f} sign={est.sign_ratio:.3f}"
        mc = MountCorrection.from_spin_axis(est.axis_sensor)
        corr = np.array([mc.rotate_vector(g) for g in gyro_s])
        assert np.max(np.abs(corr[:, :2])) < 0.02, "X/Y leakage after correction"
        assert np.max(np.abs(corr[:, 2] - w)) < 0.02, "Z rate wrong (sign/scale)"
    print("OK")


def test_quaternion_consistent_after_correction():
    print("test_quaternion_consistent_after_correction ... ", end="", flush=True)
    rng = np.random.default_rng(2)
    for _ in range(15):
        m_true = _rand_unit_quat(rng)
        q0 = _rand_unit_quat(rng)
        w, theta = _spin_profile(back_and_forth=True)
        gyro_s = np.array([_rotate(m_true, [0, 0, wi]) for wi in w])
        # true body attitude, then what the (tilted) sensor reports: q_s = q_b * m_true*
        q_b = [_qmul(q0, _z_rot(th)) for th in theta]
        q_s = [_qmul(qb, _qconj(m_true)) for qb in q_b]

        est = MountCorrection.estimate_spin_axis(gyro_s)
        mc = MountCorrection.from_spin_axis(est.axis_sensor)
        qc = [mc.rotate_quaternion(q) for q in q_s]
        for q in qc:
            assert abs(np.linalg.norm(q) - 1) < 1e-9
        # The unobservable constant yaw cancels in relative rotations, which must
        # be pure rotations about +Z by the true integrated angle.
        for i in (20, 80, 150, 199):
            rel = _qmul(_qconj(qc[0]), qc[i])
            if rel[0] < 0:
                rel = -rel
            dth = theta[i] - theta[0]
            expect = _z_rot(dth)
            if expect[0] < 0:
                expect = -expect
            assert np.allclose(rel, expect, atol=2e-3), f"i={i} rel={rel} expect={expect}"
    print("OK")


def test_upside_down_board():
    print("test_upside_down_board ... ", end="", flush=True)
    # board mounted flipped: sensor +Z points down, spin axis is -Z in the sensor frame
    w, _ = _spin_profile()
    gyro_s = np.stack([np.zeros_like(w), np.zeros_like(w), -w], axis=1)
    est = MountCorrection.estimate_spin_axis(gyro_s)
    mc = MountCorrection.from_spin_axis(est.axis_sensor)
    corr = np.array([mc.rotate_vector(g) for g in gyro_s])
    assert np.allclose(corr[:, 2], w, atol=1e-6)
    assert np.max(np.abs(corr[:, :2])) < 1e-6
    print("OK")


def test_rejects_bad_motion():
    print("test_rejects_bad_motion ... ", end="", flush=True)
    rng = np.random.default_rng(3)
    # stationary plate
    try:
        MountCorrection.estimate_spin_axis(rng.normal(0, 0.003, (100, 3)))
        assert False, "stationary data should raise"
    except ValueError:
        pass
    # tumbling about changing axes: purity must be low
    g = rng.normal(0, 1.0, (300, 3))
    est = MountCorrection.estimate_spin_axis(g)
    assert not est.ok
    # exactly symmetric back-and-forth: axis is fine but direction is ambiguous
    w = np.concatenate([np.ones(100), -np.ones(100)])
    g = np.stack([np.zeros(200), np.zeros(200), w], axis=1)
    est = MountCorrection.estimate_spin_axis(g)
    assert est.sign_ratio < 0.5 and not est.ok
    print("OK")


def test_packet_mag_and_int16_clamp():
    print("test_packet_mag_and_int16_clamp ... ", end="", flush=True)
    # 90° about X taken as the mount: sensor Y/Z swap roles in the vector rotation
    mc = MountCorrection.from_spin_axis([0.0, -1.0, 0.0])   # spin axis along sensor -Y
    pkt = TelemetryPacket(0, 1, 0, 0, 0, 0.0, -1.0, 0.0, 100, -200, 300)
    out = mc.apply(pkt)
    assert abs(out.gyro_z - 1.0) < 1e-6 and abs(out.gyro_x) < 1e-6 and abs(out.gyro_y) < 1e-6
    assert isinstance(out.mag_x, int) and isinstance(out.mag_z, int)
    assert abs(math.sqrt(sum(v * v for v in out.mag)) - math.sqrt(100**2 + 200**2 + 300**2)) < 2
    big = TelemetryPacket(0, 1, 0, 0, 0, 0, 0, 0, 32767, 32767, 32767)
    out = MountCorrection.from_spin_axis([1.0, 1.0, 0.0]).apply(big)
    assert all(-32768 <= v <= 32767 for v in out.mag)
    print("OK")


def test_json_roundtrip_and_load():
    print("test_json_roundtrip_and_load ... ", end="", flush=True)
    mc = MountCorrection.from_spin_axis([0.3, -0.5, 0.8], meta={"purity": 0.97})
    cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as d:
        os.chdir(d)
        try:
            assert load_mount(None) is None                      # no file -> no correction
            try:
                load_mount("nope.json")
                assert False, "explicit missing path must raise"
            except FileNotFoundError:
                pass
            mc.to_json()
            assert os.path.exists(DEFAULT_PATH)
            back = load_mount(None)                              # auto-load
            assert back is not None and np.allclose(back.m, mc.m, atol=1e-9)
            with open("bad.json", "w") as f:
                json.dump({"m": [2, 0, 0, 0]}, f)
            try:
                MountCorrection.from_json("bad.json")
                assert False, "non-unit quaternion must raise"
            except ValueError:
                pass
        finally:
            os.chdir(cwd)
    print("OK")


def test_bridge_applies_mount():
    print("test_bridge_applies_mount ... ", end="", flush=True)
    mc = MountCorrection.from_spin_axis([1.0, 0.0, 0.0])     # pretend sensor X is the spin axis
    bridge = SerialBridge.from_simulator(motion="spin_z", rate_hz=100, seed=5)
    bridge.mount = mc
    pkts = list(bridge.stream(max_packets=20))
    bridge.close()
    raw = SerialBridge.from_simulator(motion="spin_z", rate_hz=100, seed=5)
    ref = list(raw.stream(max_packets=20))
    raw.close()
    assert len(pkts) == 20 and bridge.stats.packets_received == 20
    for a, b in zip(pkts, ref):
        expect = mc.rotate_vector(b.gyro)
        assert np.allclose(a.gyro, expect, atol=1e-5)
        assert abs(sum(x * x for x in a.quaternion) - 1) < 1e-4
    print("OK")


if __name__ == "__main__":
    tests = [
        test_identity_passthrough,
        test_quat_between_to_z,
        test_recovers_random_mounting_gyro,
        test_quaternion_consistent_after_correction,
        test_upside_down_board,
        test_rejects_bad_motion,
        test_packet_mag_and_int16_clamp,
        test_json_roundtrip_and_load,
        test_bridge_applies_mount,
    ]
    print(f"\nRunning {len(tests)} mount tests...\n")
    passed = failed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except Exception as e:
            import traceback
            print(f"FAIL — {e!r}")
            traceback.print_exc()
            failed += 1
    print(f"\n{'='*40}")
    print(f"Results: {passed} passed, {failed} failed")
    if failed == 0:
        print("All tests passed ✓")
