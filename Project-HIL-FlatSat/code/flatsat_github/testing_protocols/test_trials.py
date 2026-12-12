"""Tests for the batch trial tools: run_trials.py (plan, safety gate, command line), analyze_trials.py (scoring)
and the main.py trial controls (--attack-delay / --duration / --trial-meta)."""
import csv
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import analyze_trials as at
import run_trials as rt


# ── run_trials ────────────────────────────────────────────────────────────────
def test_plan_has_every_cell_and_is_reproducible():
    a = rt.build_plan(3, [1.0, 2.0, 5.0], [45, 90, 178], seed=7)
    b = rt.build_plan(3, [1.0, 2.0, 5.0], [45, 90, 178], seed=7)
    assert a == b
    cells = {t["cell"] for t in a}
    assert cells == {"control", "freeze", "drift_1dps", "drift_2dps", "drift_5dps",
                     "replay_w45", "replay_w90", "replay_w178"}
    assert len(a) == 3 * 8
    assert [t["id"] for t in a] == list(range(1, len(a) + 1))
    assert all(20.0 <= t["pre_s"] <= 40.0 for t in a)
    assert all(t["status"] == "pending" for t in a)


def test_plan_order_is_shuffled_and_seed_dependent():
    a = rt.build_plan(3, [1.0], [45], seed=1)
    b = rt.build_plan(3, [1.0], [45], seed=2)
    assert [t["cell"] for t in a] != [t["cell"] for t in b]
    assert [t["cell"] for t in a] != sorted(t["cell"] for t in a)


def test_control_only_plan_has_no_attacks():
    p = rt.build_plan(4, [1.0], [45], seed=1, control_only=True)
    assert len(p) == 4 and all(t["mode"] == "none" for t in p)


class _A:
    simulate = False
    src_approved = False
    tel_port = "COM3"
    motor_port = "COM5"
    baud = 9600
    rate = 15
    spin = 30.0
    mag_settle = 8.0
    mag_autocal = 15.0
    baseline = "baseline.json"
    control_s = 30.0


def test_attack_trials_on_hardware_need_src_approval():
    plan = rt.build_plan(1, [1.0], [45], seed=1)
    a = _A()
    assert "SRC" in rt.check_permissions(a, plan)
    a.src_approved = True
    assert rt.check_permissions(a, plan) is None


def test_controls_and_simulation_do_not_need_approval():
    ctrl = rt.build_plan(2, [1.0], [45], seed=1, control_only=True)
    assert rt.check_permissions(_A(), ctrl) is None
    sim = _A(); sim.simulate = True; sim.tel_port = sim.motor_port = None
    assert rt.check_permissions(sim, rt.build_plan(1, [1.0], [45], seed=1)) is None


def test_hardware_needs_both_ports():
    a = _A(); a.motor_port = None
    assert "--motor-port" in rt.check_permissions(a, rt.build_plan(1, [1.0], [45], seed=1, control_only=True))


def test_trial_command_flags(tmp_path):
    a = _A(); a.src_approved = True
    t = {"id": 1, "cell": "drift_2dps", "mode": "drift", "param": 2.0, "pre_s": 25.0, "attack_s": 30.0, "dir": "trial_001_drift_2dps"}
    cmd = rt.trial_command(a, t, str(tmp_path))
    j = " ".join(cmd)
    for frag in ("--attack drift", "--attack-delay 25.0", "--drift-rate 2.0", "--duration 55.0", "--spin 30.0",
                 "--port COM3", "--motor-port COM5", "--raw-log", "--trial-meta", "--mag-log"):
        assert frag in j
    t2 = {"id": 2, "cell": "replay_w178", "mode": "replay", "param": 178, "pre_s": 20.0, "attack_s": 30.0, "dir": "x"}
    assert "--replay-window 178" in " ".join(rt.trial_command(a, t2, str(tmp_path)))
    t3 = {"id": 3, "cell": "control", "mode": "none", "param": None, "pre_s": 20.0, "attack_s": 0.0, "dir": "y"}
    c3 = " ".join(rt.trial_command(a, t3, str(tmp_path)))
    assert "--attack" not in c3 and "--duration 50.0" in c3


def test_simulated_command_has_no_hardware_flags(tmp_path):
    a = _A(); a.simulate = True
    t = {"id": 1, "cell": "freeze", "mode": "freeze", "param": None, "pre_s": 5.0, "attack_s": 5.0, "dir": "t"}
    j = " ".join(rt.trial_command(a, t, str(tmp_path)))
    assert "--port" not in j and "--motor-port" not in j and "--attack freeze" in j


def test_runner_blocks_attack_batch_without_approval(tmp_path, capsys):
    code = rt.main(["--tel-port", "COM3", "--motor-port", "COM5", "--per-cell", "1", "--out", str(tmp_path / "o")])
    assert code == 20
    assert "SRC" in capsys.readouterr().out


