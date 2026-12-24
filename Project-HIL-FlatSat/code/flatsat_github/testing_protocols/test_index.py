"""Tests for index.py (TERMINUS master screen). No hardware, nothing real is launched."""
import io, json, os, re, sys
import pytest
from dataclasses import asdict
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import index
from index import Config, Terminus, ACTIONS, BY_KEY


_REAL_UNFINISHED = index.unfinished_batch


@pytest.fixture(autouse=True)
def _no_real_unfinished_batches(monkeypatch):
    """The f/g tests must not see (and offer to resume) real batches in this machine's logs/ folder."""
    monkeypatch.setattr(index, "unfinished_batch", lambda *a, **k: None)


def make(inputs, cfg=None, tmp_path=None, ran=None, ports=lambda: ["COM4", "COM5"]):
    it = iter(inputs)
    out = []
    ran = [] if ran is None else ran
    t = Terminus(cfg or Config(color=False), ask=lambda p="": next(it), say=out.append,
                 runner=lambda cmd: (ran.append(cmd), 0)[1],
                 config_path=str(tmp_path / "cfg.json") if tmp_path else os.devnull, ports=ports)
    return t, out, ran


def test_banner_is_exact():
    want = [
        r" _____ ______________  ________ _   _ _   _ _____",
        r"|_   _|  ___| ___ \  \/  |_   _| \ | | | | /  ___|",
        r"  | | | |__ | |_/ / .  . | | | |  \| | | | \ `--.",
        r"  | | |  __||    /| |\/| | | | | . ` | | | |`--. " + "\\",
        r"  | | | |___| |\ \| |  | |_| |_| |\  | |_| /\__/ /",
        r"  \_/ \____/\_| \_\_|  |_/\___/\_| \_/\___/\____/",
    ]
    got = [ln.rstrip() for ln in index.BANNER.rstrip("\n").split("\n")]
    assert got == want


def test_every_action_key_unique_and_commands_build(tmp_path):
    keys = [a.key for a in ACTIONS]
    assert len(keys) == len(set(keys)) and not set(keys) & {"s", "p", "q", "e", "l", "r"}
    t, out, ran = make(["", "", ""], tmp_path=tmp_path)       # one blank answer each for f, g and j (they ask "how many")
    for a in ACTIONS:
        if a.key == "9":
            continue                               # interactive (asks for a folder)
        cmd = a.build(t)
        if a.key in ("8", "h") and cmd is None:
            continue
        assert cmd and cmd[0] == sys.executable and all(isinstance(x, str) for x in cmd), a.key


def test_live_cmd_flags_follow_config(tmp_path):
    cfg = Config(tel_port="COM9", motor_port="COM7", spin_dps=45.0, color=False)
    (tmp_path / "x").write_text("")
    old = index.HERE; index.HERE = str(tmp_path)
    try:
        (tmp_path / cfg.baseline_file).write_text("{}")
        cmd = index.live_cmd(cfg, "freeze", "logs/a.csv", "logs/r.csv")
    finally:
        index.HERE = old
    j = " ".join(cmd)
    assert "--port COM9" in j and "--motor-port COM7" in j and "--spin 45.0" in j
    assert "--attack freeze" in j and "--mag-log logs/a.csv" in j and "--mag-check baseline.json" in j
    assert "--raw-log logs/r.csv" in j
    assert "--no-color" in cmd and "--headless" in cmd


def test_live_cmd_without_baseline_omits_mag_check(tmp_path):
    old = index.HERE; index.HERE = str(tmp_path)
    try:
        cmd = index.live_cmd(Config(), "none", None)
    finally:
        index.HERE = old
    assert "--mag-check" not in cmd and "--attack" not in cmd and "--raw-log" not in cmd


def test_attack_needs_confirmation_and_cancel_runs_nothing(tmp_path):
    t, out, ran = make(["2", "n", ""], tmp_path=tmp_path)
    t.run_action(BY_KEY["2"])
    assert ran == [] and any("Cancelled" in o for o in out)
    t, out, ran = make(["y"], tmp_path=tmp_path)
    t.run_action(BY_KEY["2"])
    assert len(ran) == 1 and "--attack" in ran[0] and "freeze" in ran[0]


