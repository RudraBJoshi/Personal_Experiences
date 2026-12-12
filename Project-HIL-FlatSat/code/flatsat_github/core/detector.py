"""
detector.py — Anomaly detection: CUSUM + Isolation Forest
==========================================================
Two complementary detectors operating on the quaternion residual
time series produced by the physics engine.

CUSUM (primary):
    Cumulative sum statistic. Sensitive to slow monotonic drift.
    Sₙ = max(0, Sₙ₋₁ + residualₙ − k)
    Alert when Sₙ > threshold T.

Isolation Forest (secondary ML corroboration):
    Trained on clean residual data. Flags statistical outliers.
    Combined alert fires when EITHER detector triggers.

Usage:
    detector = AnomalyDetector()

    # Train on clean data (mode="none")
    clean_residuals = [r.residual_deg for r in clean_results]
    detector.train(clean_residuals)

    # Run detection
    for result in physics_results:
        alert = detector.update(result.residual_deg)
        if alert.triggered:
            print(f"Intrusion detected at {alert.timestamp_ms}ms")
"""

import math
import numpy as np
from dataclasses import dataclass, field
from typing import Optional
from sklearn.ensemble import IsolationForest


# ── alert dataclass ────────────────────────────────────────────────────────────
@dataclass
class DetectionAlert:
    timestamp_ms   : int
    residual_deg   : float
    cusum_stat     : float
    triggered      : bool
    cusum_triggered: bool
    iforest_triggered: bool
    cusum_threshold: float
    latency_ms     : Optional[int] = None   # filled in by experiment harness


# ── CUSUM detector ─────────────────────────────────────────────────────────────
class CUSUMDetector:
    """
    One-sided CUSUM for detecting upward shift in residual magnitude.

    Parameters
    ----------
    k : float
        Slack parameter (degrees). Controls sensitivity vs false positive rate.
        Typical value: ~0.5–1.5× the clean residual mean.
    threshold : float
        Alert threshold T (degrees). CUSUM stat must exceed this to trigger.
    """

    def __init__(self, k: float = 0.5, threshold: float = 5.0):
        self.k         = k
        self.threshold = threshold
        self._S        = 0.0    # CUSUM statistic
        self.history   : list[float] = []

    def update(self, residual: float) -> tuple[float, bool]:
        """
        Update CUSUM with one residual value.
        Returns (S_n, triggered).
        """
        self._S = max(0.0, self._S + residual - self.k)
        self.history.append(self._S)
        return self._S, self._S > self.threshold

    def reset(self):
        self._S = 0.0
        self.history.clear()

    def tune(self, clean_residuals: list[float], false_positive_budget: float = 0.01):
        """
        Auto-tune k and threshold from clean residual data.
        k = mean + 0.5*std
        threshold = mean + z*std  where z comes from the FP budget
        """
        arr  = np.array(clean_residuals)
        mu   = float(np.mean(arr))
        std  = float(np.std(arr))
        self.k = mu + 0.5 * std

        # threshold: z-score from false positive budget
        from scipy.stats import norm as _norm
        z = _norm.ppf(1 - false_positive_budget)
        self.threshold = mu + z * std

        return {"k": self.k, "threshold": self.threshold, "mu": mu, "std": std}

    def tune_from_runs(
        self,
        clean_runs          : list,
        k                   : Optional[float] = None,
        false_alarm_per_run : float = 0.05,
        margin              : float = 1.1,
    ) -> dict:
        """
        Tune k and T from the distribution of the CUSUM statistic itself.

        tune() sets T from the mean and std of the RAW residual, which says
        nothing about how large S_n gets on a clean run.  Here the clean runs
        are replayed through the CUSUM recursion
            S_n = max(0, S_{n-1} + r_n - k)
        and T is the (1 - false_alarm_per_run) quantile of the per-run
        maximum of S_n, times `margin`.  So T is chosen for a target
        false-alarm probability PER RUN, which is what the experiment reports.

        clean_runs : list of residual sequences (deg), one per clean run
                     (at least 20 runs are required).
        k          : slack in degrees; default = mean + 0.5 std of all clean residuals.
        """
        runs = [np.asarray(r, dtype=float) for r in clean_runs if len(r) > 1]
        if len(runs) < 20:
            raise ValueError(f"need at least 20 clean runs, got {len(runs)}")
        if not (0.0 < false_alarm_per_run < 1.0):
            raise ValueError("false_alarm_per_run must be in (0, 1)")
        allr = np.concatenate(runs)
        mu, std = float(allr.mean()), float(allr.std())
        if k is None:
            k = mu + 0.5 * std
        maxima = []
        for r in runs:
            S, m = 0.0, 0.0
            for x in r:
                S = max(0.0, S + float(x) - k)
                if S > m:
                    m = S
            maxima.append(m)
        T = float(np.quantile(maxima, 1.0 - false_alarm_per_run)) * margin
        T = max(T, 1e-6)
        self.k, self.threshold = float(k), T
        return {"k": self.k, "threshold": T, "mu": mu, "std": std,
                "runs": len(runs), "max_S_median": float(np.median(maxima)),
                "max_S_max": float(np.max(maxima))}

    def tune_sigmas(self, clean_residuals: list, k_sigmas: float = 4.0, t_sigmas: float = 6.0,
                    sigma_floor_deg: float = 0.05) -> dict:
        """
        Set k and T from the clean residual's own mean and spread:  k = mu + k_sigmas*sd,  T = t_sigmas*sd.

        tune() puts k only 0.5 sd above the mean, so ANY small shift between the training window and later
        data makes S_n climb forever (the mean of a non-negative angle is never exactly stable).  A wider
        slack keeps S_n at zero on clean data; a real attack moves the residual by many degrees per
        packet and still crosses T within a packet or two.  The spread has a floor so a noise-free source
        (the simulator) cannot give T = 0.
        Values were picked on the two clean live spin runs of 2026-11-20 (0 false alarms in 2,061 packets);
        tune_from_runs() with 20+ clean runs replaces them.
        """
        arr = np.asarray(clean_residuals, dtype=float)
        if arr.size < 2:
            raise ValueError("need at least 2 clean residuals")
        mu, sd = float(arr.mean()), max(float(arr.std()), float(sigma_floor_deg))
        self.k = mu + float(k_sigmas) * sd
        self.threshold = float(t_sigmas) * sd
        return {"k": self.k, "threshold": self.threshold, "mu": mu, "std": sd}

    @property
    def stat(self) -> float:
        return self._S


