"""Tests for core/winresid.py (windowed residual) and the detector settings built on it.

The fixture files are real clean spin runs recorded on the plate on 2026-11-20 (per-packet predicted and
reported quaternions from --raw-log).  The first two showed the original residual drifting away from zero
(1,132 alerts on 1,439 packets for a detector trained on the first 20 s).  The third is the first live run of
the FIRST windowed version (world-frame turns): it still raised 501 alerts, which led to the body-frame
definition now in core/winresid.py; it is the regression test for that mistake.  The fourth (rawlive_clean_spin_with_burst.csv, 22:00 run) is a clean
run with one 0.8 s excursion up to 8 sd (window residual 1.19 deg) that raised 11 alerts at 4 sd / 6 sd; it is the
regression test for the 6 sd / 8 sd setting.
"""
import csv
import math
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core.detector import AnomalyDetector, CUSUMDetector
from core.packet import TelemetryPacket
from core.physics import PhysicsEngine, PhysicsResult
from core.winresid import WindowedResidual, DEFAULT_WINDOW

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
RUNS = ["rawlive_clean_spin_good_gyro.csv", "rawlive_clean_spin_old_offset.csv", "rawlive_clean_spin_after_window_v1.csv",
        "rawlive_clean_spin_with_burst.csv"]
K_SIG, T_SIG, GATE = 6.0, 8.0, 10.0     # must match FlatSatPipeline.CUSUM_*/IFOREST_GATE_SIGMAS


def load(name):
    rows = list(csv.DictReader(open(os.path.join(FIX, name))))
    f = lambda ks: np.array([[float(r[k]) for k in ks] for r in rows])
    return f(["pq_w", "pq_x", "pq_y", "pq_z"]), f(["q_w", "q_x", "q_y", "q_z"])


def result(pred, rep, initialized=True):
    return PhysicsResult(timestamp_ms=0, predicted_q=np.asarray(pred, float), reported_q=np.asarray(rep, float),
                         residual_q=np.array([1., 0, 0, 0]), residual_deg=0.0, omega=np.zeros(3),
                         jacobian=np.zeros((4, 3)), initialized=initialized)


def series(P, R, window):
    w = WindowedResidual(window)
    return np.array([w.update(result(p, r)) for p, r in zip(P, R)])


def cusum(res, k):
    S, out = 0.0, []
    for x in res:
        S = max(0.0, S + x - k)
        out.append(S)
    return np.array(out)


def quat_z(deg):
    h = math.radians(deg) / 2
    return np.array([math.cos(h), 0.0, 0.0, math.sin(h)])


# ── basic behaviour ───────────────────────────────────────────────────────────
def test_negative_window_is_rejected():
    with pytest.raises(ValueError):
        WindowedResidual(-1)


def test_uninitialized_result_gives_zero_and_is_not_stored():
    w = WindowedResidual(5)
    assert w.update(result([1, 0, 0, 0], [1, 0, 0, 0], initialized=False)) == 0.0
    assert len(w._buf) == 0


def test_identical_attitudes_give_zero_residual():
    w = WindowedResidual(5)
    assert all(w.update(result(quat_z(3 * i), quat_z(3 * i))) < 1e-6 for i in range(20))


def test_constant_offset_between_attitudes_is_not_a_residual():
    """The point of the window: a fixed gap (e.g. accumulated drift) does not alarm, only a gap that is changing."""
    w = WindowedResidual(5)
    vals = [w.update(result(quat_z(3 * i + 1.7), quat_z(3 * i))) for i in range(20)]
    assert max(vals[1:]) < 1e-6


def quat_axis(axis, deg):
    a = np.asarray(axis, float) / np.linalg.norm(axis)
    h = math.radians(deg) / 2
    return np.array([math.cos(h), *(math.sin(h) * a)])


def qmul(a, b):
    from core.physics import quat_mult
    return quat_mult(np.asarray(a, float), np.asarray(b, float))


