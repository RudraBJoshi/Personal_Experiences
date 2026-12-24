"""The 'smart attacker' drift (attack mode drift_consistent): the attitude drifts but the gyro is corrected so that
gyro and attitude stay consistent.  The physics residual must stay at its clean level (the detector cannot see it by
design); plain drift must not (the contrast that proves the test is sensitive).  Plus plumbing: plan, command line,
safety gate, scorer cell name, the TERMINUS option, and a real simulator run of main.py."""
import json
import math
import os
import subprocess
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import analyze_trials as at
import index
import run_trials as rt
from core import attack_injector as ai
from core.attack_injector import AttackInjector
from core.packet import TelemetryPacket
from core.physics import PhysicsEngine, exact_step, quat_angular_distance_deg

DT = 0.0675


def true_packets(n=600, axis=(0, 0, 1), wobble=0.0, seed=1, gaps=(), noise_dps=0.06):
    """A clean spin at 30 deg/s (+ optional wobble and gyro noise) built with the project's own integrator.
    gaps = {packet index: extra seconds} makes a pause before that packet."""
    rng = np.random.default_rng(seed)
    ax = np.array(axis, float)
    ax /= np.linalg.norm(ax)
    q, ts, out = np.array([1.0, 0, 0, 0]), 1000.0, []
    gaps = dict(gaps)
    for i in range(n):
        dt = DT + rng.normal(0, 0.001) + gaps.get(i, 0.0)
        ts += dt * 1000.0                                     # packet timestamps are in milliseconds
        w = np.radians(30) * ax + np.array([wobble * math.sin(0.7 * i * DT), wobble * math.cos(0.5 * i * DT), 0.0])
        w = w + rng.normal(0, np.radians(noise_dps), 3)
        q, _ = exact_step(q, w, dt, np.zeros(3))
        out.append(TelemetryPacket(int(round(ts)), *map(float, q), *map(float, w), 11, 22, 33))
    return out


def attacked(packets, mode, rate):
    inj = AttackInjector(drift_rate_deg_s=rate)
    inj.set_mode(mode)
    return inj, [inj.process(p) for p in packets]


def residuals(packets):
    eng = PhysicsEngine()
    eng.initialize(packets[0])
    return np.array([eng.update(p).residual_deg for p in packets])


AXES = [((0, 0, 1), 0.0), ((0.3, 0.1, 0.95), 0.0), ((0.3, 0.1, 0.95), 0.02)]


# ── the point of the mode ─────────────────────────────────────────────────────
@pytest.mark.parametrize("axis,wobble", AXES)
@pytest.mark.parametrize("rate", [0.5, 2.0, 5.0])
def test_consistent_drift_leaves_the_physics_residual_at_the_clean_level(axis, wobble, rate):
    pk = true_packets(axis=axis, wobble=wobble, n=560)       # 38 s
    clean = residuals(pk)
    _, sp = attacked(pk, "drift_consistent", rate)
    r = residuals(sp)
    # For a spin about the drift axis the two residual series agree to numerical precision (measured: <4e-6 deg).
    # For a tilted spin the drift rotates the accumulated clean error vector by a second-order amount (measured:
    # <0.007 deg, about 1% of the 0.3 deg clean level and 100x below the detection scale of about 1 deg).
    tol = 1e-4 if tuple(axis) == (0, 0, 1) else 0.02
    assert np.abs(r - clean).max() < tol
    assert r.max() < 0.6                                       # the clean level (timestamp rounding), not growth


@pytest.mark.parametrize("axis,wobble", AXES)
def test_plain_drift_is_not_consistent_so_the_test_is_sensitive(axis, wobble):
    pk = true_packets(axis=axis, wobble=wobble, n=200)
    _, sp = attacked(pk, "drift", 1.0)
    assert residuals(sp).max() > 30.0                          # the gyro is zeroed: the residual runs away


def test_drift_angle_grows_at_the_set_rate():
    pk = true_packets(n=400)                                   # 27 s
    _, sp = attacked(pk, "drift_consistent", 2.0)
    for k in (60, 200, 399):
        d = quat_angular_distance_deg(np.array(sp[k].quaternion), np.array(pk[k].quaternion))
        assert d == pytest.approx(2.0 * (pk[k].timestamp_ms - pk[0].timestamp_ms) / 1000.0, abs=0.02)


def test_attitude_is_the_same_as_plain_drift_only_the_gyro_differs():
    pk = true_packets(n=200)
    _, a = attacked(pk, "drift", 2.0)
    _, b = attacked(pk, "drift_consistent", 2.0)
    for x, y in zip(a[1:], b[1:]):
        assert np.allclose(x.quaternion, y.quaternion, atol=1e-12)
    assert all(x.gyro == (0.0, 0.0, 0.0) for x in a[1:])
    assert all(y.gyro != (0.0, 0.0, 0.0) for y in b[1:])


