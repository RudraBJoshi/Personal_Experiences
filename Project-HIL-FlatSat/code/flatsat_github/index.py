"""
index.py - TERMINUS master screen
=================================
One menu for the whole FlatSat rig: live monitoring, attack checks, data recording, baseline tuning,
diagnostics and the test suite. Ports and settings are kept in terminus_config.json, so there are no
command flags to remember.

    python index.py

Every action is just one of the existing scripts run with the right arguments (see ACTIONS); this file
holds no detection logic.
"""
import glob
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, asdict, fields
from typing import Callable, List, Optional, Tuple

from core import colorlog as C

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "terminus_config.json")

BANNER = r""" _____ ______________  ________ _   _ _   _ _____
|_   _|  ___| ___ \  \/  |_   _| \ | | | | /  ___|
  | | | |__ | |_/ / .  . | | | |  \| | | | \ `--.
  | | |  __||    /| |\/| | | | | . ` | | | |`--. \
  | | | |___| |\ \| |  | |_| |_| |\  | |_| /\__/ /
  \_/ \____/\_| \_\_|  |_/\___/\_| \_/\___/\____/
"""
TAGLINE = "FlatSat HIL  |  spoofed-telemetry detection testbed"

# runs known to be clean (2026-11-18). Loose-connector runs are not listed on purpose.
DEFAULT_CLEAN_RUNS = [
    "data/characterization_20261118_192809/dynamic_run1.csv",
    "data/characterization_20261118_192809/dynamic_run2.csv",
    "data/characterization_20261118_190744/dynamic_run3.csv",
    "data/characterization_20261118_190744/dynamic_run4.csv",
    "data/characterization_20261118_190744/dynamic_run5.csv",
]


# ── settings ──────────────────────────────────────────────────────────────────
@dataclass
class Config:
    tel_port: str = "COM4"
    motor_port: str = "COM5"
    baud: int = 9600
    rate_hz: int = 15
    spin_dps: float = 30.0
    mag_settle_s: float = 8.0
    mag_autocal_s: float = 15.0
    baseline_file: str = "baseline.json"
    baseline_runs: int = 25
    baseline_far: float = 0.01      # false alarms per recorded run the tuned CUSUM may produce
    swap_min: float = 30.0          # battery swap point every N minutes in trial batches (0 = never)
    color: bool = True
    splash: bool = True


# (attribute, label, cast, validator, hint)
SETTINGS = [
    ("tel_port", "Telemetry port (Mega/HC-05)", str, lambda v: bool(v.strip()), "e.g. COM4"),
    ("motor_port", "Motor port (Nano)", str, lambda v: bool(v.strip()), "e.g. COM5"),
    ("baud", "Telemetry baud", int, lambda v: v in (9600, 19200, 38400, 57600, 115200), "9600 for the HC-05"),
    ("rate_hz", "Packet rate (Hz)", int, lambda v: 1 <= v <= 100, "1-100, 15 normally"),
    ("spin_dps", "Spin rate (deg/s)", float, lambda v: 1.0 <= abs(v) <= 200.0, "1-200, 30 normally"),
    ("mag_settle_s", "Mag check settle time (s)", float, lambda v: 0.0 <= v <= 60.0, "0-60"),
    ("mag_autocal_s", "Mag self-calibration (s, 0 = off)", float, lambda v: 0.0 <= v <= 120.0, "0-120"),
    ("baseline_file", "Baseline file", str, lambda v: bool(v.strip()), "baseline.json"),
    ("baseline_runs", "Baseline runs to record", int, lambda v: 1 <= v <= 100, "20+ needed for CUSUM"),
    ("baseline_far", "Tuning: false alarms per run (0.001-0.2)", float, lambda v: 0.001 <= v <= 0.2,
     "0.01 = about one clean run in 100 alarms"),
    ("swap_min", "Battery swap point every N min in trial batches (0 = never)", float,
     lambda v: 0.0 <= v <= 240.0, "0-240, 30 normally"),
    ("color", "Colors (1 = on, 0 = off)", lambda s: s.strip().lower() in ("1", "true", "yes", "on"),
     lambda v: True, "1 or 0"),
    ("splash", "Show the logo at startup (1 = on, 0 = off)", lambda s: s.strip().lower() in ("1", "true", "yes", "on"),
     lambda v: True, "1 or 0"),
]


