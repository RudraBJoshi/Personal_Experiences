"""analyze_lag_repeat.py - offline test of a "lag-repeat" detector on recorded trials.

Idea: a replayed packet is bit-identical to a packet W packets earlier, and real sensor noise never repeats
exactly for many packets in a row. So count, for every lag L, the longest run of CONSECUTIVE packets whose
mount-corrected gyro triple equals the triple L packets earlier.  A clean run should give short runs only
(chance matches on the sensor's quantisation lattice); a replay gives a run as long as the replay at lag W.

Read-only on the trial data.  Usage:
    python analyze_lag_repeat.py logs/trials_A logs/trials_B --csv lag_repeat.csv
"""
from __future__ import annotations

import argparse
import glob
import os
import sys

import numpy as np
import pandas as pd

MAX_LAG = 450          # longer than the longest replay window used (178) with a wide margin
KS = (6, 8, 10, 12, 16, 24)


def longest_run(b: np.ndarray) -> tuple:
    """longest run of True in a 1-D bool array -> (length, end_index_of_run)."""
    if not b.any():
        return 0, -1
    x = np.concatenate(([0], b.astype(np.int8), [0]))
    d = np.diff(x)
    starts, ends = np.where(d == 1)[0], np.where(d == -1)[0]
    lens = ends - starts
    j = int(np.argmax(lens))
    return int(lens[j]), int(ends[j] - 1)


def best_over_lags(g: np.ndarray, lo: int, hi: int, max_lag: int = MAX_LAG) -> tuple:
    """Longest run of consecutive matches over lags 1..max_lag using only rows lo..hi (inclusive)."""
    best = (0, 0, -1)
    seg = g[lo:hi + 1]
    for lag in range(1, min(max_lag, len(seg) - 1) + 1):
        eq = np.all(seg[lag:] == seg[:-lag], axis=1)
        n, end = longest_run(eq)
        if n > best[0]:
            best = (n, lag, end + lag)           # end index within seg
    return best[0], best[1], (best[2] + lo if best[2] >= 0 else -1)


def first_reach(g: np.ndarray, lo: int, hi: int, lag: int, k: int) -> int:
    """first row index (absolute) at which a run of k consecutive matches at `lag` completes, else -1."""
    seg = g[lo:hi + 1]
    if lag >= len(seg):
        return -1
    eq = np.all(seg[lag:] == seg[:-lag], axis=1)
    run = 0
    for i, v in enumerate(eq):
        run = run + 1 if v else 0
        if run >= k:
            return lo + i + lag
    return -1


def analyse_trial(d: str) -> dict:
    raw = pd.read_csv(os.path.join(d, "raw.csv"))
    g = raw[["gyro_x", "gyro_y", "gyro_z"]].to_numpy()
    inj = np.where(raw.injected.to_numpy() == 1)[0]
    i0 = int(inj[0]) if len(inj) else len(raw)
    row = dict(dir=os.path.basename(d), rows=len(raw), onset_row=i0 if len(inj) else -1)
    if i0 > 40:
        n, lag, _ = best_over_lags(g, 0, i0 - 1)
        row.update(clean_run=n, clean_lag=lag)
    else:
        row.update(clean_run=0, clean_lag=0)
    if len(inj):
        # search the attack segment, but let the compared row reach back into the clean part (the replay copies
        # packets recorded before the first replayed one)
        n, lag, end = best_over_lags(g, max(0, i0 - MAX_LAG), len(raw) - 1)
        row.update(attack_run=n, attack_lag=lag)
        for k in KS:
            f = first_reach(g, max(0, i0 - MAX_LAG), len(raw) - 1, lag, k) if n >= k else -1
            row[f"delay_k{k}_ms"] = (float(raw.t_ms[f] - raw.t_ms[i0]) if f >= i0 else (np.nan if f < 0 else 0.0))
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--csv", default=None)
    a = ap.parse_args()
    rows = []
    for root in a.roots:
        for d in sorted(glob.glob(os.path.join(root, "trial_*"))):
            if os.path.isdir(d) and os.path.exists(os.path.join(d, "raw.csv")):
                r = analyse_trial(d)
                r["batch"] = os.path.basename(root.rstrip("/\\"))
                rows.append(r)
    df = pd.DataFrame(rows)
    if a.csv:
        df.to_csv(a.csv, index=False)
    print(df.to_string(index=False) if len(df) < 6 else f"{len(df)} trials analysed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
