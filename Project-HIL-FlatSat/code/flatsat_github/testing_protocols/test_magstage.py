"""Tests for core/magstage.py and its wiring in main.py (synthetic, no hardware)."""
import json, math, os, sys
import numpy as np
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.magstage import MagCheckStage

OY, H, DT, RATE = -60.0, 300.0, 1 / 14.8, 30.0
BASE = {"virtual_z": {"oy": OY, "h": H, "sense": 1},
        "mag_check": {"window": 45, "min_rate_dps": 10.0, "dt": DT, "cutoff_deg": 25.0},
        "cusum": None}


class Clock:
    def __init__(self): self.t = 0.0
    def __call__(self): return self.t


def make(base=BASE, settle=8.0):
    c = Clock()
    return MagCheckStage(base, settle_s=settle, clock=c), c


def feed(st, clk, secs, gyro_fn=lambda t: RATE, seed=0, t0=0.0):
    """Plate really turns at RATE; gyro_fn(t) is what the (possibly spoofed) gyro reports."""
    rng = np.random.default_rng(seed)
    out, t = [], t0
    while t < t0 + secs:
        y = OY + H * math.sin(math.radians(RATE * t)) + rng.normal(0, 3)
        out.append(st.update(y, gyro_fn(t) + rng.normal(0, 1.2), t))
        t += DT
        clk.t += DT
    return out


def test_unarmed_without_command():
    st, clk = make()
    assert all(not r.armed and r.residual_deg is None for r in feed(st, clk, 10))


def test_not_armed_during_settle_then_armed():
    st, clk = make(settle=8.0)
    st.command(RATE)
    early = feed(st, clk, 7.0)
    assert all(not r.armed for r in early)
    late = feed(st, clk, 20.0, t0=7.0)
    assert late[-1].armed and late[-1].residual_deg is not None


def test_clean_run_no_alarm():
    st, clk = make(settle=4.0)
    st.command(RATE)
    res = feed(st, clk, 60.0)
    armed = [r for r in res if r.residual_deg is not None]
    assert len(armed) > 500
    assert not any(r.alarm for r in armed[45:])        # allow the start-up window


def test_freeze_attack_alarms():
    st, clk = make(settle=4.0)
    st.command(RATE)
    feed(st, clk, 30.0)
    res = feed(st, clk, 10.0, gyro_fn=lambda t: 0.0, t0=30.0)   # gyro frozen, plate still turns
    assert any(r.alarm for r in res)


def test_drift_attack_alarms():
    st, clk = make(settle=4.0)
    st.command(RATE)
    feed(st, clk, 30.0)
    res = feed(st, clk, 15.0, gyro_fn=lambda t: RATE + 10.0, t0=30.0)
    assert any(r.alarm for r in res)


def test_stop_command_disarms():
    st, clk = make(settle=2.0)
    st.command(RATE)
    feed(st, clk, 10.0)
    st.command(0.0)
    assert all(not r.armed for r in feed(st, clk, 5.0, t0=10.0))


def test_cusum_mode_used_when_baseline_has_it():
    b = dict(BASE, cusum={"k": 3.0, "threshold": 40.0})
    st, clk = make(b, settle=4.0)
    st.command(RATE)
    feed(st, clk, 30.0)
    res = feed(st, clk, 15.0, gyro_fn=lambda t: RATE + 10.0, t0=30.0)
    assert any(r.alarm for r in res) and max(r.cusum for r in res) > 40.0


def test_time_gap_does_not_corrupt_angle():
    st, clk = make(settle=0.0)
    st.command(RATE)
    feed(st, clk, 5.0)
    a0 = st._angle
    st.update(OY, RATE, 500.0)           # 495 s clock jump: ignored
    assert st._angle == a0


def test_from_json(tmp_path):
    p = tmp_path / "b.json"
    p.write_text(json.dumps(BASE))
    assert MagCheckStage.from_json(str(p)).vz.h == H


# ── main.py wiring ───────────────────────────────────────────────────────────
def test_pipeline_default_has_no_mag_stage():
    import main
    p = main.FlatSatPipeline()
    try:
        assert p.magstage is None and p.motor is None
        assert p._mag_check(None, None) is None
    finally:
        p.bridge.close()       # stop the simulator thread so it cannot leak into other tests


def test_pipeline_motor_port_requires_spin():
    import main
    # raises before any motor/port is opened; the simulator bridge is built first, so close it
    created = []
    orig = main.SerialBridge.from_simulator
    def spy(*a, **k):
        b = orig(*a, **k); created.append(b); return b
    main.SerialBridge.from_simulator = spy
    try:
        with pytest.raises(ValueError):
            main.FlatSatPipeline(motor_port="COM5")
    finally:
        main.SerialBridge.from_simulator = orig
        for b in created:
            b.close()