# ── analyze_trials ────────────────────────────────────────────────────────────
def _write_trial(d, mode, onset_ms, alert_from_ms=None, mag_alarm_from_ms=None, false_alert_ms=None,
                 param=None, n=400, dt=66, effect_lag_ms=0):
    os.makedirs(d, exist_ok=True)
    cols = ["t_ms", "alert", "injected"]
    with open(os.path.join(d, "raw.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(cols)
        for i in range(n):
            t = i * dt
            inj = 1 if (mode != "none" and t >= onset_ms + effect_lag_ms) else 0
            al = 0
            if alert_from_ms is not None and t >= alert_from_ms:
                al = 1
            if false_alert_ms is not None and t == false_alert_ms:
                al = 1
            w.writerow([t, al, inj])
    with open(os.path.join(d, "mag.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["t_ms", "alarm"])
        for i in range(n):
            t = i * dt
            w.writerow([t, 1 if (mag_alarm_from_ms is not None and t >= mag_alarm_from_ms) else 0])
    meta = {"attack_mode": mode, "onset_ms": onset_ms,
            "attack_params": {"drift_rate_deg_s": param if mode == "drift" else None,
                              "replay_window": param if mode == "replay" else None}}
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"))


def test_delay_is_measured_from_first_attacked_packet(tmp_path):
    # replay: effect starts 1 s after the planned onset; alert 330 ms after the effect starts
    d = tmp_path / "trial_001_replay_w45"
    _write_trial(str(d), "replay", 10_000, alert_from_ms=11_330 + 3, param=45, n=300, effect_lag_ms=1_000)
    r = at.score_trial(str(d))
    assert r["effect_ms"] is not None and r["effect_ms"] >= 11_000
    assert r["phys_false_alarm_packets"] == 0
    assert 0 <= r["phys_delay_ms"] <= 400


def test_alert_before_effect_is_a_false_alarm_not_a_detection(tmp_path):
    d = tmp_path / "trial_002_freeze"
    _write_trial(str(d), "freeze", 10_000, false_alert_ms=5_016, n=300)
    r = at.score_trial(str(d))
    assert r["phys_false_alarm_packets"] == 1
    assert r["phys_delay_ms"] is None        # the only alert was before the attack


def test_missed_attack_has_no_delay(tmp_path):
    d = tmp_path / "trial_003_drift_1dps"
    _write_trial(str(d), "drift", 10_000, param=1.0, n=300)
    r = at.score_trial(str(d))
    assert r["phys_delay_ms"] is None and r["mag_delay_ms"] is None and r["any_delay_ms"] is None


def test_mag_alarm_counts_in_combined(tmp_path):
    d = tmp_path / "trial_004_drift_1dps"
    _write_trial(str(d), "drift", 10_000, mag_alarm_from_ms=15_000, param=1.0, n=400)
    r = at.score_trial(str(d))
    assert r["phys_delay_ms"] is None and r["mag_delay_ms"] is not None and r["any_delay_ms"] == r["mag_delay_ms"]


def test_control_run_false_alarm_rate(tmp_path):
    for i in range(3):
        _write_trial(str(tmp_path / f"trial_00{i}_control"), "none", None,
                     false_alert_ms=1_980 if i == 0 else None, n=900)
    res = at.load_all(str(tmp_path))
    s = {x["cell"]: x for x in at.summarize(res)}["control"]
    assert s["n"] == 3 and s["runs_with_phys_alert"] == 1
    assert s["clean_min"] == pytest.approx(3 * 59.4 / 60, abs=0.05)


def test_summary_rates_and_wilson(tmp_path):
    for i in range(4):
        _write_trial(str(tmp_path / f"trial_{i:03d}_freeze"), "freeze", 10_000,
                     alert_from_ms=10_100 if i < 3 else None, n=300)
    s = {x["cell"]: x for x in at.summarize(at.load_all(str(tmp_path)))}["freeze"]
    assert s["phys_detected"] == 3 and s["n"] == 4 and s["phys_rate"] == 0.75
    lo, hi = s["phys_ci95"]
    assert 0.3 < lo < 0.75 < hi < 1.0
    assert at.fmt_table(at.summarize(at.load_all(str(tmp_path))))


def test_wilson_edges():
    assert at.wilson(0, 0)[0] != at.wilson(0, 0)[0]          # nan
    lo, hi = at.wilson(10, 10)
    assert hi == 1.0 and 0.6 < lo < 0.8
    assert at.wilson(0, 10)[0] == 0.0


def test_percentile():
    assert at.percentile([1, 2, 3, 4], 0.5) == 2.5
    assert at.percentile([5], 0.9) == 5
    assert at.percentile([], 0.5) != at.percentile([], 0.5)


# ── main.py trial controls (simulator, realtime) ──────────────────────────────
def test_main_trial_controls_write_meta_and_stop(tmp_path):
    raw, meta = tmp_path / "raw.csv", tmp_path / "meta.json"
    r = subprocess.run([sys.executable, os.path.join(HERE, "main.py"), "--headless", "--no-color", "--rate", "15",
                        "--attack", "drift", "--drift-rate", "5", "--attack-delay", "4", "--duration", "8",
                        "--raw-log", str(raw), "--trial-meta", str(meta)],
                       cwd=HERE, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-800:] + r.stderr[-800:]
    m = json.load(open(meta))
    assert m["attack_mode"] == "drift" and m["attack_params"]["drift_rate_deg_s"] == 5.0
    assert m["attack_delay_s"] == 4.0 and m["run_seconds"] == 8.0
    assert 3900 <= m["onset_ms"] <= 4300
    assert 7800 <= m["last_ms"] - m["first_ms"] <= 8300
    res = at.score_trial(str(tmp_path))
    assert res is not None and res["mode"] == "drift" and res["phys_false_alarm_packets"] == 0
