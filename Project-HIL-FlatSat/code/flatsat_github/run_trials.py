"""run_trials.py - run a randomized batch of live attack trials, one main.py run per trial.

Plan (default, per cell): control (no attack), freeze, drift at 1/2/5 deg/s, replay with 45/90/178-packet windows
(178 packets is about one full turn at 30 deg/s and 14.8 Hz: the hard case).  Every trial is its own main.py run:
gyro zero-point check, spin-up, 300-packet training, a random number of clean seconds, the attack, then stop.
Trial order is shuffled (seeded) so slow changes in the rig do not line up with one attack type.

Safety:
  * Attack trials on the real rig need --src-approved (the project's attack trials wait for SRC approval).
    Without it the runner only does control runs on hardware, and attack trials on --simulate.
  * It stops the whole batch if a trial ends with a hardware, disconnect or internal error (exit 10/30/other)
    instead of hammering the rig, and prints how to resume.  --resume skips finished trials.
  * Ctrl+C stops the current trial cleanly (main.py stops the motor) and keeps everything finished so far.

Files, under --out (default logs/trials_<time>):  plan.json (the plan, seed and status of every trial),
trial_NNN_<cell>/ {raw.csv, mag.csv, meta.json, run.log}.  Score them with analyze_trials.py.

Examples
    python run_trials.py --simulate --per-cell 1 --pre 5 8 --attack-s 8       # quick dry run, no hardware
    python run_trials.py --tel-port COM3 --motor-port COM5 --control-only --per-cell 5
    python run_trials.py --tel-port COM3 --motor-port COM5 --src-approved --per-cell 10
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from typing import Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))

DEFAULT_DRIFT_RATES = [1.0, 2.0, 5.0]
DEFAULT_REPLAY_WINDOWS = [45, 90, 178]
EXIT_OK = 0


def cell_name(mode: str, param) -> str:
    if mode == "none":
        return "control"
    if mode == "freeze":
        return "freeze"
    if mode == "drift":
        return f"drift_{param:g}dps"
    return f"replay_w{int(param)}"


def build_plan(per_cell: int, drift_rates: List[float], replay_windows: List[int], seed: int,
               pre_range=(20.0, 40.0), attack_s: float = 30.0, control_only: bool = False,
               controls: Optional[int] = None) -> List[dict]:
    """The list of trials, shuffled.  Each trial: id, cell, mode, param, onset (clean seconds), attack_s."""
    rng = random.Random(seed)
    cells = [("none", None)] * 0
    trials: List[dict] = []

    def add(mode, param, n):
        for _ in range(n):
            pre = round(rng.uniform(*pre_range), 1)
            trials.append({"cell": cell_name(mode, param), "mode": mode, "param": param,
                           "pre_s": pre, "attack_s": attack_s if mode != "none" else 0.0})

    add("none", None, per_cell if controls is None else controls)
    if not control_only:
        add("freeze", None, per_cell)
        for r in drift_rates:
            add("drift", r, per_cell)
        for w in replay_windows:
            add("replay", w, per_cell)
    rng.shuffle(trials)
    for i, t in enumerate(trials, 1):
        t["id"] = i
        t["status"] = "pending"
        t["dir"] = f"trial_{i:03d}_{t['cell']}"
    return trials


def trial_command(args, t: dict, out_dir: str) -> List[str]:
    d = os.path.join(out_dir, t["dir"])
    cmd = [sys.executable, os.path.join(HERE, "main.py"), "--headless", "--no-color",
           "--raw-log", os.path.join(d, "raw.csv"), "--trial-meta", os.path.join(d, "meta.json")]
    if args.simulate:
        cmd += ["--rate", str(args.rate)]
    else:
        cmd += ["--port", args.tel_port, "--baud", str(args.baud), "--rate", str(args.rate),
                "--spin", str(args.spin), "--motor-port", args.motor_port,
                "--mag-settle", str(args.mag_settle), "--mag-autocal", str(args.mag_autocal),
                "--mag-log", os.path.join(d, "mag.csv")]
        if os.path.exists(os.path.join(HERE, args.baseline)):
            cmd += ["--mag-check", args.baseline]
    if t["mode"] != "none":
        cmd += ["--attack", t["mode"], "--attack-delay", str(t["pre_s"])]
        if t["mode"] == "drift":
            cmd += ["--drift-rate", str(t["param"])]
        if t["mode"] == "replay":
            cmd += ["--replay-window", str(int(t["param"]))]
        cmd += ["--duration", str(t["pre_s"] + t["attack_s"])]
    else:
        cmd += ["--duration", str(t["pre_s"] + args.control_s)]
    return cmd


def save_plan(path: str, plan: dict):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(plan, f, indent=2)
    os.replace(tmp, path)


def check_permissions(args, plan_trials: List[dict]) -> Optional[str]:
    """Returns an error message when this invocation is not allowed, else None."""
    attacks = [t for t in plan_trials if t["mode"] != "none"]
    if attacks and not args.simulate and not args.src_approved:
        return ("Attack trials on the real rig are blocked: they wait for SRC approval. Run with --control-only "
                "(clean runs) or --simulate, or add --src-approved once approval is in hand.")
    if not args.simulate and (not args.tel_port or not args.motor_port):
        return "Hardware runs need --tel-port and --motor-port (or use --simulate)."
    return None


def run_one(args, t: dict, out_dir: str, log=print) -> int:
    d = os.path.join(out_dir, t["dir"])
    os.makedirs(d, exist_ok=True)
    cmd = trial_command(args, t, out_dir)
    log(f"[trial {t['id']:03d}] {t['cell']}  clean {t['pre_s']:g} s then {t['attack_s']:g} s of attack"
        if t["mode"] != "none" else f"[trial {t['id']:03d}] control  {t['pre_s'] + args.control_s:g} s")
    with open(os.path.join(d, "run.log"), "w") as lf:
        lf.write(" ".join(cmd) + "\n\n")
        lf.flush()
        proc = subprocess.Popen(cmd, cwd=HERE, stdout=lf, stderr=subprocess.STDOUT)
        try:
            return proc.wait()
        except KeyboardInterrupt:
            proc.send_signal(2)         # SIGINT / CTRL_C: main.py stops the motor on its way out
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tel-port"); ap.add_argument("--motor-port")
    ap.add_argument("--baud", type=int, default=9600); ap.add_argument("--rate", type=int, default=15)
    ap.add_argument("--spin", type=float, default=30.0)
    ap.add_argument("--mag-settle", type=float, default=8.0); ap.add_argument("--mag-autocal", type=float, default=15.0)
    ap.add_argument("--baseline", default="baseline.json")
    ap.add_argument("--simulate", action="store_true", help="use the simulator (no hardware)")
    ap.add_argument("--src-approved", action="store_true",
                    help="confirm SRC approval: required for attack trials on the real rig")
    ap.add_argument("--control-only", action="store_true", help="only clean (no-attack) runs")
    ap.add_argument("--per-cell", type=int, default=10, help="trials per attack setting (default 10)")
    ap.add_argument("--controls", type=int, default=None, help="clean runs (default: same as --per-cell)")
    ap.add_argument("--drift-rates", type=float, nargs="+", default=DEFAULT_DRIFT_RATES)
    ap.add_argument("--replay-windows", type=int, nargs="+", default=DEFAULT_REPLAY_WINDOWS)
    ap.add_argument("--pre", type=float, nargs=2, default=[20.0, 40.0], metavar=("MIN", "MAX"),
                    help="clean seconds before the attack, drawn uniformly (default 20 40)")
    ap.add_argument("--attack-s", type=float, default=30.0, help="seconds of attack after the onset")
    ap.add_argument("--control-s", type=float, default=30.0, help="extra clean seconds after --pre in control runs")
    ap.add_argument("--cooldown", type=float, default=5.0, help="seconds between trials")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--resume", default=None, metavar="DIR", help="continue an interrupted batch")
    args = ap.parse_args(argv)

    if args.resume:
        out_dir = args.resume
        with open(os.path.join(out_dir, "plan.json")) as f:
            plan = json.load(f)
    else:
        seed = args.seed if args.seed is not None else int(time.time()) % 100000
        trials = build_plan(args.per_cell, args.drift_rates, args.replay_windows, seed, tuple(args.pre),
                            args.attack_s, args.control_only, args.controls)
        out_dir = args.out or os.path.join(HERE, "logs", time.strftime("trials_%Y%m%d_%H%M%S"))
        plan = {"seed": seed, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "simulate": bool(args.simulate),
                "spin_dps": args.spin, "rate_hz": args.rate, "trials": trials}
    err = check_permissions(args, plan["trials"])
    if err:
        print(err)
        return 20
    os.makedirs(out_dir, exist_ok=True)
    plan_path = os.path.join(out_dir, "plan.json")
    save_plan(plan_path, plan)
    todo = [t for t in plan["trials"] if t["status"] != "done"]
    est_min = sum(t["pre_s"] + (t["attack_s"] or args.control_s) + 50 for t in todo) / 60.0   # ~50 s of set-up each
    print(f"{len(todo)} of {len(plan['trials'])} trials to run, about {est_min:.0f} min.  Output: {out_dir}")

    try:
        for t in todo:
            code = run_one(args, t, out_dir)
            t["exit_code"] = code
            t["status"] = "done" if code == EXIT_OK else "failed"
            save_plan(plan_path, plan)
            if code != EXIT_OK:
                print(f"[trial {t['id']:03d}] ended with exit code {code} "
                      f"({ {10: 'hardware', 20: 'software', 30: 'disconnected'}.get(code, 'unexpected') }); see "
                      f"{os.path.join(out_dir, t['dir'], 'run.log')}.  Stopping the batch. Fix it, then:  "
                      f"python run_trials.py --resume {out_dir} <same port options>")
                return code
            time.sleep(args.cooldown)
    except KeyboardInterrupt:
        save_plan(plan_path, plan)
        print(f"\nInterrupted. Finished trials are kept. Resume with:  python run_trials.py --resume {out_dir}")
        return 130
    print(f"Done. Score it with:  python analyze_trials.py {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