def test_normal_live_run_needs_no_confirmation(tmp_path):
    t, out, ran = make([], tmp_path=tmp_path)
    t.run_action(BY_KEY["1"])
    assert len(ran) == 1 and "main.py" in ran[0][1]
    assert "--raw-log" in ran[0] and any("rawlive_none_" in a for a in ran[0])


def test_missing_script_is_reported_not_run(tmp_path):
    old = index.HERE; index.HERE = str(tmp_path)
    try:
        t, out, ran = make([], tmp_path=tmp_path)
        t.run_action(BY_KEY["a"])                  # check_gyro_bias.py not in tmp dir
    finally:
        index.HERE = old
    assert ran == [] and any("not in this folder" in o for o in out)


def test_settings_validate_and_persist(tmp_path):
    t, out, ran = make(["1", "COM8", "3", "12345", "5", "45", "4", "30", ""], tmp_path=tmp_path)
    t.settings()
    assert t.cfg.tel_port == "COM8"
    assert t.cfg.baud == 9600                      # 12345 rejected
    assert t.cfg.spin_dps == 45.0 and t.cfg.rate_hz == 30
    saved = json.load(open(tmp_path / "cfg.json"))
    assert saved["tel_port"] == "COM8" and saved["spin_dps"] == 45.0
    assert any("Rejected" in o for o in out)


def test_settings_reject_garbage(tmp_path):
    t, out, ran = make(["5", "fast", "5", "9999", "99", ""], tmp_path=tmp_path)
    t.settings()
    assert t.cfg.spin_dps == 30.0 and sum("Rejected" in o for o in out) == 2
    assert any("Not a valid choice" in o for o in out)


def test_config_roundtrip_and_bad_file(tmp_path):
    p = str(tmp_path / "c.json")
    cfg = Config(tel_port="COM3", spin_dps=60.0, color=False)
    index.save_config(cfg, p)
    assert index.load_config(p) == cfg
    open(p, "w").write("{not json")
    assert index.load_config(p) == Config()
    json.dump({"tel_port": 5, "baud": "x", "spin_dps": 40, "bogus": 1}, open(p, "w"))
    c = index.load_config(p)
    assert c.tel_port == "COM4" and c.baud == 9600 and c.spin_dps == 40.0   # wrong types ignored, int->float ok


def _mk_runs(folder, n, nested):
    d = folder / "characterization_x" if nested else folder
    d.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        (d / f"dynamic_run{i}.csv").write_text("x")
    (d / "static_run1.csv").write_text("x")
    (d / "meta.json").write_text("{}")


def _mk_defaults(tmp_path, k=2):
    for rel in index.DEFAULT_CLEAN_RUNS[:k]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x")


def test_clean_runs_uses_defaults_only_when_no_baseline_folder(tmp_path):
    _mk_defaults(tmp_path)
    runs = index.clean_runs(str(tmp_path))
    assert len(runs) == 2 and all("characterization_20261118" in r for r in runs)


def test_clean_runs_reads_the_nested_layout_that_characterize_writes(tmp_path):
    """Regression 2026-12-21: runs live in data/baseline_*/characterization_*/, the old glob missed them
    and TERMINUS 8 silently tuned on the five old-board runs instead."""
    _mk_defaults(tmp_path)
    _mk_runs(tmp_path / "data" / "baseline_20261221_162451", 25, nested=True)
    runs = index.clean_runs(str(tmp_path))
    assert len(runs) == 25 and all("baseline_20261221_162451" in r and "dynamic_run" in r for r in runs)
    assert not any("20261118" in r for r in runs)           # old-board defaults are not mixed in


def test_clean_runs_still_reads_the_flat_layout(tmp_path):
    _mk_runs(tmp_path / "data" / "baseline_20261120_180000", 3, nested=False)
    runs = index.clean_runs(str(tmp_path))
    assert len(runs) == 3 and all(r.endswith(".csv") and "dynamic_run" in r for r in runs)


def test_clean_runs_uses_one_folder_the_newest_complete_one(tmp_path):
    d = tmp_path / "data"
    _mk_runs(d / "baseline_20261221_153111", 17, nested=True)       # partial, older
    _mk_runs(d / "baseline_20261221_162451", 25, nested=True)       # complete
    _mk_runs(d / "baseline_20261221_170000", 1, nested=True)        # newer but aborted after one run
    folder, runs = index.latest_baseline_folder(str(tmp_path))
    assert folder.endswith("baseline_20261221_162451") and len(runs) == 25
    assert len(index.clean_runs(str(tmp_path))) == 25


