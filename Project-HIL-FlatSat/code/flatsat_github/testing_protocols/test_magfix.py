"""Tests for core/magfix.py (virtual Z for the dead HMC5883L Z axis)."""
import numpy as np
from core.magfix import VirtualZ


def spin(sense=1, turns=3, n=900, h=300.0, oy=-60.0, noise=2.0, seed=0):
    rng = np.random.default_rng(seed)
    th = sense * np.linspace(0, turns * 2 * np.pi, n)
    y = oy + h * np.sin(th) + rng.normal(0, noise, n)
    z = h * np.cos(th)
    return th, y, z


def test_fit_recovers_offset_and_amplitude():
    _, y, _ = spin()
    vz = VirtualZ.fit(y)
    assert abs(vz.oy + 60) < 8 and abs(vz.h - 300) < 12


def test_virtual_z_tracks_true_z_both_senses():
    for s in (1, -1):
        th, y, z = spin(sense=s)
        vz = VirtualZ.fit(y); vz.sense = s
        zv = vz.z(y)
        # ignore the turning points of y where cos ~ 0 and the sign is a coin flip
        keep = np.abs(vz.u(y)) < 0.9
        assert np.sqrt(np.mean((zv[keep] - z[keep]) ** 2)) < 25


def test_heading_error_small_while_spinning():
    th, y, z = spin()
    vz = VirtualZ.fit(y)
    hd = vz.heading_rad(y)
    e = (hd - th + np.pi) % (2 * np.pi) - np.pi
    e = (e - np.angle(np.mean(np.exp(1j * e))) + np.pi) % (2 * np.pi) - np.pi
    assert np.degrees(np.sqrt(np.mean(e ** 2))) < 15


def test_wrong_sense_is_visibly_worse():
    th, y, z = spin(sense=1)
    good = VirtualZ.fit(y); bad = VirtualZ.fit(y); bad.sense = -1
    assert np.mean(np.abs(good.z(y) - z)) < np.mean(np.abs(bad.z(y) - z))


def test_output_is_bounded():
    _, y, _ = spin(noise=50)
    vz = VirtualZ.fit(y)
    assert np.all(np.abs(vz.z(y)) <= vz.h + 1e-9)


# ---- MagGyroCheck -------------------------------------------------------------
from core.magfix import MagGyroCheck


def stream(rate_dps=-30.0, secs=60, hz=15, h=300.0, oy=-60.0, noise=2.0, seed=3):
    rng = np.random.default_rng(seed)
    n = int(secs * hz); t = np.arange(n) / hz
    ang = rate_dps * t                                   # gyro-integrated angle, deg
    y = oy + h * np.sin(np.radians(ang)) + rng.normal(0, noise, n)
    return t, ang, y, np.full(n, rate_dps)


def run_check(vz, ang, y, rate, hz=15):
    c = MagGyroCheck(vz, dt=1 / hz)
    return np.array([np.nan if (r := c.update(y[i], ang[i], rate[i])) is None else r for i in range(len(y))])


def test_clean_residual_is_small():
    t, ang, y, rate = stream()
    vz = VirtualZ.fit(y); vz.sense = -1
    r = run_check(vz, ang, y, rate)
    assert np.nanstd(r[200:]) < 10


def test_gyro_drift_is_flagged():
    t, ang, y, rate = stream()
    vz = VirtualZ.fit(y); vz.sense = -1
    thr = 3 * np.nanstd(run_check(vz, ang, y, rate)[200:])
    rate2 = rate.copy(); rate2[450:] += 10.0
    ang2 = np.cumsum(rate2 / 15.0)
    r = run_check(vz, ang2, y, rate2)
    assert np.nanmax(np.abs(r[450:])) > thr


def test_freeze_is_not_silenced():
    """Regression: gating on the gyro's own rate switched the check off when the gyro froze."""
    t, ang, y, rate = stream()
    vz = VirtualZ.fit(y); vz.sense = -1
    thr = 3 * np.nanstd(run_check(vz, ang, y, rate)[200:])
    rate2 = rate.copy(); rate2[450:] = 0.0
    ang2 = np.cumsum(rate2 / 15.0)
    r = run_check(vz, ang2, y, rate2)
    assert np.nanmax(np.abs(r[450:])) > thr


def test_unarmed_returns_none():
    t, ang, y, rate = stream()
    vz = VirtualZ.fit(y); vz.sense = -1
    c = MagGyroCheck(vz, dt=1 / 15)
    out = [c.update(y[i], ang[i], rate[i], armed=False) for i in range(len(y))]
    assert all(o is None for o in out)


def test_first_residuals_have_no_startup_transient():
    """Live 2026-11-20: the first residual of a fresh checker was 88 deg (the first samples were put on the wrong
    heading branch before the rotation direction was known) and raised a false alarm right after self-calibration."""
    worst = []
    for sense, rate in ((-1, -30.0), (+1, +30.0)):
        for phase in range(0, 360, 20):
            hz = 15
            n = 15 * hz
            t = np.arange(n) / hz
            ang = phase + rate * t
            rng = np.random.default_rng(phase)
            y = -12.0 + 330.0 * np.sin(np.radians(ang)) + rng.normal(0, 1.5, n)
            vz = VirtualZ(oy=-12.0, h=330.0, sense=sense)
            r = run_check(vz, ang - ang[0], y, np.full(n, rate), hz=hz)
            first = r[~np.isnan(r)][:10]
            assert len(first) >= 5
            worst.append(np.abs(first).max())
    # Steady-state residuals of this same signal reach ~20 deg near the sine peaks (arcsin is ill-conditioned
    # there); the transient was 183 deg, so the bar sits between the two.
    assert max(worst) < 25.0, f"startup transient: worst first-residual {max(worst):.1f} deg"
