"""Gyro zero-point check on a stopped plate (core/gyrorest.py + FlatSatPipeline._check_gyro_rest)."""
import math
import os
import random
import sys
import time
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import errcodes as E
from core import gyrorest as G
from core.errcodes import TerminusError


def vecs(mean_dps=(0.0, 0.0, 0.0), noise_dps=0.05, n=40, seed=1):
    rnd = random.Random(seed)
    return [tuple(math.radians(m + rnd.gauss(0, noise_dps)) for m in mean_dps) for _ in range(n)]


def test_quiet_plate_is_ok():
    r = G.judge(vecs((0.07, -0.04, 0.1)))
    assert r.verdict == G.OK and r.bias_dps < 0.5


def test_the_2026_11_20_case_is_an_offset():
    # sensor X read +21.39 dps with 0.04 dps scatter on a stopped plate
    r = G.judge(vecs((0.0, 0.0, -21.43), noise_dps=0.04))
    assert r.verdict == G.OFFSET and r.bias_dps == pytest.approx(21.43, abs=0.1) and r.dominant_axis == "z"


def test_a_hand_turned_plate_is_not_called_an_offset():
    r = G.judge(vecs((0.0, 0.0, 10.0), noise_dps=8.0))
    assert r.verdict == G.MOVING


def test_too_few_samples():
    assert G.judge(vecs(n=3)).verdict == G.TOO_FEW


def test_small_constant_bias_below_the_limit_passes():
    assert G.judge(vecs((0.0, 0.0, 0.3), noise_dps=0.05)).verdict == G.OK


# ── 2026-12-22: the 1.2-1.5 dps zero points that the old 3 dps limit let through ───────────────────────
def test_limit_sits_between_the_healthy_and_the_bad_readings_of_2026_12_22():
    # healthy host readings that day: 0.07-0.19 dps; bad ones: 1.22-1.46 dps
    assert 0.19 * 2 < G.DEFAULT_LIMIT_DPS < 1.22 / 2 + 0.2 and G.DEFAULT_LIMIT_DPS == 0.5


@pytest.mark.parametrize("bias", [1.22, 1.24, 1.27, 1.44, 1.46])
def test_the_bad_zero_points_of_2026_12_22_are_offsets(bias):
    r = G.judge(vecs((0.0, 0.0, -bias), noise_dps=0.07, n=40, seed=5))
    assert r.verdict == G.OFFSET and r.bias_dps == pytest.approx(bias, abs=0.1)


@pytest.mark.parametrize("bias", [0.0, 0.07, 0.19, 0.25])
def test_the_healthy_zero_points_of_2026_12_22_pass(bias):
    r = G.judge(vecs((0.0, 0.0, bias), noise_dps=0.07, n=40, seed=7))
    assert r.verdict == G.OK


def test_the_gyro_bias_check_values_of_2026_12_22_pass():
    # option a at 14:19: bias +0.026 / +0.062 / -0.043 dps, noise 0.06-0.075 per axis
    assert G.judge(vecs((0.026, 0.062, -0.043), noise_dps=0.07, n=40, seed=3)).verdict == G.OK


def test_a_slightly_jostled_plate_is_flagged_not_waved_through():
    # 0.7 dps steady with small scatter: not a still plate, and not "moving" either
    assert G.judge(vecs((0.0, 0.0, 0.7), noise_dps=0.1)).verdict == G.OFFSET


def test_registry_has_hw_301():
    assert E.GYRO_OFFSET.code == "HW-301" and E.GYRO_OFFSET.exit_code == 10


# ── the pipeline step ─────────────────────────────────────────────────────────
def pipeline(samples, motor=True, port="COM4", spin=30.0, running=True):
    import main
    p = main.FlatSatPipeline.__new__(main.FlatSatPipeline)
    p.motor = NS(stops=0, stop=lambda: None) if motor else None
    stops = []
    if p.motor is not None:
        p.motor.stop = lambda: stops.append(1)
    p._port, p._spin_dps, p._stall_s, p._running = port, spin, 5.0, running
    p.REST_DISCARD_S = 0.0

    class B:
        def stream(self, stall_timeout_s=None):
            for g in samples:
                yield NS(gyro=g)

    p.bridge = B()
    return p, stops


def test_offset_on_stopped_plate_raises_hw301_and_stops_the_motor_first(caplog):
    p, stops = pipeline(vecs((0.0, 0.0, -21.43), noise_dps=0.04, n=60))
    with pytest.raises(TerminusError) as ei:
        p._check_gyro_rest()
    assert ei.value.code is E.GYRO_OFFSET and "21.4" in ei.value.detail and "8.6" in ei.value.detail
    assert stops == [1]


def test_pipeline_rejects_the_1_24_dps_zero_point_that_the_old_limit_passed():
    p, stops = pipeline(vecs((0.0, 0.0, -1.24), noise_dps=0.07, n=60, seed=11))
    with pytest.raises(TerminusError) as ei:
        p._check_gyro_rest()
    assert ei.value.code is E.GYRO_OFFSET and "1.2 dps" in ei.value.detail and "28.8" in ei.value.detail
    assert "limit is 0.5 dps" in ei.value.detail and stops == [1]


def test_pipeline_logs_the_new_limit_when_the_zero_is_good(caplog):
    import logging
    p, _ = pipeline(vecs((0.0, 0.0, 0.1), noise_dps=0.07, n=60, seed=2))
    with caplog.at_level(logging.INFO):
        p._check_gyro_rest()
    assert "Gyro zero point OK" in caplog.text and "(limit 0.5)" in caplog.text


def test_clean_plate_passes_and_logs(caplog):
    import logging
    p, stops = pipeline(vecs(n=60))
    with caplog.at_level(logging.INFO):
        p._check_gyro_rest()
    assert "Gyro zero point OK" in caplog.text and stops == [1]


def test_moving_plate_only_warns(caplog):
    import logging
    p, _ = pipeline(vecs((0, 0, 12.0), noise_dps=9.0, n=60))
    with caplog.at_level(logging.WARNING):
        p._check_gyro_rest()
    assert "check skipped" in caplog.text


def test_skipped_without_hardware_motor_or_spin():
    for kw in (dict(motor=False), dict(port=None), dict(spin=None)):
        p, stops = pipeline(vecs((0, 0, -21.0), noise_dps=0.04, n=60), **kw)
        p._check_gyro_rest()          # must not raise or touch the motor
        assert stops == []


def test_early_packets_are_discarded_while_the_motor_stops(monkeypatch):
    import main
    # first 20 packets (decelerating, would look like a big rate) are inside the discard window
    p, _ = pipeline([])
    p.REST_DISCARD_S = 0.3
    fast = vecs((0, 0, 20.0), noise_dps=0.04, n=20)
    still = vecs(n=60)

    class B:
        def stream(self, stall_timeout_s=None):
            for g in fast:
                yield NS(gyro=g)
            time.sleep(0.35)
            for g in still:
                yield NS(gyro=g)

    p.bridge = B()
    p._check_gyro_rest()              # passes only if the first 20 were thrown away