def test_pipeline_mag_check_uses_raw_mag_and_attacked_gyro(tmp_path):
    import main
    from types import SimpleNamespace as NS
    bp = tmp_path / "b.json"
    bp.write_text(json.dumps(BASE))
    p = main.FlatSatPipeline(mag_check_path=str(bp), spin_dps=RATE, mag_settle_s=0.0)
    p._start_spin()
    p.bridge.last_raw = NS(mag_y=int(OY))                   # raw channel
    pkt = NS(gyro_z=math.radians(RATE), timestamp_ms=1000)  # attacked/body gyro
    raw = NS(mag_y=999999)                                  # mounted packet: must NOT be used
    try:
        r = p._mag_check(raw, pkt)
        assert r is not None and r.armed
        assert p.magstage._angle == 0.0                      # first sample sets time only
        p._mag_check(raw, NS(gyro_z=math.radians(RATE), timestamp_ms=1200))
        assert abs(p.magstage._angle - RATE * 0.2) < 1e-6
    finally:
        p.bridge.close()


def test_bridge_keeps_raw_packet_before_mount():
    from core.serial_bridge import SerialBridge
    from core.mount import MountCorrection
    from core.packet import TelemetryPacket
    import inspect
    sig = inspect.signature(TelemetryPacket)
    kw = {n: 0 for n in sig.parameters}
    pkt = TelemetryPacket(**{**kw, "mag_y": 123})
    b = SerialBridge.from_simulator(motion="spin_z", rate_hz=15, seed=1)
    out = b._finish(pkt)
    assert b.last_raw is pkt and b.last_raw.mag_y == 123
    b.close()


def test_plain_cutoff_warns_about_false_alarms(caplog):
    import logging
    with caplog.at_level(logging.WARNING):
        MagCheckStage(BASE)
    assert any("plain cutoff" in m for m in caplog.messages)


def test_run_starts_spin_before_training(tmp_path):
    import main
    p = main.FlatSatPipeline()
    order = []
    p._start_spin = lambda: order.append("spin")
    def fake_train():
        order.append("train")
        raise RuntimeError("stop")        # abort run() right after training is reached
    p._train = fake_train
    try:
        with pytest.raises(RuntimeError):
            p.run()
    finally:
        p.bridge.close()
    assert order == ["spin", "train"]


def test_mag_log_written(tmp_path):
    import main
    from types import SimpleNamespace as NS
    bp = tmp_path / "b.json"; bp.write_text(json.dumps(BASE))
    lp = tmp_path / "log.csv"
    p = main.FlatSatPipeline(mag_check_path=str(bp), spin_dps=RATE, mag_settle_s=0.0, mag_log_path=str(lp))
    try:
        p._start_spin()
        p.bridge.last_raw = NS(mag_x=1, mag_y=int(OY), mag_z=3)
        for k in range(3):
            p._mag_check(None, NS(gyro_z=math.radians(RATE), timestamp_ms=1000 + 67 * k))
    finally:
        p._maglog.close()
        p.bridge.close()
    rows = lp.read_text().strip().splitlines()
    assert rows[0].startswith("t_ms,raw_mag_x") and len(rows) == 4
    assert rows[1].split(",")[2] == str(int(OY))


class _FakeMotor:
    def __init__(self): self.calls = []
    def spin(self, d): self.calls.append(("spin", d))
    def stop(self): self.calls.append(("stop",))
    def close(self): self.calls.append(("close",))


def test_ctrl_c_during_training_stops_motor():
    import main
    p = main.FlatSatPipeline()
    p.motor, p._spin_dps = _FakeMotor(), 30.0
    m = p.motor
    def boom():
        raise KeyboardInterrupt
    p._train = boom
    p.run()                                   # must return, not raise
    assert m.calls == [("spin", 30.0), ("stop",), ("close",)]
    assert p.motor is None


def test_error_during_training_stops_motor_and_raises():
    import main
    p = main.FlatSatPipeline()
    p.motor, p._spin_dps = _FakeMotor(), 30.0
    m = p.motor
    def boom():
        raise RuntimeError("x")
    p._train = boom
    with pytest.raises(RuntimeError):
        p.run()
    assert ("stop",) in m.calls and ("close",) in m.calls