def load_config(path: str = CONFIG_PATH) -> Config:
    cfg = Config()
    try:
        data = json.load(open(path))
    except (OSError, ValueError):
        return cfg
    names = {f.name: f for f in fields(Config)}
    for k, v in data.items():
        if k not in names:
            continue
        want = type(getattr(cfg, k))
        if want is float and isinstance(v, int) and not isinstance(v, bool):
            v = float(v)
        if type(v) is want:
            setattr(cfg, k, v)
    return cfg


def save_config(cfg: Config, path: str = CONFIG_PATH) -> None:
    json.dump(asdict(cfg), open(path, "w"), indent=2)


# ── commands (pure functions: easy to test, nothing runs here) ────────────────
def py(script: str, *args) -> List[str]:
    return [sys.executable, script, *map(str, args)]


def stamp() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def live_cmd(cfg: Config, attack: str = "none", log_path: Optional[str] = None,
             raw_log_path: Optional[str] = None) -> List[str]:
    cmd = py("main.py", "--port", cfg.tel_port, "--baud", cfg.baud, "--rate", cfg.rate_hz,
             "--spin", cfg.spin_dps, "--motor-port", cfg.motor_port, "--headless",
             "--mag-settle", cfg.mag_settle_s, "--mag-autocal", cfg.mag_autocal_s)
    if os.path.exists(os.path.join(HERE, cfg.baseline_file)):
        cmd += ["--mag-check", cfg.baseline_file]
    if attack != "none":
        cmd += ["--attack", attack]
    if log_path:
        cmd += ["--mag-log", log_path]
    if raw_log_path:
        cmd += ["--raw-log", raw_log_path]
    if not cfg.color:
        cmd.append("--no-color")
    return cmd


MIN_RUNS_FOR_CUSUM = 20      # tune_baseline needs this many runs to tune the CUSUM


def baseline_folder_runs(folder: str) -> List[str]:
    """Dynamic runs of one 'Record baseline runs' folder. characterize.py nests them in
    <folder>/characterization_<time>/, older layouts had them directly in <folder>/."""
    return (sorted(glob.glob(os.path.join(folder, "dynamic_run*.csv")))
            + sorted(glob.glob(os.path.join(folder, "characterization_*", "dynamic_run*.csv"))))


def latest_baseline_folder(root: str = HERE) -> Tuple[Optional[str], List[str]]:
    """The newest baseline_* folder with at least MIN_RUNS_FOR_CUSUM runs; if none has that many, the
    newest one with any runs. Only ONE folder is used: earlier or partial folders may have been recorded
    with a different mount calibration, IMU orientation or board."""
    folders = sorted((d for d in glob.glob(os.path.join(root, "data", "baseline_*")) if os.path.isdir(d)),
                     reverse=True)
    with_runs = [(d, baseline_folder_runs(d)) for d in folders]
    with_runs = [(d, r) for d, r in with_runs if r]
    for d, r in with_runs:
        if len(r) >= MIN_RUNS_FOR_CUSUM:
            return d, r
    return with_runs[0] if with_runs else (None, [])


def clean_runs(root: str = HERE) -> List[str]:
    """Runs to tune on: the newest baseline folder from 'Record baseline runs' (see latest_baseline_folder).
    Only when no baseline folder exists yet, the known clean runs of 2026-11-18 (old IMU board)."""
    _, runs = latest_baseline_folder(root)
    if not runs:
        runs = [p for p in DEFAULT_CLEAN_RUNS if os.path.exists(os.path.join(root, p))]
    seen, res = set(), []
    for p in runs:
        a = os.path.abspath(p if os.path.isabs(p) else os.path.join(root, p))
        if a not in seen:
            seen.add(a)
            res.append(a)
    return res


def characterization_folders(root: str = HERE) -> List[str]:
    return sorted(d for d in glob.glob(os.path.join(root, "data", "characterization_*")) if os.path.isdir(d))


@dataclass
class Action:
    key: str
    label: str
    group: str
    build: Callable[["Terminus"], Optional[List[str]]]
    hardware: bool = True
    warn: str = ""          # asks for confirmation when set
    needs: str = ""         # script that must exist next to index.py