def test_gyro_for_a_spin_about_the_drift_axis_is_omega_plus_the_drift_rate():
    pk = true_packets(n=100, noise_dps=0.0)        # exact spin about the drift axis, so the formula is exact
    _, sp = attacked(pk, "drift_consistent", 3.0)
    for p, s in zip(pk[1:], sp[1:]):
        assert s.gyro_z - p.gyro_z == pytest.approx(math.radians(3.0), abs=1e-7)
        assert s.gyro_x == pytest.approx(p.gyro_x, abs=1e-7) and s.gyro_y == pytest.approx(p.gyro_y, abs=1e-7)


def test_mag_channel_and_timestamps_are_untouched():
    pk = true_packets(n=50)
    _, sp = attacked(pk, "drift_consistent", 5.0)
    assert all((s.mag_x, s.mag_y, s.mag_z) == (11, 22, 33) and s.timestamp_ms == p.timestamp_ms
               for p, s in zip(pk, sp))


# ── edge cases ────────────────────────────────────────────────────────────────
def test_first_packet_passes_unchanged_and_is_counted_as_passed():
    pk = true_packets(n=5)
    inj, sp = attacked(pk, "drift_consistent", 5.0)
    assert sp[0] is pk[0]
    assert inj.stats.packets_passed == 1 and inj.stats.packets_spoofed == 4


def test_zero_rate_changes_nothing():
    pk = true_packets(n=100)
    _, sp = attacked(pk, "drift_consistent", 0.0)
    for p, s in zip(pk, sp):
        assert np.allclose(s.quaternion, p.quaternion, atol=1e-12) and np.allclose(s.gyro, p.gyro, atol=1e-12)


def test_a_gap_adds_no_drift_step_and_no_gyro_jump():
    pk = true_packets(n=120, gaps={60: 0.8})                 # 0.8 s pause before packet 60 (> 0.5 s)
    _, sp = attacked(pk, "drift_consistent", 5.0)
    d = [quat_angular_distance_deg(np.array(s.quaternion), np.array(p.quaternion)) for p, s in zip(pk, sp)]
    assert d[60] == pytest.approx(d[59], abs=1e-6)            # no drift added across the gap
    assert sp[60].gyro == pk[60].gyro                         # gyro passed through on that packet
    assert d[61] > d[60]                                      # and the drift resumes right after


def test_a_repeated_timestamp_adds_no_drift():
    pk = true_packets(n=30)
    pk[10] = TelemetryPacket(pk[9].timestamp_ms, *pk[10].quaternion, *pk[10].gyro, 11, 22, 33)
    _, sp = attacked(pk, "drift_consistent", 5.0)
    assert np.allclose(sp[10].gyro, pk[10].gyro)


def test_switching_mode_resets_the_state():
    pk = true_packets(n=40)
    inj = AttackInjector(drift_rate_deg_s=5.0)
    inj.set_mode("drift_consistent")
    [inj.process(p) for p in pk[:20]]
    inj.set_mode("drift_consistent")
    assert inj._prev_true_q is None and inj._last_drift_ts is None
    first = inj.process(pk[20])
    assert first is pk[20]                                    # a fresh start passes the first packet through


def test_rotation_vector_helpers_round_trip():
    rng = np.random.default_rng(3)
    for _ in range(200):
        v = rng.normal(size=3)
        v = v / np.linalg.norm(v) * rng.uniform(0.0, 3.1)
        assert np.allclose(ai._rotvec_from_quat(ai._quat_from_rotvec(v)), v, atol=1e-9)
    assert np.allclose(ai._rotvec_from_quat(np.array([-1.0, 0, 0, 0])), 0.0)   # q and -q: same (zero) rotation
    assert np.allclose(ai._rotvec_from_quat(ai._quat_from_rotvec(np.zeros(3))), 0.0)


# ── plumbing ──────────────────────────────────────────────────────────────────
def test_default_plan_is_unchanged_and_the_new_cells_are_opt_in():
    base = rt.build_plan(2, [1.0, 2.0, 5.0], [45, 90, 178], seed=7)
    assert not any("cdrift" in t["cell"] for t in base) and len(base) == 16
    again = rt.build_plan(2, [1.0, 2.0, 5.0], [45, 90, 178], seed=7, consistent_drift_rates=None)
    assert base == again


def test_plan_with_consistent_drift_cells():
    p = rt.build_plan(2, [1.0], [45], seed=3, consistent_drift_rates=[0.5, 2.0])
    cells = sorted(t["cell"] for t in p)
    assert cells.count("cdrift_0.5dps") == 2 and cells.count("cdrift_2dps") == 2
    assert {t["mode"] for t in p if t["cell"].startswith("cdrift")} == {"drift_consistent"}


