"""Tests for core/rawlog.py (the --raw-log per-packet diagnostic CSV)."""
import csv
import dataclasses
import logging
import math
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core.packet import TelemetryPacket
from core.physics import PhysicsEngine
from core.rawlog import COLUMNS, RawPacketLog, verdict


def quat_z(deg):
    h = math.radians(deg) / 2
    return (math.cos(h), 0.0, 0.0, math.sin(h))


def packet(t_ms, yaw_deg=0.0, gz_dps=0.0):
    w, x, y, z = quat_z(yaw_deg)
    return TelemetryPacket(t_ms, w, x, y, z, 0.0, 0.0, math.radians(gz_dps), 100, 200, 300)


class Result:
    def __init__(self, residual, rq, pq=None, initialized=True):
        self.residual_deg, self.initialized = residual, initialized
        self.reported_q = np.array(rq)
        self.predicted_q = np.array(pq if pq is not None else rq)


class Alert:
    def __init__(self, cusum=1.5, triggered=False):
        self.cusum_stat, self.triggered = cusum, triggered


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def rows(path):
    with open(path) as f:
        return list(csv.DictReader(f))


def feed(rl, n, start_ms=0, dt=68, gz=100.0, residual=0.0, yaw0=0.0):
    for i in range(n):
        t = start_ms + i * dt
        yaw = yaw0 + gz * (t / 1000.0)
        p = packet(t, yaw, gz)
        rl.record(p, p, Result(residual, quat_z(yaw)))


def test_nothing_written_until_first_packet(tmp_path):
    path = tmp_path / "r.csv"
    rl = RawPacketLog(str(path))
    assert not path.exists()
    rl.close()


def test_header_rows_and_dt(tmp_path):
    path = tmp_path / "r.csv"
    rl = RawPacketLog(str(path), clock=Clock())
    feed(rl, 5, start_ms=1000, dt=68, gz=90.0)
    rl.close()
    rs = rows(str(path))
    assert list(rs[0].keys()) == COLUMNS and len(rs) == 5 and rl.rows == 5
    assert [int(r["dt_ms"]) for r in rs] == [0, 68, 68, 68, 68]
    assert float(rs[2]["gyro_dps"]) == pytest.approx(90.0, abs=1e-3)
    assert float(rs[2]["exp_step_deg"]) == pytest.approx(90.0 * 0.068, abs=1e-3)
    assert float(rs[2]["rep_step_deg"]) == pytest.approx(90.0 * 0.068, abs=1e-2)


def test_sensor_frame_gyro_comes_from_last_raw(tmp_path):
    path = tmp_path / "r.csv"
    rl = RawPacketLog(str(path), clock=Clock())
    p = packet(0, 0, 50.0)
    sensor = dataclasses.replace(p, gyro_x=1.0, gyro_y=2.0, gyro_z=3.0)
    rl.record(p, p, Result(0.0, quat_z(0)), None, sensor)
    rl.close()
    r = rows(str(path))[0]
    assert (float(r["sgyro_x"]), float(r["sgyro_y"]), float(r["sgyro_z"])) == (1.0, 2.0, 3.0)
    assert float(r["gyro_z"]) == pytest.approx(math.radians(50.0), rel=1e-4)


def test_alert_and_injected_flags(tmp_path):
    path = tmp_path / "r.csv"
    rl = RawPacketLog(str(path), clock=Clock())
    raw = packet(0, 0, 10.0)
    frozen = dataclasses.replace(raw, gyro_z=0.0)
    rl.record(raw, raw, Result(0.0, quat_z(0)), Alert(2.5, False))
    rl.record(raw, frozen, Result(0.0, quat_z(0)), Alert(9.0, True))
    rl.close()
    a, b = rows(str(path))
    assert (a["alert"], a["injected"], float(a["cusum"])) == ("0", "0", 2.5)
    assert (b["alert"], b["injected"], float(b["cusum"])) == ("1", "1", 9.0)


def test_uninitialized_residual_never_counts_as_step(tmp_path, caplog):
    rl = RawPacketLog(str(tmp_path / "r.csv"), clock=Clock())
    p = packet(0)
    with caplog.at_level(logging.WARNING):
        rl.record(p, p, Result(50.0, quat_z(0), initialized=False))
    rl.close()
    assert rl.steps == 0 and not caplog.records


