"""
test_patches.py - tests for the limitation patches
==================================================
  1. CUSUM threshold tuned from the distribution of the CUSUM statistic (tune_from_runs)
  2. EKF magnetometer health gate
  3. PhysicsEngine omega_rule ("previous" leaves a permanent offset after a speed change)
  4. CommandedMotionPredictor: independent of the reported gyro
         - clean residual is small after calibration
         - freeze / drift / replay are detected
         - a CONSISTENT spoof (gyro and quaternion edited together) is invisible to gyro
           integration but caught by the commanded-motion predictor
         - documented blind spot: a replay of exactly N whole turns

Plant used by the tests: a plate that ramps at 90 deg/s^2 to 30 deg/s (body wz = -30),
gyro with bias (-0.046, 0.029, -0.049) deg/s, 0.15 % scale error, 0.04 deg/s noise, and a
reported quaternion integrated from that gyro exactly like the firmware does it.
"""
import copy, math
import numpy as np
import pytest

from core.packet import TelemetryPacket
from core import physics as ph
from core.physics import PhysicsEngine
from core.ekf import EKF, _quat_to_rot
from core.detector import CUSUMDetector, AnomalyDetector
from core.attack_injector import AttackInjector
from core.commanded import CommandedMotionPredictor, fit_rate_calibration

HZ, DT, ACC = 15, 1.0 / 15, 90.0
T_SPIN, TOP = 10.0, -30.0           # SPIN +30 at t = 10 s  ->  body wz = -30 deg/s
REST_END, STEADY, ANCHOR_T = 9.5, (12.0, 24.0), 24.0
TA = 40.0                            # attack onset, s


def truth_wz(t):
    return 0.0 if t < T_SPIN else max(TOP, -ACC * (t - T_SPIN))


def make_run(seed, secs=100.0, s_true=1.0015, bias=(-0.046, 0.029, -0.049), noise=0.04):
    rng = np.random.default_rng(seed)
    q = np.array([0.9, 0.1, -0.2, 0.3]); q /= np.linalg.norm(q)
    pk = []
    for i in range(int(secs * HZ)):
        t = i * DT
        w = np.array([0, 0, s_true * truth_wz(t)]) + np.array(bias) + rng.normal(0, noise, 3)
        wr = np.radians(w)
        if i > 0:
            q, _ = ph.exact_step(q, wr, DT, np.zeros(3))      # firmware: current gyro sample
        pk.append(TelemetryPacket(int(round(t * 1000)), *q, *wr, 0, 0, 0))
    return pk


def commanded_residuals(pk):
    """Calibrate on trusted windows, anchor, then return array [t, residual] for t >= ANCHOR_T."""
    rest = [p for p in pk if p.timestamp_ms < REST_END * 1000]
    steady = [p for p in pk if STEADY[0] * 1000 <= p.timestamp_ms < STEADY[1] * 1000]
    scale, bias = fit_rate_calibration(rest, steady, 30.0)
    pred = CommandedMotionPredictor(rate_sign=-1, scale=scale, bias_dps=bias)
    pred.command(T_SPIN * 1000, 30.0)
    out, anchored = [], False
    for p in pk:
        r = pred.update(p)
        if not anchored and p.timestamp_ms >= ANCHOR_T * 1000:
            pred.anchor(p); anchored = True; r = pred.update(p)
        out.append((p.timestamp_ms / 1000, r.residual_deg))
    a = np.array(out)
    return a[a[:, 0] >= ANCHOR_T]


def gyro_residuals(pk):
    e = PhysicsEngine(dt=DT)
    a = np.array([[p.timestamp_ms / 1000, e.update(p).residual_deg] for p in pk])
    return a[a[:, 0] >= ANCHOR_T]


def first_alarm(r, k, T):
    S = 0.0
    for t, x in r:
        S = max(0.0, S + x - k)
        if S > T:
            return t
    return None


