"""
experiment.py — FlatSat experiment harness
===========================================
Automates the 30-trial experiment suite for each attack mode.
Collects detection latency, false positive rate, and generates
ROC curves comparing physics-based CUSUM vs simple threshold detection.

Usage:
    python -m testing_protocols.experiment --mode drift --trials 30
    python -m testing_protocols.experiment --all --trials 30
"""

import argparse
import random
import time
import logging
import json
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")  # headless
import matplotlib.pyplot as plt
from sklearn.metrics import roc_curve, auc

from core.attack_injector import AttackInjector, AttackMode
from core.physics import PhysicsEngine
from core.ekf import EKF
from core.detector import AnomalyDetector
from testing_protocols.simulator import Simulator

log = logging.getLogger(__name__)


# ── trial result ───────────────────────────────────────────────────────────────
@dataclass
class TrialResult:
    trial_id       : int
    attack_mode    : str
    attack_onset_ms: int          # when attack started
    detected       : bool         # did any alert fire?
    latency_ms     : Optional[int]  # ms from attack onset to first alert
    false_positives: int          # alerts before attack onset
    total_packets  : int
    cusum_detected : bool
    iforest_detected: bool


# ── simple threshold detector (baseline for ROC comparison) ───────────────────
class ThresholdDetector:
    """Fires when residual exceeds a fixed threshold — naive baseline."""
    def __init__(self, threshold: float = 3.0):
        self.threshold = threshold

    def update(self, residual_deg: float, timestamp_ms: int):
        return residual_deg > self.threshold


# ── single trial runner ────────────────────────────────────────────────────────
def run_trial(
    trial_id         : int,
    attack_mode      : AttackMode,
    onset_offset_ms  : int,           # packets before attack starts
    n_packets        : int = 500,
    rate_hz          : int = 100,
    clean_train_pkts : int = 300,
    seed             : Optional[int] = None,
) -> TrialResult:
    """
    Run one trial:
    1. Stream clean packets to train detector and warm up physics
    2. Inject attack at onset_offset_ms
    3. Record detection latency and false positives
    """
    if seed is not None:
        random.seed(seed)
        np.random.seed(seed)

    sim      = Simulator(motion="spin_z", rate_hz=rate_hz, realtime=False, seed=seed)
    injector = AttackInjector()
    physics  = PhysicsEngine(dt=1.0/rate_hz)
    ekf      = EKF()
    detector = AnomalyDetector()

    # ── phase 1: collect clean data for training ──────────────────────────────
    clean_residuals = []
    for pkt in sim.stream(max_packets=clean_train_pkts):
        q_est = ekf.update(pkt)
        result = physics.update(pkt)
        if result.initialized:
            clean_residuals.append(result.residual_deg)

    if not clean_residuals:
        raise RuntimeError("No clean residuals collected — check simulator")

    detector.train(clean_residuals)
    physics.reset()
    ekf.reset()
    injector.set_mode("none")

    # ── phase 2: run trial with attack at random onset ────────────────────────
    # onset_offset_ms is relative to the start of the TEST phase, not t=0.
    # After training, sim._t_ms has advanced to (clean_train_pkts * dt_ms).
    # Record that baseline so onset comparison is against the test-phase clock.
    test_phase_start_ms = sim._t_ms
    onset_ts            = test_phase_start_ms + onset_offset_ms

    attack_started   = False
    fp_count         = 0
    first_alert      : Optional[int] = None
    total_packets    = 0
    cusum_detected   = False
    iforest_detected = False

    for pkt in sim.stream(max_packets=n_packets):
        # inject attack at onset
        if not attack_started and pkt.timestamp_ms >= onset_ts:
            injector.set_mode(attack_mode)
            detector.set_attack_start(pkt.timestamp_ms)
            attack_started = True
            log.debug(f"Trial {trial_id}: attack {attack_mode} started at t={pkt.timestamp_ms}ms")

        spoofed = injector.process(pkt)

        q_est  = ekf.update(spoofed)
        result = physics.update(spoofed)

        if not result.initialized:
            continue

        alert = detector.update(result.residual_deg, spoofed.timestamp_ms)
        total_packets += 1

        if alert.triggered:
            if not attack_started:
                fp_count += 1   # alert fired before attack onset
            elif first_alert is None:
                first_alert      = alert.timestamp_ms
                cusum_detected   = alert.cusum_triggered
                iforest_detected = alert.iforest_triggered

    detected = first_alert is not None
    # Use the latency already computed by the detector (set_attack_start records
    # the exact onset timestamp, so alert.latency_ms is ground-truth latency).
    # Do NOT compute first_alert - onset_ts: onset_ts is an absolute ms value
    # while latency should be measured from when the attack actually triggered.
    latency = detector.first_alert.latency_ms if detected else None

    return TrialResult(
        trial_id        = trial_id,
        attack_mode     = attack_mode,
        attack_onset_ms = onset_ts,
        detected        = detected,
        latency_ms      = latency,
        false_positives = fp_count,
        total_packets   = total_packets,
        cusum_detected  = cusum_detected,
        iforest_detected= iforest_detected,
    )