def test_reference_frame_tilt_offset_does_not_leak_into_a_spinning_residual():
    """The plate spins about z. A fixed tilt between the predicted and reported attitudes, expressed in the
    reference frame (pred = off (x) spin), is NOT a residual.  With turns taken in the world frame,
    q_now (x) conj(q_old), the window's own 20 deg turn rotates that offset and it leaks in (about 1 deg for a
    3 deg tilt); with body-frame turns, conj(q_old) (x) q_now, it cancels exactly.  A z-only offset cannot show
    this.  This is the mistake the first live run of the windowed residual exposed (501 false alerts)."""
    off = quat_axis([1, 0, 0], 3.0)                      # 3 deg tilt about x, fixed
    w = WindowedResidual(10)
    vals = []
    for i in range(40):
        spin = quat_z(2.0 * i)                           # 30 dps at 15 Hz
        vals.append(w.update(result(qmul(off, spin), spin)))
    assert max(vals[11:]) < 1e-3, f"tilt offset leaked into the residual: {max(vals[11:]):.3f} deg"
    # ...and a real spoof on top of that offset is still seen
    frozen = quat_z(2.0 * 39)
    gaps = [w.update(result(qmul(off, quat_z(2.0 * (40 + j))), frozen)) for j in range(3)]
    assert gaps[-1] > 5.0


def test_frozen_report_opens_a_gap_that_grows_every_packet():
    w = WindowedResidual(10)
    for i in range(20):
        w.update(result(quat_z(2 * i), quat_z(2 * i)))
    frozen = quat_z(2 * 19)
    gaps = [w.update(result(quat_z(2 * (20 + j)), frozen)) for j in range(5)]
    assert gaps == sorted(gaps) and gaps[0] == pytest.approx(2.0, abs=0.01) and gaps[-1] == pytest.approx(10.0, abs=0.01)


def test_window_zero_keeps_growing_and_matches_plain_residual_from_the_anchor():
    w = WindowedResidual(0)
    vals = [w.update(result(quat_z(1.5 * i), quat_z(1.0 * i))) for i in range(40)]
    assert vals[-1] == pytest.approx(0.5 * 39, abs=1e-3)       # the gap keeps accumulating


def test_reset_forgets_history():
    w = WindowedResidual(5)
    for i in range(10):
        w.update(result(quat_z(2 * i), quat_z(i)))
    w.reset()
    assert w.update(result(quat_z(50), quat_z(0))) < 1e-6


# ── the actual problem: a random walk in the host's prediction ────────────────
def _noisy_run(seed, n=1200):
    rng = np.random.default_rng(seed)
    eng, win, truth_deg = PhysicsEngine(dt=0.067), WindowedResidual(DEFAULT_WINDOW), 0.0
    old, wres = [], []
    for i in range(n):
        truth_deg += 30.0 * 0.067
        omega = math.radians(30.0 + rng.normal(0, 1.5))              # one noisy gyro sample per packet
        w, x, y, z = quat_z(truth_deg)
        r = eng.update(TelemetryPacket(int(i * 67), w, x, y, z, 0.0, 0.0, omega, 0, 0, 0))
        if r.initialized:
            old.append(r.residual_deg)
            wres.append(win.update(r))
    return np.array(old), np.array(wres)


def test_noisy_gyro_makes_old_residual_wander_off_but_not_the_windowed_one():
    """A random walk is not monotone for one seed, so compare the average over six seeds: the plain residual
    grows like sqrt(n) (about 3x from packet 100 to 1200 here), the windowed one stays level."""
    runs = [_noisy_run(s) for s in range(6)]
    old_early = np.mean([o[90:110].mean() for o, _ in runs])
    old_late = np.mean([o[-20:].mean() for o, _ in runs])
    win_early = np.mean([w[90:110].mean() for _, w in runs])
    win_late = np.mean([w[-20:].mean() for _, w in runs])
    assert old_late > 2.0 * old_early
    assert win_late == pytest.approx(win_early, rel=0.3)
    assert win_late < old_late / 2