def via_injector(pk, mode, t_attack, **kw):
    inj = AttackInjector(**kw); out = []
    for p in pk:
        if p.timestamp_ms / 1000 >= t_attack and inj.mode == "none":
            inj.set_mode(mode)
        out.append(inj.process(copy.copy(p)))
    return out


def drift_via_injector(pk, rho):
    inj = AttackInjector(); inj.set_drift_rate(rho); out = []
    for p in pk:
        if p.timestamp_ms / 1000 >= TA and inj.mode == "none":
            inj.set_mode("drift")
        out.append(inj.process(copy.copy(p)))
    return out


def consistent_drift(pk, rho_dps):
    """Attacker edits the gyro AND recomputes the quaternion from it: self-consistent."""
    out, qs, prev_q = [], None, None
    for p in pk:
        q_true = np.array([p.q_w, p.q_x, p.q_y, p.q_z])
        if p.timestamp_ms / 1000 < TA:
            out.append(p); prev_q = q_true; continue
        w = np.array([p.gyro_x, p.gyro_y, p.gyro_z + math.radians(rho_dps)])
        base = prev_q if qs is None else qs                     # first spoofed packet also takes a step
        qs = ph.exact_step(base, w, DT, np.zeros(3))[0]
        q = copy.copy(p); q.q_w, q.q_x, q.q_y, q.q_z = qs; q.gyro_x, q.gyro_y, q.gyro_z = w
        out.append(q)
    return out


# ── fixtures ───────────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def tuned():
    """CUSUM tuned on 25 clean runs, separately for each prediction method."""
    cmd = [commanded_residuals(make_run(100 + i))[:, 1] for i in range(25)]
    gyr = [gyro_residuals(make_run(100 + i))[:, 1] for i in range(25)]
    dc, dg = CUSUMDetector(), CUSUMDetector()
    dc.tune_from_runs(cmd); dg.tune_from_runs(gyr)
    return dc, dg


# ═════════════════════════ 1. CUSUM tuning from runs ═══════════════════════════
def test_tune_from_runs_needs_enough_runs():
    with pytest.raises(ValueError):
        CUSUMDetector().tune_from_runs([[0.1, 0.2, 0.1]] * 10)


def test_tune_from_runs_false_alarm_rate_on_held_out_runs():
    rng = np.random.default_rng(7)
    def run():                                   # AR(1) residuals, mean ~0.5 deg
        x, out = 0.5, []
        for _ in range(500):
            x = 0.5 + 0.9 * (x - 0.5) + rng.normal(0, 0.05)
            out.append(abs(x))
        return out
    d = CUSUMDetector(); info = d.tune_from_runs([run() for _ in range(40)], false_alarm_per_run=0.05)
    assert info["threshold"] > 0
    held = [run() for _ in range(200)]
    fa = sum(first_alarm(np.c_[np.arange(len(r)), r], d.k, d.threshold) is not None for r in held) / 200
    assert fa <= 0.12, f"held-out false alarm rate {fa:.3f}"


def test_anomaly_detector_train_from_runs_sets_both_detectors():
    rng = np.random.default_rng(1)
    runs = [list(np.abs(rng.normal(0.3, 0.05, 200))) for _ in range(25)]
    a = AnomalyDetector(); info = a.train_from_runs(runs)
    assert a.cusum.threshold == pytest.approx(info["threshold"]) and a.iforest._trained


# ═════════════════════════ 2. EKF magnetometer gate ════════════════════════════
def _spin_packets(mag_gain, n=450, seed=3):
    rng = np.random.default_rng(seed)
    q = np.array([1., 0, 0, 0]); m0 = np.array([260., 40., 460.]); pk, truth = [], []
    w = np.array([0, 0, math.radians(30)])
    for i in range(n):
        if i: q, _ = ph.exact_step(q, w, DT, np.zeros(3))
        m = (_quat_to_rot(q) @ m0) * mag_gain + rng.normal(0, 4, 3)
        pk.append(TelemetryPacket(int(i * DT * 1000), *q, *(w + rng.normal(0, 1e-3, 3)),
                                  int(m[0]), int(m[1]), int(m[2])))
        truth.append(q.copy())
    return pk, truth