# ── multi-trial runner ─────────────────────────────────────────────────────────
def run_experiment(
    attack_mode : AttackMode,
    n_trials    : int = 30,
    rate_hz     : int = 100,
    output_dir  : str = "results",
) -> pd.DataFrame:
    """
    Run n_trials for a given attack mode with randomized onset times.
    Returns a DataFrame of TrialResults.
    """
    Path(output_dir).mkdir(exist_ok=True)
    results = []

    log.info(f"Running {n_trials} trials for mode: {attack_mode}")
    for i in range(n_trials):
        # Randomize onset between 1s and 3s
        onset_ms = random.randint(1000, 3000)
        seed     = random.randint(0, 99999)

        result = run_trial(
            trial_id        = i,
            attack_mode     = attack_mode,
            onset_offset_ms = onset_ms,
            n_packets       = 600,
            rate_hz         = rate_hz,
            seed            = seed,
        )
        results.append(asdict(result))
        log.info(
            f"  Trial {i+1:2d}/{n_trials}: detected={result.detected} "
            f"latency={result.latency_ms}ms  FP={result.false_positives}"
        )

    df = pd.DataFrame(results)

    # Save CSV
    csv_path = f"{output_dir}/{attack_mode}_results.csv"
    df.to_csv(csv_path, index=False)
    log.info(f"Saved results to {csv_path}")

    return df