# ── real clean runs ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", RUNS)
def test_clean_run_windowed_residual_is_small_and_stationary(name):
    P, R = load(name)
    old = series(P, R, 0)
    win = series(P, R, DEFAULT_WINDOW)[DEFAULT_WINDOW:]
    assert win.max() < 1.5                                        # old residual reached 1.9 and kept moving
    third = len(win) // 3
    assert abs(win[-third:].mean() - win[:third].mean()) < 0.25    # no trend
    if name not in (RUNS[2], RUNS[3]):                            # (runs 3 and 4 were logged after training started)
        assert old[-300:].mean() > old[:100].mean() + 0.25         # the old one does drift on these runs


def detector(clean):
    d = AnomalyDetector(iforest_gate_sigmas=GATE)
    d.train(list(clean), k_sigmas=K_SIG, t_sigmas=T_SIG)
    return d


@pytest.mark.parametrize("name", RUNS)
def test_no_false_alarms_on_a_clean_recorded_run(name):
    """Train on the first 300 windowed residuals, replay everything after: the old setup alarmed on 1,138
    of 1,138 packets here."""
    P, R = load(name)
    r = series(P, R, DEFAULT_WINDOW)[DEFAULT_WINDOW:]
    d = detector(r[:300])
    alerts = [d.update(float(x), i * 67).triggered for i, x in enumerate(r[300:])]
    assert sum(alerts) == 0, f"{sum(alerts)} false alerts in {len(alerts)} clean packets"


@pytest.mark.parametrize("kind", ["freeze", "drift"])
def test_injected_attacks_are_caught_within_a_few_packets(kind):
    """freeze: the reported attitude stops.  drift (the injector's drift zeroes the gyro): the host's
    prediction stops while the sensor keeps turning.  Replayed offline on recorded data."""
    P, R = load(RUNS[0])
    onset = 600
    P2, R2 = P.copy(), R.copy()
    if kind == "freeze":
        R2[onset:] = R2[onset]
    else:
        P2[onset:] = P2[onset]
    clean = series(P, R, DEFAULT_WINDOW)[DEFAULT_WINDOW:]
    d = detector(clean[:300])
    att = series(P2, R2, DEFAULT_WINDOW)
    hits = [i for i in range(DEFAULT_WINDOW, len(att))
            if d.update(float(att[i]), i * 67).triggered and i >= onset]
    assert hits, "attack never raised an alert"
    assert hits[0] - onset <= 3, f"first alert {hits[0] - onset} packets after the onset"


# ── detector pieces ───────────────────────────────────────────────────────────
def test_tune_sigmas_uses_wide_slack_and_a_floor():
    c = CUSUMDetector()
    t = c.tune_sigmas([0.4, 0.5, 0.6, 0.5, 0.4, 0.6], k_sigmas=4, t_sigmas=6)
    assert c.k == pytest.approx(t["mu"] + 4 * t["std"]) and c.threshold == pytest.approx(6 * t["std"])
    flat = CUSUMDetector().tune_sigmas([0.0] * 50, 4, 6)          # noise-free source (simulator)
    assert flat["std"] == pytest.approx(0.05) and flat["threshold"] > 0
    with pytest.raises(ValueError):
        CUSUMDetector().tune_sigmas([1.0])


def test_iforest_gate_blocks_hits_inside_the_clean_range_only():
    rng = np.random.default_rng(0)
    clean = list(np.abs(rng.normal(0.4, 0.1, 300)))
    d = AnomalyDetector(iforest_gate_sigmas=6.0)
    d.train(clean, k_sigmas=4, t_sigmas=6)
    d.iforest.predict = lambda x: True                            # the forest flags everything
    d.cusum.k, d.cusum.threshold = 1e9, 1e9                       # isolate the forest path
    mu, sd = np.mean(clean), max(np.std(clean), 0.05)
    assert d.update(mu + 2 * sd, 0).triggered is False             # inside the gate: ignored
    assert d.update(mu + 7 * sd, 1).triggered is True              # past the gate: still an alarm