# ── Isolation Forest detector ──────────────────────────────────────────────────
class IForestDetector:
    """
    Isolation Forest trained on clean residual features.
    Features: [residual, rolling_mean_5, rolling_std_5]
    """

    def __init__(
        self,
        contamination : float = 0.01,
        n_estimators  : int   = 100,
        window        : int   = 5,
    ):
        self._model       = IsolationForest(
            contamination=contamination,
            n_estimators=n_estimators,
            random_state=42,
        )
        self._trained     = False
        self._window      = window
        self._buf         : list[float] = []

    def _features(self, residual: float) -> np.ndarray:
        self._buf.append(residual)
        if len(self._buf) > self._window:
            self._buf.pop(0)
        buf = np.array(self._buf)
        return np.array([
            residual,
            float(np.mean(buf)),
            float(np.std(buf)) if len(buf) > 1 else 0.0,
        ]).reshape(1, -1)

    def train(self, clean_residuals: list[float]):
        """Train on a list of clean residual values."""
        features = []
        self._buf = []
        for r in clean_residuals:
            features.append(self._features(r).flatten())
        self._model.fit(np.array(features))
        self._trained = True
        self._buf = []

    def predict(self, residual: float) -> bool:
        """Returns True if anomalous."""
        if not self._trained:
            return False
        feat = self._features(residual)
        return self._model.predict(feat)[0] == -1

    def reset(self):
        self._buf = []