# ── ROC curve generation ───────────────────────────────────────────────────────
def generate_roc_curves(output_dir: str = "results"):
    """
    Generate ROC curves for all three attack modes comparing
    physics-based CUSUM vs simple threshold detection.
    Saves PNG to output_dir/roc_curves.png
    """
    import warnings
    warnings.filterwarnings("ignore")

    fig, axes = plt.subplots(1, 3, figsize=(15, 5))
    fig.suptitle("ROC Curves: Physics-Based CUSUM vs Threshold Detection", fontsize=13)

    modes = ["freeze", "drift", "replay"]

    for ax, mode in zip(axes, modes):
        # Simulate a sweep of thresholds and collect TP/FP rates
        cusum_tprs, cusum_fprs = [], []
        thresh_tprs, thresh_fprs = [], []

        for trial_thresh in np.linspace(0.1, 15.0, 50):
            tp_cusum = fp_cusum = tp_thresh = fp_thresh = 0
            total_pos = total_neg = 0

            for _ in range(20):   # 20 quick trials per threshold point
                onset_ms = random.randint(1000, 2000)
                sim     = Simulator(motion="spin_z", rate_hz=100, realtime=False)
                inj     = AttackInjector()
                phys    = PhysicsEngine(dt=0.01)
                ekf_    = EKF()
                cusum   = __import__("core.detector", fromlist=["CUSUMDetector"]).CUSUMDetector(
                            k=0.5, threshold=trial_thresh)
                thresh  = ThresholdDetector(threshold=trial_thresh)

                attack_started = False
                for pkt in sim.stream(max_packets=400):
                    if not attack_started and pkt.timestamp_ms >= onset_ms:
                        inj.set_mode(mode)
                        attack_started = True
                    sp = inj.process(pkt)
                    ekf_.update(sp)
                    res = phys.update(sp)
                    if not res.initialized:
                        continue
                    r = res.residual_deg
                    label = 1 if attack_started else 0
                    if label == 1:
                        total_pos += 1
                        _, c_hit = cusum.update(r)
                        t_hit = thresh.update(r, sp.timestamp_ms)
                        if c_hit: tp_cusum += 1
                        if t_hit: tp_thresh += 1
                    else:
                        total_neg += 1
                        _, c_hit = cusum.update(r)
                        t_hit = thresh.update(r, sp.timestamp_ms)
                        if c_hit: fp_cusum += 1
                        if t_hit: fp_thresh += 1

            if total_pos > 0 and total_neg > 0:
                cusum_tprs.append(tp_cusum / total_pos)
                cusum_fprs.append(fp_cusum / total_neg)
                thresh_tprs.append(tp_thresh / total_pos)
                thresh_fprs.append(fp_thresh / total_neg)

        if cusum_fprs:
            cusum_auc  = auc(sorted(cusum_fprs), [t for _, t in sorted(zip(cusum_fprs, cusum_tprs))])
            thresh_auc = auc(sorted(thresh_fprs), [t for _, t in sorted(zip(thresh_fprs, thresh_tprs))])

            ax.plot(sorted(cusum_fprs),
                    [t for _, t in sorted(zip(cusum_fprs, cusum_tprs))],
                    'b-o', markersize=3, label=f'CUSUM (AUC={cusum_auc:.3f})')
            ax.plot(sorted(thresh_fprs),
                    [t for _, t in sorted(zip(thresh_fprs, thresh_tprs))],
                    'r--s', markersize=3, label=f'Threshold (AUC={thresh_auc:.3f})')
            ax.plot([0,1],[0,1],'k--',alpha=.3)
            ax.set_xlabel('False Positive Rate')
            ax.set_ylabel('True Positive Rate')
            ax.set_title(f'Attack: {mode.upper()}')
            ax.legend(fontsize=9)
            ax.grid(True, alpha=.3)
            ax.set_xlim(0,1); ax.set_ylim(0,1)

    plt.tight_layout()
    out_path = f"{output_dir}/roc_curves.png"
    plt.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close()
    log.info(f"ROC curves saved to {out_path}")
    return out_path


# ── summary stats ──────────────────────────────────────────────────────────────
def print_summary(df: pd.DataFrame):
    mode = df['attack_mode'].iloc[0]
    detected = df['detected']
    latencies = df.loc[detected, 'latency_ms'].dropna()

    print(f"\n{'='*50}")
    print(f"Attack mode:      {mode}")
    print(f"Trials:           {len(df)}")
    print(f"Detection rate:   {detected.mean()*100:.1f}%")
    if len(latencies):
        print(f"Latency mean:     {latencies.mean():.0f} ms")
        print(f"Latency std:      {latencies.std():.0f} ms")
        print(f"Latency median:   {latencies.median():.0f} ms")
    fp_rate = df['false_positives'].sum() / df['total_packets'].sum()
    print(f"False positive rate: {fp_rate*100:.2f}%")
    print(f"CUSUM detections: {df['cusum_detected'].sum()}")
    print(f"IForest detections: {df['iforest_detected'].sum()}")


# ── CLI entry point ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    parser = argparse.ArgumentParser(description="FlatSat experiment harness")
    parser.add_argument("--mode",   choices=["freeze","drift","replay"], default="drift")
    parser.add_argument("--all",    action="store_true", help="Run all 3 modes")
    parser.add_argument("--trials", type=int, default=30)
    parser.add_argument("--roc",    action="store_true", help="Generate ROC curves")
    parser.add_argument("--outdir", default="results")
    args = parser.parse_args()

    modes = ["freeze","drift","replay"] if args.all else [args.mode]
    all_dfs = []

    for mode in modes:
        df = run_experiment(mode, n_trials=args.trials, output_dir=args.outdir)
        print_summary(df)
        all_dfs.append(df)

    if args.roc:
        print("\nGenerating ROC curves...")
        generate_roc_curves(args.outdir)
        print("Done.")
