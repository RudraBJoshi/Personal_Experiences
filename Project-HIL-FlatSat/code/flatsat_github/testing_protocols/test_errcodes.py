"""Tests for the TERMINUS error codes (core/errcodes.py) and everything that raises them.
No hardware: serial errors are faked, sources are stubs, clocks are injected."""
import logging
import os
import re
import sys
import time
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import errcodes as E
from core.errcodes import TerminusError
from core.spinwatch import SpinWatch
from core.serial_bridge import SerialBridge, BridgeStats, _SerialSource, _ByteSource

SerialException = type("SerialException", (OSError,), {"__module__": "serial.serialutil"})


# ── registry ──────────────────────────────────────────────────────────────────
def test_registry_is_well_formed():
    assert E.REGISTRY, "empty registry"
    for key, c in E.REGISTRY.items():
        assert key == c.code
        assert re.fullmatch(r"(DC|HW|SW)-\d{3}", c.code), c.code
        assert c.title.strip() and c.hint.strip() and len(c.hint) > 20, c.code
        assert c.category in E.CATEGORY_NAME
        assert c.exit_code == E.EXIT_CODE[c.category]


def test_each_category_has_codes_and_distinct_exit_codes():
    cats = {c.category for c in E.REGISTRY.values()}
    assert cats == {"DC", "HW", "SW"}
    assert sorted(E.EXIT_CODE.values()) == [10, 20, 30]
    assert E.EXIT_CODE == {"HW": 10, "SW": 20, "DC": 30}


def test_code_numbers_are_unique_and_registration_rejects_duplicates():
    assert len({c.code for c in E.REGISTRY.values()}) == len(E.REGISTRY)
    with pytest.raises(AssertionError):
        E._reg("DC-101", "dup", "dup hint")


def test_tables_list_every_code():
    plain = "\n".join(E.table_lines(color=False))
    colored = "\n".join(E.table_lines(color=True))
    md = E.markdown_table()
    for code in E.REGISTRY:
        assert code in plain and code in colored and code in md
    assert "\033[" not in plain and "\033[" in colored
    assert md.count("\n| ") == len(E.REGISTRY)             # header rule + one row per code