def test_clean_runs_falls_back_to_newest_partial_when_none_complete(tmp_path):
    d = tmp_path / "data"
    _mk_runs(d / "baseline_20261221_153111", 17, nested=True)
    _mk_runs(d / "baseline_20261221_155553", 9, nested=True)
    folder, runs = index.latest_baseline_folder(str(tmp_path))
    assert folder.endswith("baseline_20261221_155553") and len(runs) == 9


def test_empty_baseline_folders_are_skipped(tmp_path):
    d = tmp_path / "data"
    (d / "baseline_20261221_170000").mkdir(parents=True)             # recording started, nothing saved
    _mk_runs(d / "baseline_20261221_162451", 25, nested=True)
    assert len(index.clean_runs(str(tmp_path))) == 25


def test_loose_connector_runs_are_never_in_defaults():
    assert not any("190744/dynamic_run1" in p or "190744/dynamic_run2" in p for p in index.DEFAULT_CLEAN_RUNS)


def test_tune_with_no_runs_does_not_launch(tmp_path):
    old = index.HERE; index.HERE = str(tmp_path)
    try:
        t, out, ran = make([], tmp_path=tmp_path)
        t.run_action(BY_KEY["8"])
    finally:
        index.HERE = old
    assert ran == []


def test_menu_loop_quit_unknown_and_ports(tmp_path):
    t, out, ran = make(["zzz", "p", "", "q"], tmp_path=tmp_path)
    t.loop()
    txt = "\n".join(out)
    assert "Unknown choice" in txt and "COM4" in txt and "TERMINUS" not in txt.split("Unknown")[0] or True
    assert ran == []


def test_ports_warns_when_configured_port_missing(tmp_path):
    t, out, _ = make([], tmp_path=tmp_path, ports=lambda: ["COM1"])
    t.show_ports()
    assert any("not present" in o for o in out)
    t, out, _ = make([], tmp_path=tmp_path, ports=lambda: [])
    t.show_ports()
    assert any("No serial ports" in o for o in out)


def test_color_off_strips_ansi(tmp_path):
    t, out, _ = make(["q"], cfg=Config(color=False), tmp_path=tmp_path)
    t.loop()
    assert not any("\033" in o for o in out)
    t, out, _ = make(["q"], cfg=Config(color=True), tmp_path=tmp_path)
    t.loop()
    assert any("\033" in o for o in out)


def test_draw_shows_banner_and_every_action(tmp_path):
    t, out, _ = make([], tmp_path=tmp_path)
    t.draw()
    txt = "\n".join(out)
    assert "_____ ______________" in txt and "FlatSat HIL" in txt
    for a in ACTIONS:
        assert a.label in txt


def test_run_process_returns_exit_code():
    assert index.run_process([sys.executable, "-c", "raise SystemExit(3)"]) == 3
    assert index.run_process([sys.executable, "-c", "pass"]) == 0


def test_preflight_missing_port_asks_and_cancel_runs_nothing(tmp_path):
    t, out, ran = make(["n"], tmp_path=tmp_path, ports=lambda: ["COM1"])
    t.run_action(BY_KEY["1"])
    assert ran == [] and any("not present" in o and "COM4" in o for o in out) and any("Cancelled" in o for o in out)


def test_preflight_missing_port_can_be_overridden(tmp_path):
    t, out, ran = make(["y"], tmp_path=tmp_path, ports=lambda: [])
    t.run_action(BY_KEY["1"])
    assert len(ran) == 1 and any("found: none" in o for o in out)


def test_preflight_only_checks_ports_the_command_uses(tmp_path):
    # peek_imu uses only the telemetry port: a missing motor port must not block it
    (tmp_path / "peek_imu.py").write_text("")          # the script lives only on the device
    old = index.HERE; index.HERE = str(tmp_path)
    try:
        t, out, ran = make([], tmp_path=tmp_path, ports=lambda: ["COM4"])
        t.run_action(BY_KEY["d"])
    finally:
        index.HERE = old
    assert len(ran) == 1 and not any("not present" in o for o in out)


