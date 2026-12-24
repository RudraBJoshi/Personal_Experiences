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


# ── battery swap points ───────────────────────────────────────────────────────
def test_swap_due_rules():
    assert not rt.swap_due(10_000, 0, 5)          # off
    assert not rt.swap_due(10_000, 30, 0)         # nothing left to run
    assert not rt.swap_due(29 * 60, 30, 5)        # not yet
    assert rt.swap_due(30 * 60, 30, 5)            # exactly on time
    assert rt.swap_due(45 * 60, 30, 1)


def test_swap_pause_enter_continues_q_and_eof_stop(monkeypatch, capsys):
    monkeypatch.setattr(rt, "ask", lambda prompt: "")
    assert rt.swap_pause(20, 80, 60.0, "o") is True
    out = capsys.readouterr().out
    assert "BATTERY SWAP POINT" in out and "20 of 80" in out and "8.5 V" in out and "double-blink" in out
    for ans in ("q", " Q ", "stop"):
        monkeypatch.setattr(rt, "ask", lambda prompt, a=ans: a)
        assert rt.swap_pause(1, 2, 1.0, "o") is False

    def eof(prompt):
        raise EOFError
    monkeypatch.setattr(rt, "ask", eof)
    assert rt.swap_pause(1, 2, 1.0, "o") is False       # unattended: never carry on without a swap


class _Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(s)