def test_module_runs_as_script():
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = subprocess.run([sys.executable, "-m", "core.errcodes"], cwd=root, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and "DC-102" in out.stdout and "HW-101" in out.stdout and "SW-401" in out.stdout


# ── classification of real pyserial messages ──────────────────────────────────
@pytest.mark.parametrize("msg, want", [
    ("could not open port 'COM4': PermissionError(13, 'A device attached to the system is not functioning.', None, 31)",
     E.LINK_DOWN),                                                       # the real one from the bench
    ("could not open port 'COM4': OSError(22, 'Element not found.', None, 1168)",
     E.LINK_DOWN),                                                       # real, Nov 20 20:04 after power-cycle
    ("could not open port 'COM9': FileNotFoundError(2, 'The system cannot find the file specified.', None, 2)",
     E.PORT_NOT_FOUND),
    ("could not open port 'COM4': PermissionError(13, 'Access is denied.', None, 5)", E.PORT_BUSY),
    ("[Errno 16] could not open port /dev/ttyUSB0: [Errno 16] Device or resource busy", E.PORT_BUSY),
    ("[Errno 2] could not open port /dev/ttyUSB9: [Errno 2] No such file or directory: '/dev/ttyUSB9'",
     E.PORT_NOT_FOUND),
    ("something nobody has seen before", E.PORT_OPEN_FAILED),
])
def test_port_errors_are_classified(msg, want):
    assert E.classify_port_error(SerialException(msg)) is want
    code, detail = E.classify_exception(SerialException(msg))
    assert code is want and msg in detail


def test_classify_exception_other_kinds():
    te = TerminusError(E.MOTOR_NOT_SPINNING, "x")
    assert E.classify_exception(te) == (E.MOTOR_NOT_SPINNING, "x")
    code, detail = E.classify_exception(FileNotFoundError("mount.json"))
    assert code is E.FILE_MISSING and "mount.json" in detail
    code, detail = E.classify_exception(ZeroDivisionError("boom"))
    assert code is E.INTERNAL_ERROR and "ZeroDivisionError" in detail and "boom" in detail


# ── exceptions ────────────────────────────────────────────────────────────────
def test_coded_exceptions_stay_compatible_with_builtins():
    t = E.MotorTimeout(E.MOTOR_NO_RESPONSE, "no reply to 'STATUS'")
    assert isinstance(t, TimeoutError) and isinstance(t, TerminusError)
    assert str(t) == "[DC-301] Motor controller is not answering: no reply to 'STATUS'"
    assert isinstance(E.MotorFault(E.MOTOR_FAULT, "ERR"), RuntimeError)
    assert isinstance(E.ArgumentError(E.BAD_ARGUMENTS, "x"), ValueError)
    assert isinstance(E.TrainingFailed(E.TRAINING_FAILED, "x"), RuntimeError)
    assert E.classify_exception(t)[0] is E.MOTOR_NO_RESPONSE


def test_motor_controller_raises_coded_errors():
    from core.motor_controller import MotorController
    m = MotorController.__new__(MotorController)
    sent = []

    class Ser:
        def __init__(self, reply): self.reply = reply
        def reset_input_buffer(self): pass
        def write(self, b): sent.append(b)
        def flush(self): pass
        def readline(self): return self.reply

    m._ser = Ser(b"")
    with pytest.raises(E.MotorTimeout) as ei:
        m._send("STATUS")
    assert ei.value.code is E.MOTOR_NO_RESPONSE and "STATUS" in ei.value.detail
    m._ser = Ser(b"ERR bad speed\n")
    with pytest.raises(E.MotorFault) as ei:
        m._send("SPIN 9999")
    assert ei.value.code is E.MOTOR_FAULT and "ERR bad speed" in ei.value.detail


# ── report / warn / describe ──────────────────────────────────────────────────
def test_report_logs_one_coded_line_plus_fix_and_returns_exit_code(caplog):
    with caplog.at_level(logging.WARNING):
        n = E.report(E.PORT_LOST, "COM4: gone", logging.getLogger("t"))
        E.warn(E.HIGH_CORRUPTION, "9%", logging.getLogger("t"))
    assert n == 30
    lines = [r.getMessage() for r in caplog.records]
    assert lines[0].startswith("[DC-202]") and "COM4: gone" in lines[0]
    assert lines[1].startswith("[DC-202] Fix:")
    assert lines[2].startswith("[HW-201]") and "Fix:" in lines[2]
    assert caplog.records[2].levelno == logging.WARNING


def test_describe_exit():
    assert "HARDWARE" in E.describe_exit(10)
    assert "SOFTWARE" in E.describe_exit(20)
    assert "DISCONNECTED" in E.describe_exit(30)
    assert E.describe_exit(0) == "" and E.describe_exit(1) == "" and E.describe_exit(2) == ""


def test_error_codes_get_category_colours():
    from core.colorlog import ColorFormatter
    f = ColorFormatter("%(message)s", use_color=True)
    out = {}
    for tag in ("DC", "HW", "SW"):
        rec = logging.LogRecord("x", logging.ERROR, __file__, 1, f"[{tag}-101] something", None, None)
        out[tag] = f.format(rec)
        assert "\033[" in out[tag] and f"[{tag}-101]" in out[tag]
    assert len({o.split("[")[0] for o in out.values()} | {out[k][:12] for k in out}) >= 2


# ── stall watchdog + port lost in the bridge ──────────────────────────────────
class _Silent(_ByteSource):
    def read(self, n):
        time.sleep(0.01)
        return b""


class _Garbage(_ByteSource):
    def read(self, n):
        time.sleep(0.01)
        return b"\x01\x02\x03\x04\x05\x06\x07\x08" * 4


def test_stall_with_no_bytes_raises_dc_201():
    b = SerialBridge(_Silent(), expected_rate_hz=15)
    t0 = time.monotonic()
    with pytest.raises(TerminusError) as ei:
        list(b.stream(stall_timeout_s=0.3))
    assert ei.value.code is E.TELEMETRY_STALLED and "no bytes at all" in ei.value.detail
    assert 0.25 < time.monotonic() - t0 < 3.0


def test_stall_with_only_garbage_says_so():
    b = SerialBridge(_Garbage(), expected_rate_hz=15)
    with pytest.raises(TerminusError) as ei:
        list(b.stream(stall_timeout_s=0.3))
    assert ei.value.code is E.TELEMETRY_STALLED and "none valid" in ei.value.detail


def test_stall_ignores_slow_consumers_and_healthy_streams():
    b = SerialBridge.from_simulator(motion="spin_z", rate_hz=50, seed=1)
    try:
        got = 0
        for _pkt in b.stream(max_packets=6, stall_timeout_s=0.4):
            got += 1
            time.sleep(0.6)            # the consumer is slower than the stall timeout: must not count
        assert got == 6
    finally:
        b.close()


def test_no_stall_timeout_means_old_behaviour():
    b = SerialBridge.from_simulator(motion="spin_z", rate_hz=50, seed=1)
    try:
        assert len(list(b.stream(max_packets=5))) == 5
    finally:
        b.close()


def test_coded_errors_pass_through_stream_without_double_logging(caplog):
    b = SerialBridge(_Silent(), expected_rate_hz=15)
    with caplog.at_level(logging.ERROR):
        with pytest.raises(TerminusError):
            list(b.stream(stall_timeout_s=0.1))
    assert "Bridge stream error" not in caplog.text


def test_serial_read_failure_becomes_port_lost():
    src = _SerialSource.__new__(_SerialSource)
    src._port = "COM4"

    class Dead:
        @property
        def in_waiting(self):
            raise SerialException("ClearCommError failed (PermissionError(13, 'The device does not recognize the command.', None, 22))")

    src._ser = Dead()
    with pytest.raises(TerminusError) as ei:
        src.read(64)
    assert ei.value.code is E.PORT_LOST and "COM4" in ei.value.detail


# ── spin watch (HW-101) ───────────────────────────────────────────────────────
class Clock:
    def __init__(self): self.t = 100.0
    def __call__(self): return self.t


def feed(w, clk, rate, seconds, hz=15):
    fired = []
    for _ in range(int(seconds * hz)):
        clk.t += 1.0 / hz
        fired.append(w.update(rate))
    return fired


def test_spinwatch_fires_once_when_plate_is_not_turning():
    clk = Clock(); w = SpinWatch(settle_s=8, window_s=4, clock=clk)
    w.command(30)
    assert not any(feed(w, clk, 0.5, 8))              # settling: never fires
    fired = feed(w, clk, 0.5, 6)
    assert sum(fired) == 1 and w.fired and w.last_median < 7.5
    assert not any(feed(w, clk, 0.5, 5))              # once only


def test_spinwatch_quiet_when_spinning_either_direction_with_noise():
    for sign in (+1, -1):
        clk = Clock(); w = SpinWatch(settle_s=8, window_s=4, clock=clk)
        w.command(30)
        out = []
        for i in range(15 * 30):
            clk.t += 1 / 15
            out.append(w.update(sign * (29 + (i % 5) - 2)))
        assert not any(out)


def test_spinwatch_inactive_without_command_and_resets_on_command():
    clk = Clock(); w = SpinWatch(settle_s=2, window_s=2, clock=clk)
    assert not any(feed(w, clk, 0.0, 10))             # never commanded
    w.command(30)
    assert any(feed(w, clk, 0.0, 6))
    w.command(30)                                     # a new command re-arms it and restarts the settle
    assert not w.fired and not any(feed(w, clk, 0.0, 1.5))
    w.command(0)                                      # stop commanded: nothing to watch
    assert not any(feed(w, clk, 0.0, 10))


def test_spinwatch_threshold_is_a_fraction_of_the_command():
    clk = Clock(); w = SpinWatch(settle_s=1, window_s=2, min_fraction=0.25, clock=clk)
    w.command(40)
    assert not any(feed(w, clk, 12.0, 6))             # 12 > 0.25*40
    clk2 = Clock(); w2 = SpinWatch(settle_s=1, window_s=2, min_fraction=0.25, clock=clk2)
    w2.command(40)
    assert any(feed(w2, clk2, 8.0, 6))                # 8 < 10


# ── main.py: pipeline checks and exit codes ───────────────────────────────────
@pytest.fixture
def stub_bridge(monkeypatch):
    """Pipelines built in tests must not leave a simulator thread running."""
    import main
    made = []

    class Stub:
        stats = BridgeStats()
        last_raw = None
        def close(self): made.append("closed")
        def stop(self): pass

    monkeypatch.setattr(main.SerialBridge, "from_simulator", classmethod(lambda cls, **k: Stub()))
    return made


def test_pipeline_check_spin_raises_hw_101():
    import main
    p = main.FlatSatPipeline.__new__(main.FlatSatPipeline)
    clk = Clock()
    p.spinwatch = SpinWatch(settle_s=1, window_s=2, clock=clk)
    p._spin_dps = 30.0
    p.spinwatch.command(30.0)
    pkt = NS(gyro_z=0.0)
    with pytest.raises(TerminusError) as ei:
        for _ in range(200):
            clk.t += 1 / 15
            p._check_spin(pkt)
    assert ei.value.code is E.MOTOR_NOT_SPINNING and "30 dps" in ei.value.detail
    p.spinwatch = None
    p._check_spin(pkt)                                  # no motor driven by the host: never raises


def test_pipeline_check_spin_uses_raw_gyro_in_dps():
    import main, math
    p = main.FlatSatPipeline.__new__(main.FlatSatPipeline)
    clk = Clock()
    p.spinwatch = SpinWatch(settle_s=1, window_s=2, clock=clk)
    p._spin_dps = 30.0
    p.spinwatch.command(30.0)
    for _ in range(300):
        clk.t += 1 / 15
        p._check_spin(NS(gyro_z=math.radians(30.0)))    # rad/s in, healthy spin: silent


def test_link_quality_warns_once(caplog):
    import main
    p = main.FlatSatPipeline.__new__(main.FlatSatPipeline)
    p._corruption_warned = False
    p.bridge = NS(stats=BridgeStats(packets_received=100, packets_corrupt=5))     # too few packets
    with caplog.at_level(logging.WARNING):
        p._check_link_quality()
        assert "[HW-201]" not in caplog.text
        p.bridge.stats = BridgeStats(packets_received=300, packets_corrupt=10)    # 3.2%: fine
        p._check_link_quality()
        assert "[HW-201]" not in caplog.text
        p.bridge.stats = BridgeStats(packets_received=300, packets_corrupt=30)    # 9%: warn
        p._check_link_quality()
        p._check_link_quality()
    assert caplog.text.count("[HW-201]") == 1


def test_missing_and_invalid_baseline_are_coded(tmp_path, stub_bridge):
    import main
    with pytest.raises(TerminusError) as ei:
        main.FlatSatPipeline(mag_check_path=str(tmp_path / "nope.json"))
    assert ei.value.code is E.BASELINE_MISSING
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(TerminusError) as ei:
        main.FlatSatPipeline(mag_check_path=str(bad))
    assert ei.value.code is E.BASELINE_INVALID
    wrong = tmp_path / "wrong.json"
    wrong.write_text('{"hello": 1}')
    with pytest.raises(TerminusError) as ei:
        main.FlatSatPipeline(mag_check_path=str(wrong))
    assert ei.value.code is E.BASELINE_INVALID


def test_motor_port_without_spin_is_bad_arguments(stub_bridge):
    import main
    with pytest.raises(E.ArgumentError) as ei:
        main.FlatSatPipeline(motor_port="COM5")
    assert ei.value.code is E.BAD_ARGUMENTS and isinstance(ei.value, ValueError)


@pytest.mark.parametrize("exc, want_code, want_exit", [
    (TerminusError(E.MOTOR_NOT_SPINNING, "d"), "[HW-101]", 10),
    (TerminusError(E.BASELINE_MISSING, "d"), "[SW-101]", 20),
    (TerminusError(E.TELEMETRY_STALLED, "d"), "[DC-201]", 30),
    (FileNotFoundError("mount.json"), "[SW-103]", 20),
    (ZeroDivisionError("boom"), "[SW-401]", 20),
])
def test_main_maps_every_category_to_its_exit_code(monkeypatch, caplog, exc, want_code, want_exit):
    import main

    def boom(*a, **k):
        raise exc

    monkeypatch.setattr(main, "FlatSatPipeline", boom)
    monkeypatch.setattr(sys, "argv", ["main.py", "--headless"])
    with caplog.at_level(logging.ERROR):
        with pytest.raises(SystemExit) as ei:
            main.main()
    assert ei.value.code == want_exit and want_code in caplog.text
    assert ("Traceback" in caplog.text or "boom" in caplog.text) if want_code == "[SW-401]" else True


def test_unexpected_error_in_run_is_reported_with_traceback(monkeypatch, caplog):
    import main

    class P:
        def __init__(self, *a, **k): pass
        def run(self): raise ZeroDivisionError("boom in run")

    monkeypatch.setattr(main, "FlatSatPipeline", P)
    monkeypatch.setattr(sys, "argv", ["main.py", "--headless"])
    with caplog.at_level(logging.ERROR):
        with pytest.raises(SystemExit) as ei:
            main.main()
    assert ei.value.code == 20
    assert "[SW-401]" in caplog.text and any(r.exc_info for r in caplog.records)


def test_end_to_end_silent_link_stops_with_dc_201_exit_30(monkeypatch, caplog):
    """Real FlatSatPipeline on a port that opens but never sends: training stalls, the run ends coded."""
    import main
    monkeypatch.setattr(main.SerialBridge, "from_port",
                        classmethod(lambda cls, port, baud=9600, rate_hz=15, mount=None:
                                    cls(_Silent(), expected_rate_hz=rate_hz, mount=mount)))
    monkeypatch.setattr(sys, "argv", ["main.py", "--port", "COM4", "--headless", "--stall-timeout", "0.4"])
    with caplog.at_level(logging.ERROR):
        with pytest.raises(SystemExit) as ei:
            main.main()
    assert ei.value.code == 30
    assert "[DC-201]" in caplog.text and "no bytes at all" in caplog.text


def test_stall_timeout_zero_disables_it(monkeypatch):
    import main
    seen = {}

    class P:
        def __init__(self, *a, **k): seen.update(k)
        def run(self): pass

    monkeypatch.setattr(main, "FlatSatPipeline", P)
    monkeypatch.setattr(sys, "argv", ["main.py", "--headless", "--stall-timeout", "0"])
    main.main()
    assert seen["stall_timeout_s"] is None
    monkeypatch.setattr(sys, "argv", ["main.py", "--headless"])
    main.main()
    assert seen["stall_timeout_s"] == 5.0


def test_simulator_never_gets_a_stall_timeout(stub_bridge):
    import main
    assert main.FlatSatPipeline(stall_timeout_s=3.0)._stall_s is None


def test_settle_waits_for_steady_spin_then_training_follows(monkeypatch):
    """Hardware + host-driven motor: discard packets for the settle time, only then train."""
    import main
    p = main.FlatSatPipeline.__new__(main.FlatSatPipeline)
    p.motor, p._port, p._settle_s, p._stall_s, p._running = object(), "COM4", 0.4, 5.0, True
    seen = []

    class B:
        def stream(self, stall_timeout_s=None):
            seen.append(stall_timeout_s)
            while True:
                time.sleep(0.05)
                yield object()

    p.bridge = B()
    t0 = time.monotonic()
    p._settle_spin()
    assert 0.35 < time.monotonic() - t0 < 2.0 and seen == [5.0]


def test_settle_is_skipped_without_hardware_or_motor():
    import main
    p = main.FlatSatPipeline.__new__(main.FlatSatPipeline)
    p._running, p._stall_s = True, None
    p.bridge = None                                   # would raise if it were touched
    for motor, port, settle in ((None, "COM4", 8.0), (object(), None, 8.0), (object(), "COM4", 0.0)):
        p.motor, p._port, p._settle_s = motor, port, settle
        p._settle_spin()


def test_run_order_is_rest_spin_settle_train(monkeypatch):
    import main
    p = main.FlatSatPipeline.__new__(main.FlatSatPipeline)
    order = []
    p._check_gyro_rest = lambda: order.append("rest")
    p._start_spin = lambda: order.append("spin")
    p._settle_spin = lambda: order.append("settle")

    def stop():
        order.append("train")
        raise RuntimeError("stop here")

    p._train = stop
    p._shutdown = lambda close_bridge=True: order.append("shutdown")
    with pytest.raises(RuntimeError):
        p.run()
    assert order == ["rest", "spin", "settle", "train", "shutdown"]