# ── combined anomaly detector ──────────────────────────────────────────────────
class AnomalyDetector:
    """
    Combines CUSUM and Isolation Forest.
    Alert fires when EITHER detector triggers.

    Parameters
    ----------
    cusum_k : float
        CUSUM slack. Auto-tuned if train() is called.
    cusum_threshold : float
        CUSUM alert threshold. Auto-tuned if train() is called.
    iforest_contamination : float
        Expected fraction of anomalies (for IF training).
    """

    def __init__(
        self,
        cusum_k               : float = 0.5,
        cusum_threshold       : float = 5.0,
        iforest_contamination : float = 0.01,
        iforest_gate_sigmas   : Optional[float] = None,
    ):
        """
        iforest_gate_sigmas : when set, an Isolation Forest hit only counts once the residual is also
            more than this many standard deviations above the clean mean (10 in the pipeline: clean residuals reach
            6.4 sd above a 20 s training window).  On that window the
            forest flagged 6-9 % of clean packets (runs of up to 23 in a row), so by itself it cannot be
            an alarm; gated, it still fires on any real jump.  None (default) = the original behaviour.
        """
        self.cusum   = CUSUMDetector(k=cusum_k, threshold=cusum_threshold)
        self.iforest = IForestDetector(contamination=iforest_contamination)
        self._gate_sigmas = iforest_gate_sigmas
        self._gate_level  : Optional[float] = None
        self._attack_start_ts : Optional[int] = None
        self.alerts  : list[DetectionAlert]   = []

    def _set_gate(self, mu: float, sd: float):
        if self._gate_sigmas is not None:
            self._gate_level = float(mu) + float(self._gate_sigmas) * float(sd)

    def train(self, clean_residuals: list[float], fp_budget: float = 0.01,
              k_sigmas: Optional[float] = None, t_sigmas: Optional[float] = None):
        """
        Tune CUSUM params and train Isolation Forest on clean residuals.
        Call this before running detection.

        k_sigmas / t_sigmas (both optional, given together): use CUSUMDetector.tune_sigmas() instead of
        the false-positive-budget rule.
        """
        if k_sigmas is not None and t_sigmas is not None:
            tuning = self.cusum.tune_sigmas(clean_residuals, k_sigmas, t_sigmas)
        else:
            tuning = self.cusum.tune(clean_residuals, fp_budget)
        self.iforest.train(clean_residuals)
        self._set_gate(tuning["mu"], tuning["std"])
        return tuning

    def train_from_runs(self, clean_runs: list, false_alarm_per_run: float = 0.05):
        """
        Like train(), but tunes the CUSUM from the distribution of its own
        statistic over several clean runs (see CUSUMDetector.tune_from_runs)
        and trains the Isolation Forest on all clean residuals together.
        """
        tuning = self.cusum.tune_from_runs(clean_runs, false_alarm_per_run=false_alarm_per_run)
        flat = [float(x) for r in clean_runs for x in r]
        self.iforest.train(flat)
        self._set_gate(tuning["mu"], tuning["std"])
        return tuning

    def set_attack_start(self, timestamp_ms: int):
        """Tell the detector when the attack began (for latency measurement)."""
        self._attack_start_ts = timestamp_ms

    def update(self, residual_deg: float, timestamp_ms: int) -> DetectionAlert:
        """
        Feed one residual value.
        Returns a DetectionAlert (triggered=True means alert fires).
        """
        cusum_stat, cusum_hit = self.cusum.update(residual_deg)
        iforest_hit           = self.iforest.predict(residual_deg)
        if iforest_hit and self._gate_level is not None and residual_deg <= self._gate_level:
            iforest_hit = False        # a forest hit inside the clean range is not an alarm (see __init__)
        triggered             = cusum_hit or iforest_hit

        latency = None
        if triggered and self._attack_start_ts is not None:
            latency = timestamp_ms - self._attack_start_ts

        alert = DetectionAlert(
            timestamp_ms      = timestamp_ms,
            residual_deg      = residual_deg,
            cusum_stat        = cusum_stat,
            triggered         = triggered,
            cusum_triggered   = cusum_hit,
            iforest_triggered = iforest_hit,
            cusum_threshold   = self.cusum.threshold,
            latency_ms        = latency,
        )
        self.alerts.append(alert)
        return alert

    def reset(self):
        """Reset between experiments (keep trained models, clear all state)."""
        self.cusum.reset()
        self.iforest.reset()
        self._attack_start_ts = None
        self.alerts.clear()   # clear accumulated alerts so per-experiment metrics are clean

    @property
    def trigger_rate(self) -> float:
        """
        Fraction of all processed packets that triggered an alert.
        This is the overall alert rate, not the false positive rate.
        True FPR requires ground-truth knowledge of attack onset — use the
        experiment harness (experiment.py) which tracks pre-onset alerts.
        """
        if not self.alerts:
            return 0.0
        triggered = sum(1 for a in self.alerts if a.triggered)
        return triggered / len(self.alerts)

    # Keep old name as alias so existing code doesn't break, but mark deprecated
    @property
    def false_positive_rate(self) -> float:
        """Deprecated alias for trigger_rate. Use trigger_rate instead."""
        return self.trigger_rate

    @property
    def first_alert(self) -> Optional[DetectionAlert]:
        """First alert that fired (triggered=True), or None."""
        for a in self.alerts:
            if a.triggered:
                return a
        return None