def test_reported_jump_is_attributed_to_firmware(tmp_path, caplog):
    rl = RawPacketLog(str(tmp_path / "r.csv"), clock=Clock())
    feed(rl, 3, gz=0.0)
    p = packet(204, 70.0, 0.0)            # reported attitude jumps 70 deg, gyro says 0
    with caplog.at_level(logging.WARNING):
        rl.record(p, p, Result(66.8, quat_z(70.0)))
    rl.close()
    msgs = [r.getMessage() for r in caplog.records]
    assert len(msgs) == 1 and "RESIDUAL STEP" in msgs[0]
    assert "REPORTED quaternion jumped" in msgs[0] and "66.8" in msgs[0]
    assert rl.steps == 1


def test_gyro_spike_is_attributed_to_gyro(tmp_path, caplog):
    rl = RawPacketLog(str(tmp_path / "r.csv"), clock=Clock())
    feed(rl, 3, gz=0.0)
    p = packet(204, 0.0, 1500.0)          # 1500 dps * 68 ms = 102 deg expected, reported unchanged
    with caplog.at_level(logging.WARNING):
        rl.record(p, p, Result(30.0, quat_z(0.0)))
    rl.close()
    msgs = [r.getMessage() for r in caplog.records]
    assert len(msgs) == 1 and "GYRO sample implies" in msgs[0]


def test_agreeing_sides_say_so():
    assert "agree" in verdict(10.0, 12.0)
    assert "REPORTED" in verdict(60.0, 5.0)
    assert "GYRO" in verdict(5.0, 60.0)


def test_warnings_are_rate_limited(tmp_path, caplog):
    clk = Clock()
    rl = RawPacketLog(str(tmp_path / "r.csv"), warn_every_s=5.0, clock=clk)
    feed(rl, 2, gz=0.0)
    res = 0.0
    with caplog.at_level(logging.WARNING):
        for i in range(4):
            res += 20.0
            clk.t += 1.0
            p = packet(200 + 68 * i, 20.0 * (i + 1), 0.0)
            rl.record(p, p, Result(res, quat_z(20.0 * (i + 1))))
        assert len(caplog.records) == 1 and rl.steps == 4
        clk.t += 10.0
        res += 20.0
        p = packet(900, 100.0, 0.0)
        rl.record(p, p, Result(res, quat_z(100.0)))
    assert len(caplog.records) == 2


def test_small_steps_do_not_warn(tmp_path, caplog):
    rl = RawPacketLog(str(tmp_path / "r.csv"), clock=Clock())
    with caplog.at_level(logging.WARNING):
        for i in range(20):
            p = packet(i * 68)
            rl.record(p, p, Result(0.2 * i, quat_z(0)))
    rl.close()
    assert not caplog.records and rl.steps == 0


def test_close_flushes_and_later_records_are_ignored(tmp_path):
    path = tmp_path / "r.csv"
    rl = RawPacketLog(str(path), clock=Clock())
    feed(rl, 2)
    rl.close()
    rl.close()                              # idempotent
    feed(rl, 3, start_ms=500)
    assert len(rows(str(path))) == 2


def test_works_with_the_real_physics_engine(tmp_path):
    eng = PhysicsEngine()
    rl = RawPacketLog(str(tmp_path / "r.csv"), clock=Clock())
    for i in range(30):
        p = packet(i * 68, 100.0 * i * 0.068, 100.0)
        rl.record(p, p, eng.update(p))
    rl.close()
    rs = rows(str(tmp_path / "r.csv"))
    assert len(rs) == 30 and all(math.isfinite(float(r["residual_deg"])) for r in rs)


def test_main_flag_and_pipeline_wiring(tmp_path):
    import main
    src = open(os.path.join(HERE, "main.py")).read()
    assert '"--raw-log"' in src and "raw_log_path = args.raw_log" in src
    assert "self.rawlog.close()" in src and "self.rawlog.record(" in src


def test_windowed_residual_column(tmp_path):
    rl = RawPacketLog(str(tmp_path / "w.csv"), clock=Clock())
    p = packet(0)
    rl.record(p, p, Result(0.0, quat_z(0)), win_residual=0.42)
    p2 = packet(68)
    rl.record(p2, p2, Result(0.0, quat_z(0)))                    # not given: nan, never an error
    rl.close()
    rs = rows(str(tmp_path / "w.csv"))
    assert COLUMNS[-1] == "win_residual_deg"
    assert float(rs[0]["win_residual_deg"]) == pytest.approx(0.42) and math.isnan(float(rs[1]["win_residual_deg"]))
