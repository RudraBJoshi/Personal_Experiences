"""Tests for core/baseline.py and tune_baseline.py (synthetic runs, no hardware)."""
import csv, json, os, sys
import numpy as np
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import baseline
import tune_baseline

HDR = ["run", "test", "phase", "t_s", "mega_ms", "mag_y", "body_gyro_z_dps", "accel_y_g", "accel_z_g"]


def synth(path, rate=-30.0, oy=-60.0, h=300.0, seed=0, secs=40, ay=1.15, az=-0.87):
    rng = np.random.default_rng(seed)
    t = np.arange(0, secs, 1 / 14.8)
    ang = np.radians(rate * t)
    rows = []
    for i, ti in enumerate(t):
        ph = "rest" if ti < 2 else "steady"
        a = ang[i]   # plate already turning during the un-armed lead-in (as after a real ramp)
        mag = oy + h * np.sin(-a if rate < 0 else a) + rng.normal(0, 3)
        gz = rate + rng.normal(0, 1.2)
        rows.append([1, "dynamic", ph, ti, int(ti * 1000), mag, gz, ay + rng.normal(0, .01), az + rng.normal(0, .01)])
    with open(path, "w", newline="") as f:
        w = csv.writer(f); w.writerow(HDR); w.writerows(rows)
    return str(path)


def runs(tmp_path, n, **kw):
    return [baseline.load_run(synth(tmp_path / f"r{i}.csv", seed=i, **kw)) for i in range(n)]


def test_fit_recovers_params(tmp_path):
    vz = baseline.fit_virtual_z(runs(tmp_path, 3))
    assert abs(vz.oy + 60) < 8 and abs(vz.h - 300) < 12


def test_sense_follows_rotation_direction(tmp_path):
    a = baseline.fit_virtual_z(runs(tmp_path, 3, rate=30.0))
    b = baseline.fit_virtual_z(runs(tmp_path, 3, rate=-30.0))
    assert a.sense == -b.sense


def test_clean_residual_small(tmp_path):
    rs = runs(tmp_path, 3)
    vz = baseline.fit_virtual_z(rs)
    res = np.concatenate(baseline.residual_series(rs, vz))
    # the first window after start-up can carry a wrong initial sign (a few outliers per run)
    assert len(res) > 500 and np.median(np.abs(res)) < 3.0 and np.percentile(np.abs(res), 95) < 10.0


def test_accel_bias_recovered(tmp_path):
    b = baseline.accel_bias_yz(runs(tmp_path, 3))
    assert abs(b["y_g"] - 1.15) < 0.01 and abs(b["z_g"] + 0.87) < 0.01


def test_accel_bias_none_without_columns(tmp_path):
    r = runs(tmp_path, 2)
    for x in r:
        x.pop("accel_y_g"); x.pop("accel_z_g")
    assert baseline.accel_bias_yz(r) is None


def test_few_runs_no_cusum_but_warning(tmp_path):
    out = baseline.tune(runs(tmp_path, 4))
    assert out["cusum"] is None and out["warnings"] and out["mag_check"]["cutoff_deg"] > 0


def test_twenty_runs_gives_cusum(tmp_path):
    out = baseline.tune(runs(tmp_path, 20, secs=30))
    assert out["cusum"]["threshold"] > 0 and out["cusum"]["runs"] == 20 and not out["warnings"]


def test_empty_file_rejected(tmp_path):
    p = tmp_path / "e.csv"
    p.write_text(",".join(HDR) + "\n")
    with pytest.raises(ValueError):
        baseline.load_run(str(p))


def test_too_short_to_fit(tmp_path):
    with pytest.raises(ValueError):
        baseline.fit_virtual_z(runs(tmp_path, 1, secs=4))


def test_cli_writes_json(tmp_path):
    ps = [synth(tmp_path / f"c{i}.csv", seed=i) for i in range(3)]
    out = tmp_path / "b.json"
    tune_baseline.main(ps + ["--out", str(out)])
    d = json.loads(out.read_text())
    assert d["virtual_z"]["h"] > 0 and d["sources"] == sorted(ps)


def test_autocal_baseline_handles_field_shift_between_runs(tmp_path):
    rs = []
    for i, (oy, h) in enumerate([(-60, 300), (25, 340), (0, 320)]):
        rs.append(baseline.load_run(synth(tmp_path / f"s{i}.csv", seed=i, oy=oy, h=h, secs=45)))
    vz = baseline.fit_virtual_z(rs)
    pooled = np.concatenate(baseline.residual_series(rs, vz))
    cal = np.concatenate(baseline.residual_series(rs, vz, autocal_s=10.0))
    assert np.percentile(np.abs(cal), 95) < np.percentile(np.abs(pooled), 95)
    assert np.percentile(np.abs(cal), 95) < 10.0


def test_tune_records_autocal_in_json(tmp_path):
    out = baseline.tune(runs(tmp_path, 3, secs=45), autocal_s=12.0)
    assert out["mag_check"]["autocal_s"] == 12.0