def test_ekf_gate_accepts_a_healthy_magnetometer():
    pk, _ = _spin_packets(np.array([1., 1., 1.]))
    e = EKF()
    for p in pk: e.update(p)
    assert e.mag_rejected / max(e.mag_updates + e.mag_rejected, 1) < 0.02


def test_ekf_gate_alone_is_not_enough_but_a_correction_limit_is():
    """
    A chi-square gate lets the first few updates through (the innovation is small before the
    plate has turned), those pull the estimate off, and from then on every update is rejected:
    the estimate stays wrong.  Limiting the SIZE of a correction fixes this, because the gyro
    prediction is accurate over one step and legitimate corrections are tiny.
    """
    pk, truth = _spin_packets(np.array([1., 0.05, 1.]))          # one axis ~20x too weak
    raw, gate, limited = EKF(mag_gate_chi2=None), EKF(), EKF(mag_max_corr_deg=1.0)
    for p in pk:
        raw.update(p); gate.update(p); limited.update(p)
    err = lambda e: ph.quat_angular_distance_deg(e.quaternion, truth[-1])
    assert limited.mag_rejected > 0.9 * len(pk)
    assert err(limited) < 3.0
    assert err(limited) < err(raw) / 5
    assert err(limited) < err(gate)


def test_ekf_correction_limit_protects_against_a_weak_axis_too():
    pk, truth = _spin_packets(np.array([1., 0.2, 1.]))
    raw, limited = EKF(mag_gate_chi2=None), EKF(mag_max_corr_deg=1.0)
    for p in pk:
        raw.update(p); limited.update(p)
    err = lambda e: ph.quat_angular_distance_deg(e.quaternion, truth[-1])
    assert err(limited) < 3.0 and err(limited) < err(raw) / 5


def test_ekf_use_mag_false_is_gyro_only():
    pk, truth = _spin_packets(np.array([1., 0.05, 1.]))
    e = EKF(use_mag=False)
    for p in pk: e.update(p)
    assert e.mag_updates == 0 and e.mag_rejected == 0
    assert ph.quat_angular_distance_deg(e.quaternion, truth[-1]) < 2.0


# ═════════════════════════ 3. PhysicsEngine omega_rule ═════════════════════════
def test_previous_rule_leaves_a_permanent_offset_after_a_speed_change():
    pk = make_run(1, secs=40)
    off = {}
    for rule in ("previous", "current"):
        e = PhysicsEngine(dt=DT, omega_rule=rule)
        off[rule] = [e.update(p).residual_deg for p in pk][-1]
    assert off["previous"] == pytest.approx(30 * DT, abs=0.3)      # about 2 deg
    assert off["current"] < 0.05


def test_omega_rule_validated():
    with pytest.raises(ValueError):
        PhysicsEngine(omega_rule="nonsense")


# ═════════════════════════ 4. Commanded-motion predictor ═══════════════════════
def test_fit_rate_calibration_recovers_bias_and_scale():
    pk = make_run(5)
    rest = [p for p in pk if p.timestamp_ms < REST_END * 1000]
    steady = [p for p in pk if STEADY[0] * 1000 <= p.timestamp_ms < STEADY[1] * 1000]
    s, b = fit_rate_calibration(rest, steady, 30.0)
    assert s == pytest.approx(1.0015, abs=0.005)
    assert np.allclose(b, [-0.046, 0.029, -0.049], atol=0.02)


