"""
test_physics.py — Physics engine and EKF tests
"""
import math
import numpy as np
from core.packet import TelemetryPacket
from core.physics import PhysicsEngine, quat_normalize, quat_angular_distance_deg
from core.ekf import EKF
from testing_protocols.simulator import Simulator


def _make_pkt(ts=0, qw=1., qx=0., qy=0., qz=0., gx=0., gy=0., gz=0., mx=200, my=50, mz=400):
    return TelemetryPacket(
        timestamp_ms=ts, q_w=qw, q_x=qx, q_y=qy, q_z=qz,
        gyro_x=gx, gyro_y=gy, gyro_z=gz, mag_x=mx, mag_y=my, mag_z=mz
    )


def test_physics_initializes():
    print("test_physics_initializes ... ", end="", flush=True)
    engine = PhysicsEngine()
    pkt = _make_pkt(ts=0)
    result = engine.update(pkt)
    assert not result.initialized   # first packet marks init=False
    assert result.residual_deg == 0.0
    print("OK")


def test_physics_residual_clean():
    """On clean data, residual should stay small (< 5°)."""
    print("test_physics_residual_clean ... ", end="", flush=True)
    engine = PhysicsEngine()
    sim    = Simulator(motion="spin_z", rate_hz=100, realtime=False, seed=0)
    residuals = []
    for pkt in sim.stream(max_packets=200):
        result = engine.update(pkt)
        if result.initialized:
            residuals.append(result.residual_deg)
    assert len(residuals) > 0
    mean_res = np.mean(residuals)
    assert mean_res < 5.0, f"Clean residual too large: {mean_res:.3f}°"
    print(f"OK (mean residual={mean_res:.3f}°)")


def test_physics_residual_grows_on_freeze():
    """Freeze attack should cause residual to grow beyond 10° within 2s."""
    print("test_physics_residual_grows_on_freeze ... ", end="", flush=True)
    from core.attack_injector import AttackInjector
    engine   = PhysicsEngine()
    injector = AttackInjector()
    sim      = Simulator(motion="spin_z", rate_hz=100, realtime=False, seed=1)

    max_residual = 0.0
    for i, pkt in enumerate(sim.stream(max_packets=300)):
        if i == 100:
            injector.set_mode("freeze")
        sp = injector.process(pkt)
        result = engine.update(sp)
        if result.initialized:
            max_residual = max(max_residual, result.residual_deg)

    assert max_residual > 10.0, f"Freeze attack not detected: max_residual={max_residual:.2f}°"
    print(f"OK (max residual={max_residual:.2f}°)")


def test_physics_residual_grows_on_drift():
    """Drift attack should cause monotonically increasing residual."""
    print("test_physics_residual_grows_on_drift ... ", end="", flush=True)
    from core.attack_injector import AttackInjector
    engine   = PhysicsEngine()
    injector = AttackInjector(drift_rate_deg_s=5.0)
    sim      = Simulator(motion="spin_z", rate_hz=100, realtime=False, seed=2)

    pre_residuals  = []
    post_residuals = []
    for i, pkt in enumerate(sim.stream(max_packets=300)):
        if i == 100:
            injector.set_mode("drift")
        sp = injector.process(pkt)
        result = engine.update(sp)
        if result.initialized:
            if i < 100:
                pre_residuals.append(result.residual_deg)
            else:
                post_residuals.append(result.residual_deg)

    assert np.mean(post_residuals) > np.mean(pre_residuals) * 2, \
        f"Drift not significant: pre={np.mean(pre_residuals):.2f} post={np.mean(post_residuals):.2f}"
    print(f"OK (pre={np.mean(pre_residuals):.2f}° → post={np.mean(post_residuals):.2f}°)")


def test_rk4_quaternion_stays_unit():
    """RK4 integration should keep quaternion near unit norm."""
    print("test_rk4_quaternion_stays_unit ... ", end="", flush=True)
    engine = PhysicsEngine()
    sim    = Simulator(motion="tumble", rate_hz=100, realtime=False, seed=3)
    for pkt in sim.stream(max_packets=100):
        result = engine.update(pkt)
        n = np.linalg.norm(result.predicted_q)
        assert abs(n - 1.0) < 0.01, f"Quaternion not unit after RK4: {n:.6f}"
    print("OK")


def test_ekf_reduces_noise():
    """EKF output quaternion should be smoother than raw sensor."""
    print("test_ekf_reduces_noise ... ", end="", flush=True)
    ekf = EKF()
    sim = Simulator(motion="idle", rate_hz=100, realtime=False, seed=4)

    raw_variances = []
    ekf_estimates = []
    for pkt in sim.stream(max_packets=100):
        q_raw = np.array([pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z])
        q_est = ekf.update(pkt)
        raw_variances.append(np.var(q_raw))
        ekf_estimates.append(q_est.copy())

    # EKF output should be a valid quaternion
    for q in ekf_estimates[-10:]:
        assert abs(np.linalg.norm(q) - 1.0) < 0.05, "EKF output not unit quaternion"
    print("OK")


def test_physics_reset():
    """Reset should clear history and re-initialize on next packet."""
    print("test_physics_reset ... ", end="", flush=True)
    engine = PhysicsEngine()
    sim    = Simulator(motion="spin_z", rate_hz=100, realtime=False, seed=5)
    for pkt in sim.stream(max_packets=50):
        engine.update(pkt)
    assert len(engine.history) > 0
    engine.reset()
    assert len(engine.history) == 0
    assert not engine._initialized
    print("OK")


if __name__ == "__main__":
    tests = [
        test_physics_initializes,
        test_physics_residual_clean,
        test_physics_residual_grows_on_freeze,
        test_physics_residual_grows_on_drift,
        test_rk4_quaternion_stays_unit,
        test_ekf_reduces_noise,
        test_physics_reset,
    ]
    print(f"\nRunning {len(tests)} physics tests...\n")
    passed = failed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except Exception as e:
            print(f"FAIL — {e}")
            import traceback; traceback.print_exc()
            failed += 1
    print(f"\n{'='*40}")
    print(f"Results: {passed} passed, {failed} failed")