def _characterize(tests: str, runs: int, out: str = "data"):
    return lambda t: py("characterize.py", "--tel-port", t.cfg.tel_port, "--motor-port", t.cfg.motor_port,
                        "--tel-baud", t.cfg.baud, "--rate", t.cfg.spin_dps, "--tests", tests,
                        "--runs", runs, "--out", out)


def _baseline_record(t: "Terminus"):
    return py("characterize.py", "--tel-port", t.cfg.tel_port, "--motor-port", t.cfg.motor_port,
              "--tel-baud", t.cfg.baud, "--rate", t.cfg.spin_dps, "--tests", "dynamic",
              "--runs", t.cfg.baseline_runs, "--out", os.path.join("data", f"baseline_{stamp()}"))


def _tune(t: "Terminus"):
    runs = clean_runs(HERE)
    if not runs:
        t.say(f"{C.RED}No clean dynamic runs found.{C.RESET}")
        return None
    folder, _ = latest_baseline_folder(HERE)
    src = os.path.relpath(folder, HERE) if folder else "the 2026-11-18 default runs (old IMU board)"
    t.say(f"{C.DIM}tuning on {len(runs)} runs from {src}{C.RESET}")
    return py("tune_baseline.py", *runs, "--out", t.cfg.baseline_file, "--autocal", t.cfg.mag_autocal_s,
              "--far", t.cfg.baseline_far)


def _plot(t: "Terminus"):
    folders = characterization_folders(HERE)
    if not folders:
        t.say(f"{C.RED}No characterization folders in data/.{C.RESET}")
        return None
    t.say("")
    for i, f in enumerate(folders, 1):
        t.say(f"   {C.CYAN}{i:>2}{C.RESET}  {os.path.basename(f)}")
    pick = t.ask("Folder number (blank = latest): ").strip()
    try:
        folder = folders[int(pick) - 1] if pick else folders[-1]
    except (ValueError, IndexError):
        t.say(f"{C.RED}Not a valid choice.{C.RESET}")
        return None
    return py("plot_characterization.py", folder)


def _live(attack: str):
    def build(t: "Terminus"):
        os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
        st = stamp()
        log = os.path.join("logs", f"maglive_{attack}_{st}.csv")
        raw = os.path.join("logs", f"rawlive_{attack}_{st}.csv")
        t.say(f"{C.DIM}mag log -> {log}{C.RESET}")
        t.say(f"{C.DIM}packet log -> {raw}{C.RESET}")
        return live_cmd(t.cfg, attack, log, raw)
    return build


def trial_batches(root: str = HERE) -> List[str]:
    """Batch folders made by run_trials.py, oldest first."""
    return sorted(d for d in glob.glob(os.path.join(root, "logs", "trials_*")) if os.path.isdir(d))


def _ask_count(t: "Terminus", what: str, default: int, hi: int = 50) -> Optional[int]:
    raw = t.ask(f"{what} per setting [{default}]: ").strip()
    if not raw:
        return default
    try:
        n = int(raw)
    except ValueError:
        n = 0
    if not 1 <= n <= hi:
        t.say(f"{C.RED}Enter a whole number from 1 to {hi}.{C.RESET}")
        return None
    return n


def trials_cmd(cfg: Config, per_cell: int, attacks: bool, resume: Optional[str] = None,
               extra: Optional[List[str]] = None) -> List[str]:
    cmd = py("run_trials.py", "--tel-port", cfg.tel_port, "--motor-port", cfg.motor_port, "--baud", cfg.baud,
             "--rate", cfg.rate_hz, "--spin", cfg.spin_dps, "--mag-settle", cfg.mag_settle_s,
             "--mag-autocal", cfg.mag_autocal_s, "--baseline", cfg.baseline_file, "--per-cell", per_cell)
    if resume:
        cmd += ["--resume", resume]
    if cfg.swap_min > 0:
        cmd += ["--swap-min", f"{cfg.swap_min:g}"]
    if extra:
        cmd += [str(x) for x in extra]
    return cmd + (["--src-approved"] if attacks else ["--control-only"])


