"""
test_closed_loop.py — closed-loop controller tests against simulated plants

A fake plant (first-order lag, optional gain / sign flip / dead motor) stands in
for the motor + plate + IMU, so the direction probe, the PI loop and the safety
limits can be exercised without hardware.
"""
import math
import time

import numpy as np

from core.closed_loop import ClosedLoopController
from core.packet import TelemetryPacket


class FakeMotor:
    def __init__(self):
        self.cmd = 0.0
        self.history = []
        self.stopped = False

    def spin(self, x):
        self.cmd = float(x)
        self.history.append(float(x))
        self.stopped = False
        return f"OK SPIN {x}"

    def stop(self):
        self.cmd = 0.0
        self.stopped = True
        return "OK STOP"


class FakeBridge:
    """Plant: rate' = (sign * gain * cmd - rate) / tau, sampled at 100 Hz."""

    def __init__(self, motor, sign=1.0, gain=1.0, tau=0.1, dead_telemetry=False):
        self.motor, self.sign, self.gain, self.tau = motor, sign, gain, tau
        self.rate = 0.0                       # deg/s along the sensor axis
        self.dead = dead_telemetry
        self.t_ms = 0
        self.dt = 0.01

    def _step(self):
        time.sleep(self.dt)
        goal = self.sign * self.gain * self.motor.cmd
        self.rate += (goal - self.rate) * self.dt / self.tau
        self.t_ms += 10
        w = math.radians(self.rate) + np.random.normal(0, 0.002)
        return TelemetryPacket(self.t_ms, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, float(w), 0, 0, 0)

    def read_one(self, timeout=1.0):
        if self.dead:
            time.sleep(min(timeout, 0.2))
            return None
        return self._step()

    def stream(self, max_packets=None, on_corrupt="warn"):
        while True:
            yield self._step()

    def stop(self):
        pass

    def close(self):
        pass


def _controller(motor, bridge, target=30.0, **kw):
    params = dict(update_interval_s=0.1, smoothing_window=5,
                  probe_seconds=0.6, probe_settle_s=0.5)
    params.update(kw)
    return ClosedLoopController(bridge=bridge, motor=motor, target_deg_s=target, **params)


def test_converges_normal_plant():
    print("test_converges_normal_plant ... ", end="", flush=True)
    m = FakeMotor(); b = FakeBridge(m)
    c = _controller(m, b)
    c.run(max_updates=30)
    assert c.rate_sign == 1.0
    assert abs(c.stats.measured_deg_s - 30.0) < 3.0, c.stats
    assert m.stopped
    print("OK")


def test_auto_flips_reversed_gyro():
    print("test_auto_flips_reversed_gyro ... ", end="", flush=True)
    m = FakeMotor(); b = FakeBridge(m, sign=-1.0)       # gyro reads negative for a positive command
    c = _controller(m, b)
    c.run(max_updates=30)
    assert c.rate_sign == -1.0
    assert abs(c.stats.measured_deg_s - 30.0) < 3.0, c.stats
    assert max(abs(x) for x in m.history) <= 60.0 + 1e-6, "command exceeded safety band"
    print("OK")


def test_compensates_lossy_motor():
    print("test_compensates_lossy_motor ... ", end="", flush=True)
    m = FakeMotor(); b = FakeBridge(m, gain=0.8)        # plate turns at 80% of commanded
    c = _controller(m, b)
    c.run(max_updates=40)
    assert abs(c.stats.measured_deg_s - 30.0) < 3.0, c.stats
    assert 33.0 < m.history[-1] < 42.0, f"commanded {m.history[-1]} should be ~37.5"
    print("OK")


def test_dead_plate_aborts_and_stops():
    print("test_dead_plate_aborts_and_stops ... ", end="", flush=True)
    m = FakeMotor(); b = FakeBridge(m, gain=0.0)         # motor does nothing
    c = _controller(m, b)
    try:
        c.run(max_updates=30)
        assert False, "should have raised"
    except RuntimeError as e:
        assert "not turning" in str(e)
    assert m.stopped
    print("OK")


def test_no_telemetry_aborts():
    print("test_no_telemetry_aborts ... ", end="", flush=True)
    m = FakeMotor(); b = FakeBridge(m, dead_telemetry=True)
    c = _controller(m, b, probe_seconds=4.0)
    t0 = time.time()
    try:
        c.run(max_updates=5)
        assert False, "should have raised"
    except RuntimeError as e:
        assert "telemetry" in str(e).lower()
    assert time.time() - t0 < 8.0
    assert m.stopped
    print("OK")


def test_wrong_sign_forced_is_caught():
    print("test_wrong_sign_forced_is_caught ... ", end="", flush=True)
    m = FakeMotor(); b = FakeBridge(m, sign=-1.0)
    c = _controller(m, b, rate_sign=1.0)                 # user forces the wrong sign
    try:
        c.run(max_updates=40)
        assert False, "positive-feedback runaway should have been stopped"
    except RuntimeError as e:
        assert "opposite sign" in str(e)
    assert max(abs(x) for x in m.history) <= 60.0 + 1e-6, "command ran away"
    assert m.stopped
    print("OK")


def test_command_clamped_when_plant_too_weak():
    print("test_command_clamped_when_plant_too_weak ... ", end="", flush=True)
    m = FakeMotor(); b = FakeBridge(m, gain=0.3)         # can never reach target
    c = _controller(m, b, min_probe_fraction=0.05)
    c.run(max_updates=40)
    assert max(abs(x) for x in m.history) <= 60.0 + 1e-6, max(m.history)
    assert m.history[-1] > 0
    print("OK")


def test_negative_target():
    print("test_negative_target ... ", end="", flush=True)
    m = FakeMotor(); b = FakeBridge(m)
    c = _controller(m, b, target=-30.0)
    c.run(max_updates=30)
    assert abs(c.stats.measured_deg_s - (-30.0)) < 3.0, c.stats
    assert all(x < 0 for x in m.history)
    print("OK")


def test_zero_target_rejected():
    print("test_zero_target_rejected ... ", end="", flush=True)
    m = FakeMotor(); b = FakeBridge(m)
    try:
        _controller(m, b, target=0.0)
        assert False
    except ValueError:
        pass
    print("OK")


if __name__ == "__main__":
    np.random.seed(0)
    tests = [
        test_converges_normal_plant,
        test_auto_flips_reversed_gyro,
        test_compensates_lossy_motor,
        test_dead_plate_aborts_and_stops,
        test_no_telemetry_aborts,
        test_wrong_sign_forced_is_caught,
        test_command_clamped_when_plant_too_weak,
        test_negative_target,
        test_zero_target_rejected,
    ]
    print(f"\nRunning {len(tests)} closed-loop tests...\n")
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
