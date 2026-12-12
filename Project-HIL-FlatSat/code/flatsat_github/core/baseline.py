"""core/baseline.py - fit detector baselines from recorded characterization runs.

Pure functions (no hardware). Input: CSVs written by characterize.py (columns run,test,phase,t_s,mega_ms,
mag_y, body_gyro_z_dps, accel_*_g, ...). Output: a dict that main.py loads with --mag-check.

Frame rule: the virtual-Z fit and the live check BOTH use the RAW sensor-frame mag Y (the healthy
axis) and the body-frame gyro Z (spin axis). Never mix raw and mount-rotated mag: the dead Z axis
leaks into rotated X/Y.
"""
import csv
import numpy as np
from core.magfix import VirtualZ, MagGyroCheck

SPIN_PHASES = ("steady",)


def load_run(path):
    rows = list(csv.DictReader(open(path)))
    if not rows:
        raise ValueError(f"empty run file: {path}")
    f = lambda k: np.array([float(r[k]) for r in rows])
    d = dict(t=f("t_s"), phase=np.array([r["phase"] for r in rows]), mag_y=f("mag_y"),
             gz=f("body_gyro_z_dps"))
    for k in ("accel_y_g", "accel_z_g"):
        if k in rows[0]:
            d[k] = f(k)
    return d


def run_dt(d):
    return float(np.median(np.diff(d["t"])))


def gyro_angle_deg(d):
    dt = np.diff(d["t"], prepend=d["t"][0])
    return np.cumsum(d["gz"] * dt)


def fit_virtual_z(runs):
    """oy,h from all steady samples pooled; sense chosen by lower median |residual|."""
    y = np.concatenate([r["mag_y"][r["phase"] == "steady"] for r in runs])
    if len(y) < 100:
        raise ValueError("need >=100 steady samples to fit virtual Z")
    best = None
    for sense in (1, -1):
        vz = VirtualZ.fit(y)
        vz.sense = sense
        res = np.concatenate([_residuals(r, vz)[0] for r in runs])
        res = res[~np.isnan(res)]
        if len(res) == 0:
            continue
        # median |residual|, NOT std: the wrong sense gives a constant ~180 deg offset with small spread
        s = float(np.median(np.abs(res)))
        if best is None or s < best[0]:
            best = (s, vz)
    if best is None:
        raise ValueError("no armed residuals produced; runs too short?")
    return best[1]


def _residuals(r, vz, window=45, min_rate=10.0):
    chk = MagGyroCheck(vz, window=window, min_rate_dps=min_rate, dt=run_dt(r))
    ang = gyro_angle_deg(r)
    out = np.full(len(r["t"]), np.nan)
    for i in range(len(out)):
        v = chk.update(r["mag_y"][i], ang[i], r["gz"][i], armed=bool(r["phase"][i] in SPIN_PHASES))
        if v is not None:
            out[i] = v
    return out, chk


def run_vz(r, vz, autocal_s):
    """VirtualZ for one run. autocal_s > 0 mimics the live self-calibration: refit oy/H on the first
    autocal_s seconds of steady spin (sense kept); returns (vz_run, index of the first sample AFTER it)."""
    if not autocal_s:
        return vz, 0
    idx = np.where(r["phase"] == "steady")[0]
    if len(idx) < 10:
        return vz, 0
    t0 = r["t"][idx[0]]
    cal = idx[r["t"][idx] - t0 < autocal_s]
    fit = VirtualZ.fit(r["mag_y"][cal])
    return VirtualZ(fit.oy, fit.h, vz.sense), int(cal[-1]) + 1


def residual_series(runs, vz, autocal_s=0.0, **kw):
    """list of per-run arrays of armed residuals (NaNs dropped). With autocal_s the residuals of each run
    are computed with that run's own refit offset/amplitude and the calibration window is excluded."""
    res = []
    for r in runs:
        v, first = run_vz(r, vz, autocal_s)
        x = _residuals(r, v, **kw)[0]
        x[:first] = np.nan
        res.append(x[~np.isnan(x)])
    return res


def accel_bias_yz(runs):
    """Circle centre of accel Y/Z over whole turns of steady spin. X is unobservable (spin axis)."""
    cy, cz = [], []
    for r in runs:
        if "accel_y_g" not in r:
            continue
        m = r["phase"] == "steady"
        ang = np.abs(gyro_angle_deg(r)[m])
        turns = int(np.floor((ang[-1] - ang[0]) / 360.0)) if m.sum() > 1 else 0
        if turns < 1:
            continue
        keep = (ang - ang[0]) <= turns * 360.0
        cy.append(float(r["accel_y_g"][m][keep].mean()))
        cz.append(float(r["accel_z_g"][m][keep].mean()))
    if not cy:
        return None
    return dict(y_g=float(np.mean(cy)), z_g=float(np.mean(cz)), runs=len(cy),
                spread_y_g=float(np.std(cy)), spread_z_g=float(np.std(cz)),
                note="circle centre; includes any constant tilt/centripetal term; X unobservable")


def tune(runs, false_alarm_per_run=0.05, autocal_s=15.0):
    """Full baseline dict. CUSUM only when >=20 runs; otherwise a plain cutoff and a warning."""
    from core.detector import CUSUMDetector
    vz = fit_virtual_z(runs)
    res = residual_series(runs, vz, autocal_s=autocal_s)
    allr = np.concatenate(res)
    out = dict(virtual_z=dict(oy=vz.oy, h=vz.h, sense=int(vz.sense)),
               mag_check=dict(window=45, min_rate_dps=10.0, dt=run_dt(runs[0]), autocal_s=autocal_s,
                              n_runs=len(runs), n_samples=int(len(allr)),
                              residual_std_deg=float(np.std(allr)),
                              cutoff_deg=float(np.percentile(np.abs(allr), 99.5))),
               cusum=None, warnings=[])
    if len(runs) >= 20:
        c = CUSUMDetector()
        out["cusum"] = c.tune_from_runs([np.abs(x) for x in res], false_alarm_per_run=false_alarm_per_run)
    else:
        out["warnings"].append(f"only {len(runs)} runs: CUSUM not tuned (needs >=20); plain cutoff used")
    out["accel_bias"] = accel_bias_yz(runs)
    return out