def unfinished_batch(root: str = HERE, attacks: bool = True):
    """The newest real-rig batch of this kind (attack or clean) that still has trials to run, as
    (folder, trials done, trials total, trials cut short), or None.  Simulated batches are ignored."""
    for d in reversed(trial_batches(root)):
        try:
            plan = json.load(open(os.path.join(d, "plan.json")))
            trials = plan["trials"]
            if plan.get("simulate") or (any(x["mode"] != "none" for x in trials) != attacks):
                continue
            left = [x for x in trials if x["status"] != "done"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if left:
            cut = sum(1 for x in trials if x["status"] in ("interrupted", "running", "failed"))
            return d, len(trials) - len(left), len(trials), cut
        return None            # the newest batch of this kind is finished: nothing to resume
    return None


def _offer_resume(t: "Terminus", attacks: bool) -> Optional[List[str]]:
    found = unfinished_batch(HERE, attacks)
    if not found:
        return None
    folder, done, total, cut = found
    t.say(f"{C.YELLOW}Unfinished batch: {os.path.basename(folder)}  -  {done} of {total} trials done"
          f"{f', {cut} cut short (kept, not scored)' if cut else ''}.{C.RESET}")
    if t.ask("Resume it? [Y/n] (n = start a new batch): ").strip().lower() in ("", "y", "yes"):
        return trials_cmd(t.cfg, 1, attacks, resume=folder)
    t.say(f"{C.DIM}Starting a new batch. The unfinished one stays in logs/ and is offered again next time.{C.RESET}")
    return None


def _trials_clean(t: "Terminus"):
    cmd = _offer_resume(t, attacks=False)
    if cmd:
        return cmd
    n = _ask_count(t, "Clean runs", 5)
    return None if n is None else trials_cmd(t.cfg, n, attacks=False)


def _trials_attack(t: "Terminus"):
    cmd = _offer_resume(t, attacks=True)
    if cmd:
        return cmd
    n = _ask_count(t, "Trials", 5, hi=30)
    if n is None:
        return None
    t.say(f"{C.DIM}8 settings x {n} = {8 * n} runs, about {8 * n * 1.5:.0f} min. Ctrl+C stops safely; "
          f"finish later with --resume.{C.RESET}")
    if t.cfg.swap_min > 0:
        t.say(f"{C.DIM}Battery swap points every {t.cfg.swap_min:g} min (the run pauses and waits for Enter). "
              f"Start with a fresh battery.{C.RESET}")
    return trials_cmd(t.cfg, n, attacks=True)


CDRIFT_RATES = (0.25, 0.5, 1.0, 2.0, 5.0)     # deg/s of attitude drift the smart attacker adds
CDRIFT_ATTACK_S = 45.0                          # the slow rates need longer to show up than the default 30 s


def _trials_cdrift(t: "Terminus"):
    """Smart-attacker drift: the attitude drifts but the gyro is kept consistent with it, so the physics detector
    cannot see it by design; only the independent mag-vs-gyro check can."""
    cmd = _offer_resume(t, attacks=True)
    if cmd:
        return cmd
    n = _ask_count(t, "Trials per rate", 4, hi=30)
    if n is None:
        return None
    total = len(CDRIFT_RATES) * n
    rates = " ".join(f"{r:g}" for r in CDRIFT_RATES)
    t.say(f"{C.DIM}{len(CDRIFT_RATES)} rates ({rates} deg/s) x {n} = {total} runs, about {total * 1.8:.0f} min. "
          f"Only the mag-vs-gyro check can see these. Ctrl+C stops safely; finish later with --resume.{C.RESET}")
    if t.cfg.swap_min > 0:
        t.say(f"{C.DIM}Battery swap points every {t.cfg.swap_min:g} min. Connect the new battery with the plate "
              f"still and wait for the LED before pressing Enter.{C.RESET}")
    return trials_cmd(t.cfg, n, attacks=True,
                      extra=["--consistent-drift-rates", *[f"{r:g}" for r in CDRIFT_RATES],
                             "--cdrift-only", "--attack-s", f"{CDRIFT_ATTACK_S:g}"])


def _trials_score(t: "Terminus"):
    batches = trial_batches(HERE)
    if not batches:
        t.say(f"{C.RED}No trial batches in logs/ yet. Run option f or g first.{C.RESET}")
        return None
    t.say(f"{C.DIM}scoring {os.path.basename(batches[-1])}{C.RESET}")
    return py("analyze_trials.py", batches[-1], "--csv", os.path.join(batches[-1], "results.csv"),
              "--json", os.path.join(batches[-1], "results.json"))


ATTACK_WARN = ("Attack trials for the project must wait for SRC approval. This is a diagnostic check of the "
               "detector, not a project trial. Continue?")

MOUNT_WARN = ("Mount calibration: motor OFF, plate free on its bearing. When it says Go, turn the plate BY HAND "
              "counter-clockwise (seen from above) about the motor axis at a steady 30-90 deg/s for one or two "
              "smooth turns (12 s). It overwrites mount_calibration.json only if the motion was clean "
              "(the old file is saved in _backup_pre_new_imu_2026-11-20). Ready?")

TRIAL_WARN = ("Attack trials on the real rig need SRC approval. Do you have it, and is the rig set up "
              "for a long unattended run?")

ACTIONS: List[Action] = [
    Action("1", "Live monitor  (spin + mag check)", "LIVE", _live("none")),
    Action("2", "Live monitor + FREEZE attack", "LIVE", _live("freeze"), warn=ATTACK_WARN),
    Action("3", "Live monitor + DRIFT attack", "LIVE", _live("drift"), warn=ATTACK_WARN),
    Action("4", "Live monitor + REPLAY attack", "LIVE", _live("replay"), warn=ATTACK_WARN),
    Action("5", "Simulator demo  (no hardware)", "LIVE", lambda t: py("main.py", "--headless"), hardware=False),
    Action("6", "Characterization  (static + dynamic + easing)", "DATA", _characterize("static,dynamic,easing", 5)),
    Action("7", "Record baseline runs  (dynamic)", "DATA", _baseline_record),
    Action("8", "Tune baseline  ->  baseline.json", "DATA", _tune, hardware=False, needs="tune_baseline.py"),
    Action("9", "Plot a characterization folder", "DATA", _plot, hardware=False, needs="plot_characterization.py"),
    Action("f", "Clean-run trials  (false-alarm baseline)", "TRIALS", _trials_clean, needs="run_trials.py"),
    Action("g", "Attack trial batch  (freeze / drift / replay)", "TRIALS", _trials_attack, needs="run_trials.py",
           warn=TRIAL_WARN),
    Action("j", "Smart-attacker drift trials  (gyro kept consistent)", "TRIALS", _trials_cdrift, needs="run_trials.py",
           warn=TRIAL_WARN),
    Action("h", "Score the latest trial batch", "TRIALS", _trials_score, hardware=False, needs="analyze_trials.py"),
    Action("i", "Mount calibration  (turn the plate by hand)", "CALIBRATION",
           lambda t: py("calibrate_mount.py", "--port", t.cfg.tel_port, "--baud", t.cfg.baud,
                        "--rate", t.cfg.rate_hz, "--duration", 12),
           warn=MOUNT_WARN, needs="calibrate_mount.py"),
    Action("a", "Gyro bias check", "DIAGNOSTICS",
           lambda t: py("check_gyro_bias.py", "--port", t.cfg.tel_port, "--baud", t.cfg.baud), needs="check_gyro_bias.py"),
    Action("b", "Spin truth  (commanded vs measured turns)", "DIAGNOSTICS",
           lambda t: py("spin_truth.py", "--tel-port", t.cfg.tel_port, "--motor-port", t.cfg.motor_port,
                        "--rate", t.cfg.spin_dps, "--tel-baud", t.cfg.baud), needs="spin_truth.py"),
    Action("c", "Magnetometer axis test  (motor)", "DIAGNOSTICS",
           lambda t: py("mag_ab_test.py", "--tel-port", t.cfg.tel_port, "--motor-port", t.cfg.motor_port,
                        "--mode", "motor", "--rate", t.cfg.spin_dps, "--tel-baud", t.cfg.baud), needs="mag_ab_test.py"),
    Action("d", "Peek at raw IMU", "DIAGNOSTICS",
           lambda t: py("peek_imu.py", "--port", t.cfg.tel_port, "--baud", t.cfg.baud), needs="peek_imu.py"),
    Action("m", "Motor connection probe  (why won't the Nano connect?)", "DIAGNOSTICS",
           lambda t: py("probe_motor.py", "--port", t.cfg.motor_port), hardware=False, needs="probe_motor.py"),
    Action("t", "Run the test suite", "SYSTEM", lambda t: [sys.executable, "-m", "pytest", "-q"], hardware=False),
]
BY_KEY = {a.key: a for a in ACTIONS}


# ── the screen ────────────────────────────────────────────────────────────────
def banner_lines(color: bool = True) -> List[str]:
    lines = BANNER.rstrip("\n").split("\n")
    if not color:
        return lines
    ramp = [C.CYAN, C.CYAN, C.BLUE, C.BLUE, C.MAGENTA, C.MAGENTA]
    return [f"{C.BOLD}{ramp[i % len(ramp)]}{ln}{C.RESET}" for i, ln in enumerate(lines)]


def list_ports() -> List[str]:
    try:
        from serial.tools import list_ports as lp
        return sorted(p.device for p in lp.comports())
    except Exception:
        return []


class Terminus:
    def __init__(self, cfg: Optional[Config] = None, ask: Callable[[str], str] = input,
                 say: Callable[[str], None] = print, runner: Optional[Callable[[List[str]], int]] = None,
                 config_path: str = CONFIG_PATH, ports: Callable[[], List[str]] = list_ports,
                 restart: Optional[Callable[[], None]] = None):
        self.cfg = cfg or load_config(config_path)
        self.ask, self._say, self.config_path, self.ports = ask, say, config_path, ports
        self.runner = runner or run_process
        self.restart = restart or restart_process
        self.last: Optional[str] = None

    def say(self, s: str = ""):
        self._say(s if self.cfg.color else strip_ansi(s))

    # -- drawing
    def draw(self):
        self.say("")
        for ln in banner_lines(self.cfg.color):
            self.say(ln)
        self.say(f"{C.DIM}  {TAGLINE}{C.RESET}")
        self.say("")
        self.status()
        group = None
        for a in ACTIONS:
            if a.group != group:
                group = a.group
                self.say(f"\n  {C.BOLD}{C.WHITE}{group}{C.RESET}")
            ok = not a.needs or os.path.exists(os.path.join(HERE, a.needs))
            colr = C.CYAN if ok else C.DIM
            tag = "" if ok else f" {C.DIM}(script missing){C.RESET}"
            hw = f" {C.DIM}[hardware]{C.RESET}" if a.hardware and ok else ""
            self.say(f"   {colr}{a.key}{C.RESET}  {a.label}{hw}{tag}")
        self.say(f"   {C.CYAN}s{C.RESET}  Settings        {C.CYAN}p{C.RESET}  Ports        "
                 f"{C.CYAN}e{C.RESET}  Error codes        {C.CYAN}l{C.RESET}  Logo        "
                 f"{C.CYAN}r{C.RESET}  Refresh        {C.CYAN}q{C.RESET}  Quit\n")

    def status(self):
        c = self.cfg
        bl = os.path.join(HERE, c.baseline_file)
        n = len(clean_runs(HERE))
        if os.path.exists(bl):
            try:
                j = json.load(open(bl))
                mode = "CUSUM" if j.get("cusum") else "plain cutoff"
                bl_s = f"{C.GREEN}{c.baseline_file}{C.RESET} {C.DIM}({j['mag_check']['n_runs']} runs, {mode}){C.RESET}"
            except (OSError, ValueError, KeyError):
                bl_s = f"{C.YELLOW}{c.baseline_file} (unreadable){C.RESET}"
        else:
            bl_s = f"{C.RED}{c.baseline_file} missing - run option 8{C.RESET}"
        self.say(f"  {C.DIM}telemetry{C.RESET} {c.tel_port}@{c.baud}   {C.DIM}motor{C.RESET} {c.motor_port}   "
                 f"{C.DIM}spin{C.RESET} {c.spin_dps:g} dps   {C.DIM}rate{C.RESET} {c.rate_hz} Hz")
        self.say(f"  {C.DIM}baseline{C.RESET} {bl_s}   {C.DIM}clean dynamic runs{C.RESET} {n}"
                 + ("" if n >= 20 else f" {C.YELLOW}(20+ needed for CUSUM){C.RESET}"))

    # -- actions
    def run_action(self, a: Action):
        if a.needs and not os.path.exists(os.path.join(HERE, a.needs)):
            self.say(f"{C.RED}{a.needs} is not in this folder.{C.RESET}")
            return
        if a.warn and self.ask(f"{C.YELLOW}{a.warn} [y/N] {C.RESET}").strip().lower() not in ("y", "yes"):
            self.say("Cancelled.")
            return
        cmd = a.build(self)
        if not cmd:
            return
        if a.hardware and not self.preflight(cmd):
            self.say("Cancelled.")
            return
        self.say(f"\n{C.DIM}$ {' '.join(cmd)}{C.RESET}")
        self.say(f"{C.DIM}Ctrl+C stops the run (the motor is stopped first).{C.RESET}\n")
        code = self.runner(cmd)
        colr = C.GREEN if code == 0 else C.YELLOW
        from core.errcodes import describe_exit
        what = describe_exit(code)
        self.say(f"\n{colr}finished (exit code {code}){C.RESET}" + (f"  {C.RED}{what}{C.RESET}" if what else ""))
        if what:
            self.say(f"{C.DIM}Press e for the error-code list and what to do.{C.RESET}")
        self.last = a.key

    def preflight(self, cmd: List[str]) -> bool:
        """Before a hardware run: warn if a port the command uses is not listed by the OS.
        A listed port can still fail to open (e.g. a paired Bluetooth COM port whose link is down),
        main.py reports that case itself."""
        found = self.ports()
        used = [p for p in dict.fromkeys((self.cfg.tel_port, self.cfg.motor_port)) if p in cmd]
        missing = [p for p in used if p not in found]
        if not missing:
            return True
        listed = ", ".join(found) if found else "none"
        self.say(f"{C.YELLOW}Port(s) not present: {', '.join(missing)}  (found: {listed}){C.RESET}")
        self.say(f"{C.DIM}Check power / USB / the HC-05 pairing, or fix the numbers in Settings (s).{C.RESET}")
        return self.ask(f"{C.YELLOW}Run anyway? [y/N] {C.RESET}").strip().lower() in ("y", "yes")

    def refresh(self) -> bool:
        """Stop this TERMINUS and start the newest version of the files. Returns True if it restarted
        (the caller must then leave the menu), False if it stayed because the new code is broken."""
        broken = []
        for name in ("index.py", "main.py"):
            path = os.path.join(HERE, name)
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        compile(f.read(), path, "exec")          # syntax check only, writes nothing
                except (SyntaxError, ValueError, OSError) as e:
                    where = f" line {e.lineno}" if getattr(e, "lineno", None) else ""
                    broken.append(f"{name}{where}: {e.msg if isinstance(e, SyntaxError) else e}")
        if broken:
            self.say(f"{C.RED}Not refreshing: the new files do not compile, so this version stays running.{C.RESET}")
            for b in broken:
                self.say(f"  {C.RED}{b}{C.RESET}")
            return False
        self.say(f"{C.CYAN}Stopping this TERMINUS and starting the newest version...{C.RESET}")
        self.restart()
        return True

    def settings(self):
        while True:
            self.say(f"\n  {C.BOLD}{C.WHITE}SETTINGS{C.RESET}")
            for i, (attr, label, _c, _v, hint) in enumerate(SETTINGS, 1):
                self.say(f"   {C.CYAN}{i:>2}{C.RESET}  {label:<36} {C.GREEN}{getattr(self.cfg, attr)}{C.RESET}"
                         f"  {C.DIM}{hint}{C.RESET}")
            pick = self.ask("\nNumber to change (blank = back): ").strip()
            if not pick:
                return
            try:
                attr, label, cast, valid, hint = SETTINGS[int(pick) - 1]
            except (ValueError, IndexError):
                self.say(f"{C.RED}Not a valid choice.{C.RESET}")
                continue
            raw = self.ask(f"{label} [{getattr(self.cfg, attr)}]: ").strip()
            if not raw:
                continue
            try:
                val = cast(raw)
                if not valid(val):
                    raise ValueError
            except (ValueError, TypeError):
                self.say(f"{C.RED}Rejected: {hint}{C.RESET}")
                continue
            setattr(self.cfg, attr, val)
            save_config(self.cfg, self.config_path)
            self.say(f"{C.GREEN}saved{C.RESET}")

    def show_logo(self, scale=None, term_size=None) -> bool:
        """Earth and the rotating satellite. Returns False when the file is missing or the window is too small."""
        from core import logo
        lines = logo.render(color=self.cfg.color, scale=scale, term_size=term_size)
        if not lines:
            self.say(f"{C.DIM}(logo not shown: terminus_logo.txt missing or the window is smaller than 50 x 29){C.RESET}")
            return False
        self.say("")
        for ln in lines:
            self.say(ln)
        return True

    def show_errors(self):
        from core.errcodes import table_lines
        self.say(f"\n  {C.BOLD}{C.WHITE}ERROR CODES{C.RESET}   {C.DIM}the [CODE] in the log line tells you which row to read{C.RESET}")
        for ln in table_lines(self.cfg.color):
            self.say(ln)
        self.say("")

    def show_ports(self):
        found = self.ports()
        if not found:
            self.say(f"{C.YELLOW}No serial ports found (is pyserial installed? is the USB plugged in?).{C.RESET}")
            return
        for p in found:
            mark = (f"  {C.GREEN}<- telemetry{C.RESET}" if p == self.cfg.tel_port else
                    f"  {C.GREEN}<- motor{C.RESET}" if p == self.cfg.motor_port else "")
            self.say(f"   {p}{mark}")
        for name, p in (("telemetry", self.cfg.tel_port), ("motor", self.cfg.motor_port)):
            if p not in found:
                self.say(f"{C.YELLOW}Configured {name} port {p} is not present.{C.RESET}")

    def loop(self):
        while True:
            self.draw()
            choice = self.ask(f"{C.BOLD}TERMINUS>{C.RESET} ").strip().lower()
            if choice in ("q", "quit", "exit"):
                self.say(f"{C.DIM}bye{C.RESET}")
                return
            if choice == "s":
                self.settings()
            elif choice == "p":
                self.show_ports()
                self.ask(f"{C.DIM}Enter to continue...{C.RESET}")
            elif choice == "l":
                self.show_logo()
                self.ask(f"{C.DIM}Enter to continue...{C.RESET}")
            elif choice in ("r", "refresh"):
                if self.refresh():
                    return
                self.ask(f"{C.DIM}Enter to continue...{C.RESET}")
            elif choice == "e":
                self.show_errors()
                self.ask(f"{C.DIM}Enter to continue...{C.RESET}")
            elif choice in BY_KEY:
                self.run_action(BY_KEY[choice])
                self.ask(f"{C.DIM}Enter to return to the menu...{C.RESET}")
            elif choice:
                self.say(f"{C.RED}Unknown choice '{choice}'.{C.RESET}")


def strip_ansi(s: str) -> str:
    import re
    return re.sub(r"\033\[[0-9;]*m", "", s)


def run_process(cmd: List[str], cwd: str = HERE) -> int:
    """Run a child and wait. Ctrl+C reaches the child too (same console), which stops the motor and exits;
    we wait for it instead of dying first and leaving it orphaned."""
    proc = subprocess.Popen(cmd, cwd=cwd)
    interrupted = False
    while True:
        try:
            return proc.wait(timeout=None if not interrupted else 20)
        except KeyboardInterrupt:
            if not interrupted:
                print(f"\n{C.YELLOW}stopping... waiting for the run to shut down{C.RESET}")
                interrupted = True
        except subprocess.TimeoutExpired:
            print(f"{C.RED}run did not exit in 20 s; terminating{C.RESET}")
            proc.terminate()
            return proc.wait()


def restart_process() -> None:
    """Replace this process with a fresh run of the same command so every edited file is re-imported.
    POSIX can swap the process in place; Windows cannot do that cleanly (the console loses its input), so
    there the new copy runs as a child and this one exits with its exit code when it ends."""
    argv = [sys.executable, os.path.abspath(sys.argv[0])] + sys.argv[1:]
    os.environ["TERMINUS_REFRESHED"] = "1"           # the new copy skips the splash screen
    if os.name == "nt":
        sys.exit(run_process(argv, cwd=os.getcwd()))
    os.execv(sys.executable, argv)


def main():
    refreshed = os.environ.pop("TERMINUS_REFRESHED", None)
    cfg = load_config()
    if cfg.color:
        C.enable_windows_ansi()
    try:
        t = Terminus(cfg)
        if cfg.splash and not refreshed and t.show_logo():
            for ln in banner_lines(cfg.color):
                t.say(ln)
            t.ask(f"\n{C.DIM}Enter to continue...{C.RESET}")
        t.loop()
    except (KeyboardInterrupt, EOFError):
        print()


if __name__ == "__main__":
    main()