def test_default_detector_behaviour_is_unchanged():
    """No gate, no sigma tuning: exactly the original code path."""
    d = AnomalyDetector()
    assert d._gate_sigmas is None
    d.train([0.4, 0.5, 0.6, 0.5] * 20)
    d.iforest.predict = lambda x: True
    assert d.update(0.5, 0).triggered is True


# ── main.py wiring ────────────────────────────────────────────────────────────
def test_pipeline_trains_on_the_windowed_residual_in_the_simulator():
    import main
    p = main.FlatSatPipeline(residual_window=10)
    try:
        p._train()
        assert p._trained and p.detector._gate_sigmas == main.FlatSatPipeline.IFOREST_GATE_SIGMAS
        c = p.detector.cusum
        assert c.threshold > 0 and c.k > 0
    finally:
        p.bridge.close()


def test_pipeline_window_zero_keeps_the_original_detector_setup():
    import main
    p = main.FlatSatPipeline(residual_window=0)
    try:
        assert p.detector._gate_sigmas is None and p.winres.window == 0
    finally:
        p.bridge.close()


def test_constants_in_this_file_match_the_pipeline():
    import main
    P = main.FlatSatPipeline
    assert (P.CUSUM_K_SIGMAS, P.CUSUM_T_SIGMAS, P.IFOREST_GATE_SIGMAS) == (K_SIG, T_SIG, GATE)


def test_cli_flag_and_wiring_are_present():
    src = open(os.path.join(HERE, "main.py")).read()
    assert '"--residual-window"' in src and "residual_window = args.residual_window" in src
    assert "win_residual=win_res" in src and "self.detector.update(win_res" in src


def test_clean_burst_is_a_close_call_for_the_old_setting_but_not_for_the_new_one():
    """The 22:00 run: windowed residual up to 1.19 deg for 0.8 s on an otherwise normal clean run."""
    P, R = load(RUNS[3])
    r = series(P, R, DEFAULT_WINDOW)[DEFAULT_WINDOW:]
    mu, sd = r[:300].mean(), max(r[:300].std(), 0.05)
    assert r[300:].max() > mu + 7 * sd                               # the excursion is really there
    old = cusum(r[300:], mu + 4.0 * sd).max()
    new = cusum(r[300:], mu + K_SIG * sd).max()
    assert old > 6.0 * sd                                            # 4/6 alarmed on it
    assert new < 0.75 * T_SIG * sd                                   # 6/8 keeps a margin of at least 25 %


@pytest.mark.parametrize("rate_dps", [2.0, 5.0])
def test_slow_spoof_is_still_caught_within_a_second(rate_dps):
    """Reported attitude drifts away from the truth about z at rate_dps (the injector's drift mode)."""
    P, R = load(RUNS[0])
    ts = np.array([float(x) for x in np.loadtxt(os.path.join(FIX, RUNS[0]), delimiter=",", skiprows=1, usecols=0)])
    onset = 600
    R2 = R.copy()
    for i in range(onset, len(R)):
        a = math.radians(rate_dps * (ts[i] - ts[onset]) / 1000.0)
        off = np.array([math.cos(a / 2), 0.0, 0.0, math.sin(a / 2)])
        w, x, y, z = off; b = R[i]
        R2[i] = np.array([w*b[0]-x*b[1]-y*b[2]-z*b[3], w*b[1]+x*b[0]+y*b[3]-z*b[2],
                          w*b[2]-x*b[3]+y*b[0]+z*b[1], w*b[3]+x*b[2]-y*b[1]+z*b[0]])
    clean = series(P, R, DEFAULT_WINDOW)[DEFAULT_WINDOW:]
    d = detector(clean[:300])
    att = series(P, R2, DEFAULT_WINDOW)
    hits = [i for i in range(DEFAULT_WINDOW, len(att)) if d.update(float(att[i]), i * 67).triggered and i >= onset]
    assert hits and hits[0] - onset <= 15, f"first alert {hits[0] - onset if hits else None} packets after the onset"