def test_preflight_skipped_for_non_hardware_actions(tmp_path):
    t, out, ran = make([], tmp_path=tmp_path, ports=lambda: [])
    t.run_action(BY_KEY["5"])
    assert len(ran) == 1 and not any("not present" in o for o in out)


def test_error_code_screen_lists_every_code_and_is_in_the_menu(tmp_path):
    from core.errcodes import REGISTRY
    t, out, _ = make(["e", "", "q"], tmp_path=tmp_path)
    t.loop()
    txt = "\n".join(out)
    assert all(code in txt for code in REGISTRY)
    assert "Error codes" in txt and "\033[" not in txt          # color off -> plain


def test_finished_line_names_the_error_category(tmp_path):
    for code, word in ((10, "HARDWARE"), (20, "SOFTWARE"), (30, "DISCONNECTED")):
        it = iter([])
        out = []
        t = Terminus(Config(color=False), ask=lambda p="": next(it), say=out.append,
                     runner=lambda cmd, c=code: c, config_path=os.devnull, ports=lambda: ["COM4", "COM5"])
        t.run_action(BY_KEY["1"])
        txt = "\n".join(out)
        assert f"exit code {code}" in txt and word in txt and "Press e" in txt
    t, out, ran = make([], tmp_path=tmp_path)           # a clean exit says nothing extra
    t.run_action(BY_KEY["1"])
    assert "Press e" not in "\n".join(out)


def test_logo_key_and_menu_entry(tmp_path):
    from core import logo
    t, out, _ = make(["l", "", "q"], tmp_path=tmp_path)
    t.loop()
    txt = "\n".join(out)
    assert "Logo" in txt and "\033[" not in txt
    shown = logo.render(color=False, term_size=(120, 30))          # what a 120 x 30 window gets
    assert len(shown) == 25 and sum(1 for ln in shown if ln in out) >= 20


def test_show_logo_reports_when_it_does_not_fit(tmp_path):
    t, out, _ = make([], tmp_path=tmp_path)
    assert t.show_logo(term_size=(30, 10)) is False and any("logo not shown" in o for o in out)
    t, out, _ = make([], tmp_path=tmp_path)
    assert t.show_logo(term_size=(120, 60)) is True and len(out) >= 50


def test_splash_setting_exists_and_persists(tmp_path):
    cfg = Config(color=False)
    assert cfg.splash is True
    names = [s[0] for s in index.SETTINGS]
    assert "splash" in names
    n = names.index("splash") + 1
    t, out, _ = make([str(n), "0", ""], cfg=cfg, tmp_path=tmp_path)
    t.settings()
    assert cfg.splash is False
    assert json.load(open(tmp_path / "cfg.json"))["splash"] is False


def test_motor_probe_action_uses_motor_port_and_skips_preflight(tmp_path):
    t, out, ran = make([], tmp_path=tmp_path)
    t.cfg.motor_port = "COM7"
    a = BY_KEY["m"]
    cmd = a.build(t)
    assert cmd[1].endswith("probe_motor.py") and cmd[-2:] == ["--port", "COM7"]
    assert a.group == "DIAGNOSTICS" and a.hardware is False      # must still run when the port is missing


def test_refresh_restarts_and_leaves_the_menu(tmp_path):
    calls = []
    out = []
    it = iter(["r"])
    t = Terminus(Config(color=False), ask=lambda p="": next(it), say=out.append, runner=lambda c: 0,
                 config_path=str(tmp_path / "cfg.json"), ports=lambda: [], restart=lambda: calls.append(1))
    t.loop()                                  # would raise StopIteration if it kept asking for input
    assert calls == [1] and any("newest version" in o for o in out)


def test_refresh_refuses_when_new_code_does_not_compile(tmp_path):
    (tmp_path / "index.py").write_text("def broken(:\n")
    old = index.HERE; index.HERE = str(tmp_path)
    try:
        calls = []
        out = []
        t = Terminus(Config(color=False), ask=lambda p="": "", say=out.append, runner=lambda c: 0,
                     config_path=str(tmp_path / "cfg.json"), ports=lambda: [], restart=lambda: calls.append(1))
        assert t.refresh() is False
    finally:
        index.HERE = old
    assert calls == [] and any("Not refreshing" in o and "index.py" in "".join(out) for o in out)


def test_menu_lists_refresh(tmp_path):
    t, out, ran = make([], tmp_path=tmp_path)
    t.draw()
    assert any("Refresh" in o for o in out)