def _fake_batch(monkeypatch, trial_minutes=5.0):
    clock = _Clock()
    ran = []

    def fake_run_one(args, t, out_dir, log=print):
        ran.append(t["id"])
        clock.now += trial_minutes * 60
        return 0
    monkeypatch.setattr(rt, "run_one", fake_run_one)
    monkeypatch.setattr(rt.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(rt.time, "sleep", clock.sleep)
    return clock, ran


_BATCH = ["--tel-port", "COM3", "--motor-port", "COM5", "--control-only", "--per-cell", "4", "--cooldown", "0"]


def test_batch_pauses_once_at_the_swap_point_then_finishes(tmp_path, monkeypatch, capsys):
    clock, ran = _fake_batch(monkeypatch)
    asked = []
    monkeypatch.setattr(rt, "ask", lambda prompt: asked.append(prompt) or "")
    code = rt.main(_BATCH + ["--swap-min", "10", "--swap-settle", "7", "--out", str(tmp_path / "o")])
    assert code == 0 and ran == [1, 2, 3, 4]
    assert len(asked) == 1                               # after trial 2; after trial 4 nothing is left
    assert 7.0 in clock.sleeps                           # settle wait after the swap
    out = capsys.readouterr().out
    assert "BATTERY SWAP POINT" in out and "2 of 4" in out and "Done." in out


def test_batch_stops_at_swap_point_and_resumes(tmp_path, monkeypatch, capsys):
    clock, ran = _fake_batch(monkeypatch)
    monkeypatch.setattr(rt, "ask", lambda prompt: "q")
    out_dir = str(tmp_path / "o")
    assert rt.main(_BATCH + ["--swap-min", "10", "--out", out_dir]) == 0
    assert ran == [1, 2]
    plan = json.load(open(os.path.join(out_dir, "plan.json")))
    assert [t["status"] for t in plan["trials"]] == ["done", "done", "pending", "pending"]
    out = capsys.readouterr().out
    assert "Stopped at a battery swap point" in out and "--resume" in out and "Done." not in out
    monkeypatch.setattr(rt, "ask", lambda prompt: "")
    assert rt.main(_BATCH + ["--swap-min", "10", "--resume", out_dir]) == 0
    assert ran == [1, 2, 3, 4]                           # only the unfinished ones were run again


def test_no_swap_points_by_default(tmp_path, monkeypatch):
    clock, ran = _fake_batch(monkeypatch, trial_minutes=60.0)

    def boom(prompt):
        raise AssertionError("asked for a battery swap although --swap-min is 0")
    monkeypatch.setattr(rt, "ask", boom)
    assert rt.main(_BATCH + ["--out", str(tmp_path / "o")]) == 0 and ran == [1, 2, 3, 4]


def test_header_announces_swap_points(tmp_path, monkeypatch, capsys):
    _fake_batch(monkeypatch)
    monkeypatch.setattr(rt, "ask", lambda prompt: "")
    rt.main(_BATCH + ["--swap-min", "30", "--out", str(tmp_path / "o")])
    assert "Battery swap points: about every 30 min" in capsys.readouterr().out


# ── save / interrupt / resume ─────────────────────────────────────────────────
def _plan(out_dir):
    return json.load(open(os.path.join(out_dir, "plan.json")))


def _statuses(out_dir):
    return [t["status"] for t in _plan(out_dir)["trials"]]


def _fake_runner(monkeypatch, script):
    """run_one stand-in: writes raw.csv/meta.json into the trial folder like main.py does, then does what
    script[trial id] says: an exit code (int) or an exception."""
    calls, seen_status = [], {}

    def fake_run_one(args, t, out_dir, log=print):
        d = os.path.join(out_dir, t["dir"])
        os.makedirs(d, exist_ok=True)
        seen_status[t["id"]] = _plan(out_dir)["trials"][t["id"] - 1]["status"]     # what plan.json says mid-run
        calls.append(t["id"])
        n = calls.count(t["id"])
        open(os.path.join(d, "raw.csv"), "w").write(f"attempt {n}\n")
        open(os.path.join(d, "meta.json"), "w").write("{}")
        act = script.get((t["id"], n), 0)
        if isinstance(act, BaseException):
            raise act
        return act
    monkeypatch.setattr(rt, "run_one", fake_run_one)
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    return calls, seen_status


def test_plan_says_running_while_a_trial_runs(tmp_path, monkeypatch):
    calls, seen = _fake_runner(monkeypatch, {})
    assert rt.main(_BATCH + ["--out", str(tmp_path / "o")]) == 0
    assert set(seen.values()) == {"running"}                       # a crash would leave 'running', never 'done'
    assert _statuses(str(tmp_path / "o")) == ["done"] * 4


def test_ctrl_c_saves_progress_and_marks_the_cut_trial(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "o")
    calls, _ = _fake_runner(monkeypatch, {(3, 1): KeyboardInterrupt()})
    assert rt.main(_BATCH + ["--out", out_dir]) == 130
    assert _statuses(out_dir) == ["done", "done", "interrupted", "pending"]
    assert _plan(out_dir)["trials"][2]["exit_code"] == 130
    text = capsys.readouterr().out
    assert "Interrupted and saved: 2 of 4 trials done" in text and "Trial 003" in text and "--resume" in text
    assert os.path.exists(os.path.join(out_dir, "trial_003_control", "raw.csv"))      # partial data still on disk


def test_resume_keeps_the_partial_data_and_runs_only_what_is_left(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "o")
    calls, _ = _fake_runner(monkeypatch, {(3, 1): KeyboardInterrupt()})
    rt.main(_BATCH + ["--out", out_dir])
    assert rt.main(_BATCH + ["--resume", out_dir]) == 0
    assert calls == [1, 2, 3, 3, 4]                                   # 3 ran twice, 1 and 2 were not repeated
    assert _statuses(out_dir) == ["done"] * 4
    kept = os.path.join(out_dir, "_attempts", "trial_003_control_attempt1", "raw.csv")
    assert open(kept).read() == "attempt 1\n"                       # the cut-short run is preserved, not overwritten
    assert open(os.path.join(out_dir, "trial_003_control", "raw.csv")).read() == "attempt 2\n"
    assert _plan(out_dir)["trials"][2]["attempts"][0]["status"] == "interrupted"
    assert "earlier attempt kept in _attempts" in capsys.readouterr().out


def test_failed_trial_is_also_kept_on_resume(tmp_path, monkeypatch):
    out_dir = str(tmp_path / "o")
    calls, _ = _fake_runner(monkeypatch, {(2, 1): 30})
    assert rt.main(_BATCH + ["--out", out_dir]) == 30
    assert _statuses(out_dir) == ["done", "failed", "pending", "pending"]
    assert rt.main(_BATCH + ["--resume", out_dir]) == 0
    assert open(os.path.join(out_dir, "_attempts", "trial_002_control_attempt1", "raw.csv")).read() == "attempt 1\n"
    assert _statuses(out_dir) == ["done"] * 4


def test_interrupted_twice_keeps_both_attempts(tmp_path, monkeypatch):
    out_dir = str(tmp_path / "o")
    calls, _ = _fake_runner(monkeypatch, {(2, 1): KeyboardInterrupt(), (2, 2): KeyboardInterrupt()})
    assert rt.main(_BATCH + ["--out", out_dir]) == 130
    assert rt.main(_BATCH + ["--resume", out_dir]) == 130
    assert rt.main(_BATCH + ["--resume", out_dir]) == 0
    base = os.path.join(out_dir, "_attempts")
    assert sorted(os.listdir(base)) == ["trial_002_control_attempt1", "trial_002_control_attempt2"]
    assert _statuses(out_dir) == ["done"] * 4


def test_crash_mid_trial_is_recovered_like_an_interrupt(tmp_path, monkeypatch):
    """Closed window / power loss: plan.json still says 'running' and the folder has partial files."""
    out_dir = str(tmp_path / "o")
    plan = {"seed": 1, "created": "x", "simulate": False, "spin_dps": 30, "rate_hz": 15,
            "trials": rt.build_plan(4, [1.0], [45], seed=1, control_only=True)}
    plan["trials"][0]["status"] = "done"
    plan["trials"][1]["status"] = "running"
    os.makedirs(os.path.join(out_dir, plan["trials"][1]["dir"]))
    open(os.path.join(out_dir, plan["trials"][1]["dir"], "raw.csv"), "w").write("partial\n")
    os.makedirs(out_dir, exist_ok=True)
    json.dump(plan, open(os.path.join(out_dir, "plan.json"), "w"))
    calls, _ = _fake_runner(monkeypatch, {})
    assert rt.main(_BATCH + ["--resume", out_dir]) == 0
    assert calls == [2, 3, 4]
    assert open(os.path.join(out_dir, "_attempts", "trial_002_control_attempt1", "raw.csv")).read() == "partial\n"


def test_plan_json_is_never_left_half_written(tmp_path):
    path = str(tmp_path / "plan.json")
    rt.save_plan(path, {"a": 1})
    rt.save_plan(path, {"a": 2})
    assert json.load(open(path)) == {"a": 2} and not os.path.exists(path + ".tmp")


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


def test_scoring_skips_unfinished_trials_when_there_is_a_plan(tmp_path):
    root = tmp_path / "batch"
    _write_trial(str(root / "trial_001_freeze"), "freeze", onset_ms=5000, alert_from_ms=6000)
    _write_trial(str(root / "trial_002_freeze"), "freeze", onset_ms=5000)             # cut short: no alert yet
    plan = {"trials": [{"dir": "trial_001_freeze", "status": "done"},
                       {"dir": "trial_002_freeze", "status": "interrupted"}]}
    json.dump(plan, open(root / "plan.json", "w"))
    assert at.unfinished_trials(str(root)) == ["trial_002_freeze"]
    res = at.load_all(str(root))
    assert [r["dir"] for r in res] == ["trial_001_freeze"]


def test_scoring_without_a_plan_scores_every_trial_folder(tmp_path):
    root = tmp_path / "batch"
    _write_trial(str(root / "trial_001_freeze"), "freeze", onset_ms=5000, alert_from_ms=6000)
    _write_trial(str(root / "trial_002_freeze"), "freeze", onset_ms=5000)
    assert at.unfinished_trials(str(root)) == [] and len(at.load_all(str(root))) == 2


def test_scorer_mentions_skipped_trials_and_ignores_attempt_folders(tmp_path, capsys):
    root = tmp_path / "batch"
    _write_trial(str(root / "trial_001_freeze"), "freeze", onset_ms=5000, alert_from_ms=6000)
    _write_trial(str(root / "trial_002_freeze"), "freeze", onset_ms=5000)
    _write_trial(str(root / "_attempts" / "trial_003_freeze_attempt1"), "freeze", onset_ms=5000)
    plan = {"trials": [{"dir": "trial_001_freeze", "status": "done"},
                       {"dir": "trial_002_freeze", "status": "interrupted"}]}
    json.dump(plan, open(root / "plan.json", "w"))
    assert at.main([str(root)]) == 0
    out = capsys.readouterr().out
    assert "1 unfinished trial(s) are not scored" in out and "trial_002_freeze" in out
    assert len(at.load_all(str(root))) == 1
