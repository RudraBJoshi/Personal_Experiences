import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import mag_ab_test as m


def sim(gains=(1.0, 1.0, 1.0), turns=3.0, seconds=60.0, hz=15.0, seed=0, spin_axis=0, noise=3.0):
    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, 1 / hz)
    th = 2 * np.pi * turns * t / seconds
    H, V = 260.0, 450.0
    mag = np.zeros((len(t), 3))
    h = [i for i in range(3) if i != spin_axis]
    mag[:, h[0]] = H * np.cos(th) * gains[h[0]]
    mag[:, h[1]] = H * np.sin(th) * gains[h[1]]
    mag[:, spin_axis] = V
    mag += rng.normal(0, noise, mag.shape)
    w = np.zeros((len(t), 3)); w[:, spin_axis] = 360 * turns / seconds
    return mag, w, t


def test_healthy_ok():
    r = m.analyze(*sim())
    assert r["spin_axis"] == 0 and r["ratio"] < 1.2 and r["bins_covered"] == 12
    assert abs(r["turns"] - 3.0) < 0.1
    assert m.verdict(r).startswith("OK")


def test_weak_axis_detected_and_named():
    r = m.analyze(*sim(gains=(1.0, 0.05, 1.0)))          # sensor Y 20x too weak, X is the spin axis
    assert r["ratio"] > 10 and r["weak_axis"] == 1
    v = m.verdict(r)
    assert v.startswith("WEAK AXIS") and "sensor Y" in v and "sensor Z" in v


def test_other_spin_axis_still_found():
    r = m.analyze(*sim(gains=(1.0, 1.0, 0.1), spin_axis=1))
    assert r["spin_axis"] == 1 and r["weak_axis"] == 2 and r["ratio"] > 5


def test_too_little_rotation_flagged():
    r = m.analyze(*sim(turns=0.4))
    assert "NOT ENOUGH ROTATION" in m.verdict(r)


def test_partial_arc_flagged():
    mag, w, t = sim(turns=3.0)
    keep = (t < 60 * 0.25)                                 # only a quarter of the run
    r = m.analyze(mag[keep], w[keep], t[keep])
    assert "NOT ENOUGH ROTATION" in m.verdict(r)


def test_spikes_do_not_hide_a_dead_axis():
    """Regression: a flat, noisy axis with a few big spikes has a large peak-to-peak but no swing."""
    mag, w, t = sim(gains=(1.0, 1.0, 1.0), seed=1)
    rng = np.random.default_rng(2)
    h = 2                                                  # spin axis is X (0); make Z the dead one
    mag[:, h] = rng.normal(0, 36, len(t))
    mag[[100, 400, 800], h] = [-244, 230, 180]             # spikes like the real data
    r = m.analyze(mag, w, t)
    assert r["p2p"][h] > 400                               # raw peak-to-peak looks healthy...
    assert r["ratio"] > 3.0 and r["weak_axis"] == h        # ...but the robust ratio is not fooled
    assert m.verdict(r).startswith("WEAK AXIS")