def test_stop_failure_does_not_prevent_close():
    import main
    p = main.FlatSatPipeline()
    m = _FakeMotor()
    def bad_stop(): raise IOError("serial gone")
    m.stop = bad_stop
    p.motor = m
    try:
        p._shutdown(close_bridge=False)
    finally:
        p.bridge.close()
    assert ("close",) in m.calls


# ── self-calibration (the live Y offset/amplitude differ from the baseline file) ─────────────────
def test_autocal_fixes_shifted_field_and_stays_quiet():
    shifted = dict(BASE, mag_check=dict(BASE["mag_check"], autocal_s=15.0))
    st, clk = make(shifted, settle=2.0)
    st.command(RATE)
    # real field: offset +25 (baseline says -60), amplitude 340 (baseline says 300)
    rng = np.random.default_rng(1)
    out, t = [], 0.0
    while t < 70.0:
        y = 25.0 + 340.0 * math.sin(math.radians(RATE * t)) + rng.normal(0, 3)
        out.append(st.update(y, RATE + rng.normal(0, 1.2), t))
        t += DT; clk.t += DT
    assert st.calibrated and abs(st.vz.oy - 25) < 10 and abs(st.vz.h - 340) < 12
    late = [r for r in out if r.residual_deg is not None]
    assert len(late) > 400 and not any(r.alarm for r in late[45:])


def test_without_autocal_shifted_field_false_alarms():
    st, clk = make(BASE, settle=2.0)          # no autocal: baseline values used as is
    st.command(RATE)
    rng = np.random.default_rng(1)
    out, t = [], 0.0
    while t < 60.0:
        y = 25.0 + 340.0 * math.sin(math.radians(RATE * t)) + rng.normal(0, 3)
        out.append(st.update(y, RATE + rng.normal(0, 1.2), t)); t += DT; clk.t += DT
    assert any(r.alarm for r in out)           # documents why autocal exists


def test_autocal_no_residual_until_calibrated_and_resets_on_command():
    b = dict(BASE, mag_check=dict(BASE["mag_check"], autocal_s=15.0))
    st, clk = make(b, settle=1.0)
    st.command(RATE)
    res = feed(st, clk, 10.0)
    assert not st.calibrated and all(r.residual_deg is None for r in res)
    feed(st, clk, 30.0, t0=10.0)
    assert st.calibrated
    st.command(RATE)                           # a new spin must recalibrate
    assert not st.calibrated and st.vz.oy == OY and st.vz.h == H


def test_autocal_rejects_nonsense_amplitude():
    b = dict(BASE, mag_check=dict(BASE["mag_check"], autocal_s=5.0))
    st, clk = make(b, settle=0.0)
    st.command(RATE)
    t = 0.0
    while t < 20.0:                            # sensor flat: no swing, H ~ 0
        st.update(5.0, RATE, t); t += DT; clk.t += DT
    assert not st.calibrated


def test_freeze_still_detected_after_autocal():
    b = dict(BASE, mag_check=dict(BASE["mag_check"], autocal_s=15.0, cutoff_deg=25.0))
    st, clk = make(b, settle=2.0)
    st.command(RATE)
    rng = np.random.default_rng(2)
    t, hit = 0.0, False
    while t < 70.0:
        y = 25.0 + 340.0 * math.sin(math.radians(RATE * t)) + rng.normal(0, 3)
        g = RATE if t < 45.0 else 0.0
        r = st.update(y, g + rng.normal(0, 1.2), t)
        hit = hit or (t >= 45.0 and r.alarm)
        t += DT; clk.t += DT
    assert hit


def test_port_open_failure_is_coded_and_exits_30(monkeypatch, caplog):
    """COM4 error 31 (Bluetooth link down) -> one coded line [DC-102] with its fix, exit code 30, no traceback."""
    import logging
    import main

    # pyserial is not needed to test this: only the exception's module name matters
    SerialException = type("SerialException", (OSError,), {"__module__": "serial.serialutil"})

    def boom(*a, **k):
        raise SerialException("could not open port 'COM4': PermissionError(13, 'A device attached to the "
                              "system is not functioning.', None, 31)")

    monkeypatch.setattr(main, "FlatSatPipeline", boom)
    monkeypatch.setattr(sys, "argv", ["main.py", "--port", "COM4", "--headless"])
    with caplog.at_level(logging.ERROR):
        with pytest.raises(SystemExit) as ei:
            main.main()
    assert ei.value.code == 30
    assert "[DC-102]" in caplog.text and "COM4" in caplog.text and "Fix:" in caplog.text
    assert "Traceback" not in caplog.text