def test_commanded_prediction_does_not_use_the_reported_gyro():
    """Same packets with the gyro replaced by garbage: the attitude residual is unchanged."""
    pk = make_run(9)
    base = commanded_residuals(pk)[:, 1]
    bad = []
    for p in pk:
        q = copy.copy(p); q.gyro_x = q.gyro_y = q.gyro_z = 0.0      # attacker zeroes the gyro
        bad.append(q)
    rest = [p for p in pk if p.timestamp_ms < REST_END * 1000]       # calibration from trusted packets
    steady = [p for p in pk if STEADY[0] * 1000 <= p.timestamp_ms < STEADY[1] * 1000]
    s, b = fit_rate_calibration(rest, steady, 30.0)
    pred = CommandedMotionPredictor(rate_sign=-1, scale=s, bias_dps=b); pred.command(T_SPIN * 1000, 30.0)
    out, anchored = [], False
    for p in bad:
        r = pred.update(p)
        if not anchored and p.timestamp_ms >= ANCHOR_T * 1000:
            pred.anchor(p); anchored = True; r = pred.update(p)
        if p.timestamp_ms >= ANCHOR_T * 1000:
            out.append(r.residual_deg)
    assert np.allclose(out, base, atol=1e-9)


def test_commanded_clean_residual_is_small_and_calibration_matters():
    pk = make_run(1)
    r = commanded_residuals(pk)
    assert r[:, 1].max() < 1.5
    rest = [p for p in pk if p.timestamp_ms < REST_END * 1000]
    pred = CommandedMotionPredictor(rate_sign=-1); pred.command(T_SPIN * 1000, 30.0)   # uncalibrated
    anchored, raw = False, []
    for p in pk:
        res = pred.update(p)
        if not anchored and p.timestamp_ms >= ANCHOR_T * 1000:
            pred.anchor(p); anchored = True; res = pred.update(p)
        if p.timestamp_ms >= ANCHOR_T * 1000: raw.append(res.residual_deg)
    assert max(raw) > 2 * r[:, 1].max()


def test_commanded_no_false_alarms_on_held_out_clean_runs(tuned):
    dc, _ = tuned
    fa = sum(first_alarm(commanded_residuals(make_run(500 + i)), dc.k, dc.threshold) is not None
             for i in range(40))
    assert fa <= 4, f"{fa}/40 held-out clean runs raised an alarm"


@pytest.mark.parametrize("name,build,limit_s", [
    ("freeze",             lambda pk: via_injector(pk, "freeze", TA),                       1.5),
    ("drift 1 deg/s",      lambda pk: drift_via_injector(pk, 1.0),                         12.0),
    ("replay 3 s window",  lambda pk: via_injector(pk, "replay", TA - 3.0, replay_window=45), 1.5),
])
def test_commanded_detects_the_three_attacks(tuned, name, build, limit_s):
    dc, _ = tuned
    r = commanded_residuals(build(make_run(900)))
    t = first_alarm(r, dc.k, dc.threshold)
    assert t is not None and t >= TA - 3.5, f"{name}: alarm at {t}"
    assert t - TA <= limit_s, f"{name}: detected {t - TA:.2f} s after onset, limit {limit_s}"


def test_consistent_spoof_is_invisible_to_gyro_integration_but_caught_by_commanded(tuned):
    dc, dg = tuned
    spoof = consistent_drift(make_run(900), 1.0)
    assert first_alarm(gyro_residuals(spoof), dg.k, dg.threshold) is None          # old method blind
    t = first_alarm(commanded_residuals(spoof), dc.k, dc.threshold)
    assert t is not None and 0 <= t - TA <= 12.0


def test_blind_spot_replay_of_whole_turns_is_detected_late(tuned):
    """
    Replaying exactly one turn (12 s x 30 deg/s = 360 deg) reproduces a nearly consistent
    attitude, so an attitude-only check is slow to see it: only the difference in integrated
    gyro noise between the replayed and the true window accumulates.  Measured: alarm ~17 s
    after onset versus a few seconds for drift/freeze.  This documents a limit, not a feature.
    Detecting it quickly needs another channel (sequence counter, authenticated packets).
    """
    dc, _ = tuned
    pk = via_injector(make_run(900, s_true=1.0), "replay", TA - 12.0, replay_window=180)
    t = first_alarm(commanded_residuals(pk), dc.k, dc.threshold)
    assert t is None or t - TA > 10.0
