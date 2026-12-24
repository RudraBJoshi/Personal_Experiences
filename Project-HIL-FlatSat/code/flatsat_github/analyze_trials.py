"""analyze_trials.py - score a batch made by run_trials.py (or any folder of trial_*/ dirs).

Per trial it reads raw.csv (physics detector: `alert`, `injected`), meta.json (attack onset, settings) and, if present,
mag.csv (mag-vs-gyro alarm).  A trial counts as DETECTED when the detector alerts at or after the first attacked
packet, and the DELAY is measured from that packet (the first row with injected=1 at/after the onset), not from the
planned onset: a replay of a clean loop has no effect until the loop starts differing from live data.
An alert BEFORE the first attacked packet is a FALSE ALARM (and does not count as a detection).
Control runs (no attack) give the false-alarm rate per clean minute.

Per cell: n, detected, rate with a Wilson 95% interval, median and p90 delay, for the physics detector, the
mag-vs-gyro alarm and either one (combined).

    python analyze_trials.py logs/trials_20261125_101500            # table
    python analyze_trials.py DIR --csv results.csv --json results.json
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import os
import sys
from collections import defaultdict
from typing import Dict, List, Optional


def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def percentile(xs: List[float], q: float) -> float:
    if not xs:
        return float("nan")
    s = sorted(xs)
    if len(s) == 1:
        return s[0]
    pos = q * (len(s) - 1)
    lo = int(math.floor(pos)); hi = int(math.ceil(pos))
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _f(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def score_trial(trial_dir: str) -> Optional[dict]:
    """One trial -> dict of facts, or None when the folder has no usable raw.csv."""
    raw_p = os.path.join(trial_dir, "raw.csv")
    meta_p = os.path.join(trial_dir, "meta.json")
    if not os.path.exists(raw_p):
        return None
    rows = read_csv(raw_p)
    if len(rows) < 20:
        return None
    meta = json.load(open(meta_p)) if os.path.exists(meta_p) else {}
    mode = meta.get("attack_mode", "none")
    params = meta.get("attack_params", {}) or {}
    t = [_f(r["t_ms"], 0.0) for r in rows]
    alert = [int(_f(r["alert"], 0)) for r in rows]
    inj = [int(_f(r["injected"], 0)) for r in rows]
    onset = meta.get("onset_ms")
    # first attacked packet: first injected=1 at or after the planned onset
    first_eff = None
    if mode != "none":
        for ti, ij in zip(t, inj):
            if ij and (onset is None or ti >= onset - 1):
                first_eff = ti
                break
    dur_s = (t[-1] - t[0]) / 1000.0
    out = {"dir": os.path.basename(trial_dir), "mode": mode,
           "param": (params.get("drift_rate_deg_s") if mode in ("drift", "drift_consistent")
                     else params.get("replay_window") if mode == "replay" else None),
           "onset_ms": onset, "effect_ms": first_eff, "duration_s": dur_s, "packets": len(rows)}
    # physics detector
    clean_end = (first_eff if first_eff is not None else (t[-1] + 1))
    out["phys_false_alarm_packets"] = sum(1 for ti, a in zip(t, alert) if a and ti < clean_end)
    clean_s = (min(clean_end, t[-1]) - t[0]) / 1000.0
    out["clean_s"] = max(clean_s, 0.0)
    out["phys_delay_ms"] = None
    if first_eff is not None:
        for ti, a in zip(t, alert):
            if a and ti >= first_eff:
                out["phys_delay_ms"] = ti - first_eff
                break
    # mag-vs-gyro alarm
    mag_p = os.path.join(trial_dir, "mag.csv")
    out["has_mag"] = os.path.exists(mag_p)
    out["mag_false_alarm_packets"] = 0
    out["mag_delay_ms"] = None
    if out["has_mag"]:
        mrows = read_csv(mag_p)
        for r in mrows:
            ti = _f(r["t_ms"]); a = int(_f(r.get("alarm"), 0))
            if not a or ti is None:
                continue
            if first_eff is None or ti < first_eff:
                out["mag_false_alarm_packets"] += 1
            elif out["mag_delay_ms"] is None:
                out["mag_delay_ms"] = ti - first_eff
    # combined: earliest of the two
    d = [x for x in (out["phys_delay_ms"], out["mag_delay_ms"]) if x is not None]
    out["any_delay_ms"] = min(d) if d else None
    return out


def cell_key(r: dict) -> str:
    m, p = r["mode"], r["param"]
    if m == "none":
        return "control"
    if m == "freeze":
        return "freeze"
    if m == "drift":
        return f"drift_{p:g}dps"
    if m == "drift_consistent":
        return f"cdrift_{p:g}dps"
    return f"replay_w{int(p)}"


def summarize(results: List[dict]) -> List[dict]:
    cells: Dict[str, List[dict]] = defaultdict(list)
    for r in results:
        cells[cell_key(r)].append(r)
    out = []
    for name in sorted(cells, key=lambda k: (k != "control", k)):
        rs = cells[name]
        n = len(rs)
        row = {"cell": name, "n": n}
        if name == "control":
            mins = sum(r["clean_s"] for r in rs) / 60.0
            fa_p = sum(r["phys_false_alarm_packets"] for r in rs)
            fa_m = sum(r["mag_false_alarm_packets"] for r in rs)
            runs_fa_p = sum(1 for r in rs if r["phys_false_alarm_packets"] > 0)
            runs_fa_m = sum(1 for r in rs if r["mag_false_alarm_packets"] > 0)
            row.update({"clean_min": round(mins, 2), "runs_with_phys_alert": runs_fa_p,
                        "runs_with_mag_alarm": runs_fa_m,
                        "phys_false_alarm_runs_per_min": round(runs_fa_p / mins, 3) if mins else None,
                        "mag_false_alarm_runs_per_min": round(runs_fa_m / mins, 3) if mins else None,
                        "phys_alert_packets": fa_p, "mag_alarm_packets": fa_m})
        else:
            # a detection requires no false alarm before the effect started
            for label, dkey, fkey in (("phys", "phys_delay_ms", "phys_false_alarm_packets"),
                                      ("mag", "mag_delay_ms", "mag_false_alarm_packets"),
                                      ("any", "any_delay_ms", None)):
                det = [r for r in rs if r[dkey] is not None]
                k = len(det)
                lo, hi = wilson(k, n)
                delays = [r[dkey] / 1000.0 for r in det]
                row[f"{label}_detected"] = k
                row[f"{label}_rate"] = round(k / n, 3) if n else None
                row[f"{label}_ci95"] = [round(lo, 3), round(hi, 3)]
                row[f"{label}_median_s"] = round(percentile(delays, 0.5), 2) if delays else None
                row[f"{label}_p90_s"] = round(percentile(delays, 0.9), 2) if delays else None
            row["pre_attack_false_alarm_trials"] = sum(1 for r in rs if r["phys_false_alarm_packets"] or r["mag_false_alarm_packets"])
        out.append(row)
    return out


def fmt_table(summary: List[dict]) -> str:
    lines = []
    ctrl = [s for s in summary if s["cell"] == "control"]
    att = [s for s in summary if s["cell"] != "control"]
    if ctrl:
        c = ctrl[0]
        lines.append(f"CLEAN RUNS: {c['n']} runs, {c['clean_min']} min.  Physics alerts in {c['runs_with_phys_alert']} runs "
                     f"({c['phys_false_alarm_runs_per_min']}/min); mag alarms in {c['runs_with_mag_alarm']} runs "
                     f"({c['mag_false_alarm_runs_per_min']}/min).")
        lines.append("")
    if att:
        hdr = f"{'attack':<14}{'n':>3}  {'physics':^26}  {'mag-vs-gyro':^26}  {'either':^26}  false"
        sub = f"{'':<14}{'':>3}  {'det  rate [95% CI]  med/p90 s':^26}  {'det  rate [95% CI]  med/p90 s':^26}  {'det  rate [95% CI]  med/p90 s':^26}  alarms"
        lines += [hdr, sub, "-" * len(hdr)]
        for s in att:
            def cellfmt(p):
                lo, hi = s[f"{p}_ci95"]
                med, p90 = s[f"{p}_median_s"], s[f"{p}_p90_s"]
                md = "-" if med is None else f"{med:.2f}/{p90:.2f}"
                return f"{s[p + '_detected']:>2}/{s['n']:<2} {s[p + '_rate'] * 100:>3.0f}% [{lo * 100:.0f}-{hi * 100:.0f}] {md}"
            lines.append(f"{s['cell']:<14}{s['n']:>3}  {cellfmt('phys'):<26}  {cellfmt('mag'):<26}  {cellfmt('any'):<26}  {s['pre_attack_false_alarm_trials']}")
    return "\n".join(lines)


def unfinished_trials(root: str) -> List[str]:
    """Trial folders that run_trials.py did not finish (interrupted, failed, running, pending) according to
    plan.json.  Empty when there is no plan.json (a hand-made folder of trial_*/ dirs: everything is scored)."""
    try:
        plan = json.load(open(os.path.join(root, "plan.json")))
        return sorted(t["dir"] for t in plan["trials"] if t.get("status") != "done")
    except (OSError, ValueError, KeyError, TypeError):
        return []


def load_all(root: str) -> List[dict]:
    """Scores the finished trials.  With a plan.json only trials marked 'done' count: a trial that was stopped
    with Ctrl+C or failed still has a meta.json and raw.csv, and a truncated run would be scored as a miss."""
    skip = set(unfinished_trials(root))
    dirs = sorted(d for d in glob.glob(os.path.join(root, "trial_*"))
                  if os.path.isdir(d) and os.path.basename(d) not in skip)
    if not dirs and os.path.exists(os.path.join(root, "raw.csv")):
        dirs = [root]
    results = []
    for d in dirs:
        r = score_trial(d)
        if r:
            results.append(r)
    return results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", help="batch folder (contains trial_*/)")
    ap.add_argument("--csv", help="write per-trial rows here")
    ap.add_argument("--json", help="write the per-cell summary here")
    args = ap.parse_args(argv)
    results = load_all(args.root)
    skipped = [d for d in unfinished_trials(args.root) if os.path.isdir(os.path.join(args.root, d))]
    if skipped:
        print(f"NOTE: {len(skipped)} unfinished trial(s) are not scored (interrupted/failed/not done): "
              f"{', '.join(skipped[:6])}{' ...' if len(skipped) > 6 else ''}")
    if not results:
        print("No scored trials found under", args.root)
        return 1
    summary = summarize(results)
    print(fmt_table(summary))
    if args.csv:
        keys = sorted({k for r in results for k in r})
        with open(args.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader(); w.writerows(results)
    if args.json:
        json.dump(summary, open(args.json, "w"), indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