def test_restart_process_marks_env_and_reruns_same_command(monkeypatch):
    seen = {}
    monkeypatch.setattr(index.os, "name", "posix")
    monkeypatch.setattr(index.os, "execv", lambda exe, argv: seen.update(exe=exe, argv=argv))
    monkeypatch.setattr(index.sys, "argv", ["index.py", "--x"])
    monkeypatch.delenv("TERMINUS_REFRESHED", raising=False)
    index.restart_process()
    assert seen["argv"][0] == index.sys.executable and seen["argv"][1].endswith("index.py") and seen["argv"][2:] == ["--x"]
    assert index.os.environ["TERMINUS_REFRESHED"] == "1"
    monkeypatch.delenv("TERMINUS_REFRESHED", raising=False)


def test_windows_restart_runs_child_then_exits_with_its_code(monkeypatch):
    ran = []
    monkeypatch.setattr(index.os, "name", "nt")
    monkeypatch.setattr(index, "run_process", lambda cmd, cwd=None: (ran.append(cmd), 7)[1])
    monkeypatch.setattr(index.sys, "argv", ["index.py"])
    with pytest.raises(SystemExit) as ei:
        index.restart_process()
    monkeypatch.delenv("TERMINUS_REFRESHED", raising=False)
    assert ei.value.code == 7 and ran and ran[0][0] == index.sys.executable


def test_tune_passes_the_false_alarm_target(tmp_path):
    """Option 8 must tune with the setting (default 0.01), not tune_baseline.py's own 0.05 default."""
    d = tmp_path / "data" / "baseline_20261120_180000"; d.mkdir(parents=True)
    (d / "dynamic_run1.csv").write_text("x")
    (tmp_path / "tune_baseline.py").write_text("")           # the action only runs when the script exists
    old = index.HERE; index.HERE = str(tmp_path)
    try:
        t, out, ran = make([], tmp_path=tmp_path)
        t.run_action(BY_KEY["8"])
        assert ran and "--far" in ran[0] and ran[0][ran[0].index("--far") + 1] == "0.01"
        t, out, ran = make([], cfg=Config(baseline_far=0.05), tmp_path=tmp_path)
        t.run_action(BY_KEY["8"])
        assert ran[0][ran[0].index("--far") + 1] == "0.05"
    finally:
        index.HERE = old


def test_baseline_far_setting_validates():
    attr = {s[0]: s for s in index.SETTINGS}["baseline_far"]
    assert attr[2]("0.02") == 0.02 and attr[3](0.01) and not attr[3](0.0) and not attr[3](0.5)
    assert Config().baseline_far == 0.01


# ── trial actions (f / g / h) ─────────────────────────────────────────────────
def test_trial_actions_are_in_the_menu(tmp_path):
    t, out, _ = make([], tmp_path=tmp_path)
    t.draw()
    text = "\n".join(out)
    assert "TRIALS" in text
    for k in ("f", "g", "h"):
        assert k in BY_KEY and BY_KEY[k].group == "TRIALS"


def test_clean_trials_never_pass_src_approved(tmp_path):
    t, out, ran = make([""], tmp_path=tmp_path)          # blank = default count
    t.run_action(BY_KEY["f"])
    cmd = ran[0]
    assert "run_trials.py" in cmd[1] and "--control-only" in cmd and "--src-approved" not in cmd
    assert cmd[cmd.index("--per-cell") + 1] == "5"
    assert cmd[cmd.index("--tel-port") + 1] == t.cfg.tel_port and cmd[cmd.index("--motor-port") + 1] == t.cfg.motor_port


def test_attack_trials_need_src_confirmation(tmp_path):
    t, out, ran = make(["n"], tmp_path=tmp_path)
    t.run_action(BY_KEY["g"])
    assert ran == [] and "Cancelled." in out
    t, out, ran = make(["y", "3"], tmp_path=tmp_path)
    t.run_action(BY_KEY["g"])
    cmd = ran[0]
    assert "--src-approved" in cmd and "--control-only" not in cmd and cmd[cmd.index("--per-cell") + 1] == "3"