def test_cdrift_only_plan_has_only_those_cells_and_no_controls():
    p = rt.build_plan(3, [1.0], [45], seed=3, consistent_drift_rates=[0.25, 1.0, 5.0], cdrift_only=True)
    assert len(p) == 9 and {t["cell"] for t in p} == {"cdrift_0.25dps", "cdrift_1dps", "cdrift_5dps"}
    assert rt.build_plan(3, [1.0], [45], seed=3, cdrift_only=True) == []


def test_trial_command_and_safety_gate():
    p = rt.build_plan(1, [1.0], [45], seed=3, consistent_drift_rates=[0.5], cdrift_only=True)
    class A:
        simulate = False; src_approved = False; tel_port = "COM3"; motor_port = "COM10"; baud = 9600
        rate = 15; spin = 30.0; mag_settle = 8.0; mag_autocal = 15.0; baseline = "baseline.json"; control_s = 30.0
    a = A()
    assert "SRC" in rt.check_permissions(a, p)               # an attack trial: needs the SRC flag like the others
    a.src_approved = True
    assert rt.check_permissions(a, p) is None
    cmd = rt.trial_command(a, p[0], "out")
    assert cmd[cmd.index("--attack") + 1] == "drift_consistent" and cmd[cmd.index("--drift-rate") + 1] == "0.5"


def test_scorer_names_the_cell_and_reads_the_rate():
    assert at.cell_key({"mode": "drift_consistent", "param": 0.25}) == "cdrift_0.25dps"
    assert at.cell_key({"mode": "drift", "param": 2.0}) == "drift_2dps"
    assert rt.cell_name("drift_consistent", 5.0) == "cdrift_5dps"


def test_terminus_option_j_builds_the_right_command():
    asked = []

    class T:
        cfg = index.Config()
        def say(self, *a, **k): pass
        def ask(self, prompt): asked.append(prompt); return "3"
    index.unfinished_batch = lambda *a, **k: None            # no unfinished batch lookup in this test
    cmd = index._trials_cdrift(T())
    s = " ".join(cmd)
    assert "run_trials.py" in s and "--cdrift-only" in s and "--src-approved" in s
    assert cmd[cmd.index("--per-cell") + 1] == "3" and cmd[cmd.index("--attack-s") + 1] == "45"
    rates = cmd[cmd.index("--consistent-drift-rates") + 1:cmd.index("--cdrift-only")]
    assert rates == ["0.25", "0.5", "1", "2", "5"]
    assert any(a.key == "j" for a in index.ACTIONS)


# ── end to end: the real main.py on the simulator ─────────────────────────────
def _run_main(tmp_path, mode):
    raw, meta = tmp_path / f"{mode}_raw.csv", tmp_path / f"{mode}_meta.json"
    r = subprocess.run([sys.executable, os.path.join(HERE, "main.py"), "--headless", "--no-color", "--rate", "15",
                        "--attack", mode, "--drift-rate", "5", "--attack-delay", "4", "--duration", "9",
                        "--raw-log", str(raw), "--trial-meta", str(meta)],
                       cwd=HERE, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-800:] + r.stderr[-800:]
    import csv
    rows = list(csv.DictReader(open(raw)))
    return json.load(open(meta)), rows


def _stats(rows):
    inj = [r for r in rows if r["injected"] == "1"]
    pre = [r for r in rows if r["injected"] == "0"]
    return (inj, max(abs(float(r["residual_deg"])) for r in rows),
            np.mean([float(r["gyro_dps"]) for r in inj]) - np.mean([float(r["gyro_dps"]) for r in pre[-30:]]))


def test_main_runs_the_mode_end_to_end_and_adds_no_residual_over_a_clean_run(tmp_path):
    m, rows = _run_main(tmp_path, "drift_consistent")
    _, clean_rows = _run_main(tmp_path, "none")
    assert m["attack_mode"] == "drift_consistent" and m["attack_params"]["drift_rate_deg_s"] == 5.0
    inj, peak, dgyro = _stats(rows)
    assert len(inj) > 40                                      # packets were really spoofed
    clean_peak = max(abs(float(r["residual_deg"])) for r in clean_rows)   # the simulator's own baseline drift
    assert peak == pytest.approx(clean_peak, abs=0.1)         # the attack adds nothing to the residual
    assert dgyro == pytest.approx(5.0, abs=1.5)               # the reported gyro carries the drift rate (+5 deg/s)


def test_main_with_plain_drift_for_contrast_shows_a_large_residual(tmp_path):
    m, rows = _run_main(tmp_path, "drift")
    inj, peak, _ = _stats(rows)
    assert peak > 20.0
