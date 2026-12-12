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
    assert G.judge(vecs((0.0, 0.0, 2.5), noise_dps=0.05)).verdict == G.OK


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