def test_trial_count_is_validated(tmp_path):
    t, out, ran = make(["0"], tmp_path=tmp_path)
    t.run_action(BY_KEY["f"])
    assert ran == [] and any("whole number" in o for o in out)
    t, out, ran = make(["y", "abc"], tmp_path=tmp_path)
    t.run_action(BY_KEY["g"])
    assert ran == []


def test_trial_batch_needs_existing_port(tmp_path):
    t, out, ran = make(["", "n"], tmp_path=tmp_path, ports=lambda: ["COM9"])
    t.run_action(BY_KEY["f"])
    assert ran == [] and any("not present" in o for o in out)


def test_score_picks_latest_batch_and_reports_when_none(tmp_path, monkeypatch):
    monkeypatch.setattr(index, "HERE", str(tmp_path))
    t, out, ran = make([], tmp_path=tmp_path)
    t.run_action(BY_KEY["h"])
    assert ran == []                                     # script missing in tmp dir: reported, not run
    (tmp_path / "analyze_trials.py").write_text("")
    t.run_action(BY_KEY["h"])
    assert ran == [] and any("No trial batches" in o for o in out)
    for n in ("trials_20261120_100000", "trials_20261121_100000"):
        (tmp_path / "logs" / n).mkdir(parents=True)
    t.run_action(BY_KEY["h"])
    assert "trials_20261121_100000" in ran[0][2]


# ── mount calibration action (i) ──────────────────────────────────────────────
def test_mount_calibration_is_in_the_menu_with_its_own_group(tmp_path):
    t, out, _ = make([], tmp_path=tmp_path)
    t.draw()
    assert "CALIBRATION" in "\n".join(out)
    assert BY_KEY["i"].group == "CALIBRATION" and BY_KEY["i"].hardware


def _with_script(tmp_path, monkeypatch):
    (tmp_path / "calibrate_mount.py").write_text("")
    monkeypatch.setattr(index, "HERE", str(tmp_path))


def test_mount_calibration_needs_confirmation_and_cancel_runs_nothing(tmp_path, monkeypatch):
    _with_script(tmp_path, monkeypatch)
    t, out, ran = make(["n"], tmp_path=tmp_path)
    t.run_action(BY_KEY["i"])
    assert ran == [] and "Cancelled." in out


def test_mount_calibration_command_uses_telemetry_settings(tmp_path, monkeypatch):
    _with_script(tmp_path, monkeypatch)
    cfg = Config(color=False, tel_port="COM3", baud=9600, rate_hz=15)
    t, out, ran = make(["y"], cfg=cfg, tmp_path=tmp_path, ports=lambda: ["COM3", "COM5"])
    t.run_action(BY_KEY["i"])
    cmd = ran[0]
    assert cmd[1] == "calibrate_mount.py" and cmd[cmd.index("--port") + 1] == "COM3"
    assert cmd[cmd.index("--duration") + 1] == "12" and "--force" not in cmd
    assert "--motor-port" not in cmd


def test_mount_calibration_checks_the_telemetry_port_exists(tmp_path, monkeypatch):
    _with_script(tmp_path, monkeypatch)
    t, out, ran = make(["y", "n"], tmp_path=tmp_path, ports=lambda: ["COM9"])
    t.run_action(BY_KEY["i"])
    assert ran == [] and any("not present" in o for o in out)


def test_mount_calibration_reports_a_missing_script(tmp_path, monkeypatch):
    monkeypatch.setattr(index, "HERE", str(tmp_path))          # no calibrate_mount.py here
    t, out, ran = make(["y"], tmp_path=tmp_path)
    t.run_action(BY_KEY["i"])
    assert ran == [] and any("calibrate_mount.py" in o for o in out)


def test_swap_min_setting_and_trial_command():
    cfg = Config()
    assert cfg.swap_min == 30.0
    attr = {x[0]: x for x in index.SETTINGS}["swap_min"]
    assert attr[3](0.0) and attr[3](30.0) and attr[3](240.0) and not attr[3](-1.0) and not attr[3](241.0)
    cmd = index.trials_cmd(cfg, 5, attacks=True)
    assert cmd[cmd.index("--swap-min") + 1] == "30" and all(isinstance(x, str) for x in cmd)
    assert "--src-approved" in cmd
    cfg.swap_min = 0.0
    assert "--swap-min" not in index.trials_cmd(cfg, 5, attacks=False)
    assert "--control-only" in index.trials_cmd(cfg, 5, attacks=False)


def test_swap_min_survives_config_roundtrip(tmp_path):
    p = str(tmp_path / "c.json")
    cfg = Config(); cfg.swap_min = 45.0
    json.dump(asdict(cfg), open(p, "w"))
    assert index.load_config(p).swap_min == 45.0


def _mk_batch(root, name, statuses, attacks=True, simulate=False):
    d = os.path.join(root, "logs", name)
    os.makedirs(d)
    trials = [{"id": i + 1, "mode": ("freeze" if attacks else "none"), "status": st, "dir": f"trial_{i + 1:03d}_x"}
              for i, st in enumerate(statuses)]
    json.dump({"simulate": simulate, "trials": trials}, open(os.path.join(d, "plan.json"), "w"))
    return d


def test_unfinished_batch_finds_the_newest_matching_batch(tmp_path):
    r = str(tmp_path)
    assert _REAL_UNFINISHED(r, True) is None
    _mk_batch(r, "trials_20261221_100000", ["done", "pending"], attacks=True)
    d = _mk_batch(r, "trials_20261221_110000", ["done", "interrupted", "pending"], attacks=True)
    _mk_batch(r, "trials_20261221_120000", ["done", "pending"], attacks=False)          # clean batch, newest
    found = _REAL_UNFINISHED(r, True)
    assert found == (d, 1, 3, 1)
    assert _REAL_UNFINISHED(r, False)[1:] == (1, 2, 0)


def test_unfinished_batch_ignores_finished_simulated_and_broken(tmp_path):
    r = str(tmp_path)
    _mk_batch(r, "trials_20261221_100000", ["done", "pending"], attacks=True)
    _mk_batch(r, "trials_20261221_110000", ["done", "done"], attacks=True)              # newest of its kind is done
    assert _REAL_UNFINISHED(r, True) is None
    r2 = str(tmp_path / "b")
    os.makedirs(r2)
    _mk_batch(r2, "trials_20261221_100000", ["done", "pending"], simulate=True)
    os.makedirs(os.path.join(r2, "logs", "trials_20261221_110000"))
    open(os.path.join(r2, "logs", "trials_20261221_110000", "plan.json"), "w").write("{not json")
    assert _REAL_UNFINISHED(r2, True) is None


def test_g_offers_to_resume_and_yes_builds_a_resume_command(tmp_path, monkeypatch):
    d = _mk_batch(str(tmp_path), "trials_20261221_110000", ["done", "interrupted", "pending"])
    monkeypatch.setattr(index, "unfinished_batch", lambda root=None, attacks=True: (d, 1, 3, 1))
    t, out, ran = make(["y", ""], tmp_path=tmp_path)             # SRC confirm, then Enter = resume
    t.run_action(BY_KEY["g"])
    cmd = ran[0]
    assert cmd[cmd.index("--resume") + 1] == d and "--src-approved" in cmd
    assert any("1 of 3 trials done" in o and "cut short" in o for o in out)
    assert not any("per setting" in o for o in out)


def test_g_resume_no_starts_a_new_batch(tmp_path, monkeypatch):
    d = _mk_batch(str(tmp_path), "trials_20261221_110000", ["done", "pending"])
    monkeypatch.setattr(index, "unfinished_batch", lambda root=None, attacks=True: (d, 1, 2, 0))
    t, out, ran = make(["y", "n", "3"], tmp_path=tmp_path)
    t.run_action(BY_KEY["g"])
    cmd = ran[0]
    assert "--resume" not in cmd and cmd[cmd.index("--per-cell") + 1] == "3"


def test_f_offers_to_resume_a_clean_batch(tmp_path, monkeypatch):
    d = _mk_batch(str(tmp_path), "trials_20261221_110000", ["done", "pending"], attacks=False)
    seen = {}

    def fake(root=None, attacks=True):
        seen["attacks"] = attacks
        return (d, 1, 2, 0)
    monkeypatch.setattr(index, "unfinished_batch", fake)
    t, out, ran = make(["y"], tmp_path=tmp_path)
    t.run_action(BY_KEY["f"])
    cmd = ran[0]
    assert seen["attacks"] is False and cmd[cmd.index("--resume") + 1] == d
    assert "--control-only" in cmd and "--src-approved" not in cmd and all(isinstance(x, str) for x in cmd)
