"""characterize.py - the 3-test calibration data set (static / dynamic / easing), 5 runs each.

    python characterize.py --tel-port COM4 --motor-port COM5
        [--rate 30] [--runs 5] [--tests static,dynamic,easing]
        [--static-seconds 60] [--dynamic-seconds 60]

Tests (all with the plate on its bearing, 12 V on):
  static   motor stopped, no motion                               (record --static-seconds)
  dynamic  spin up to --rate, hold --dynamic-seconds, stop        (same speed every run)
  easing   spin up to --rate, hold ~10 s, STOP and record the slow-down + the rest after it

Writes data/characterization_<time>/<test>_run<N>.csv + meta.json.  One row per telemetry packet
(~15 Hz).  Columns: raw SENSOR-frame gyro (deg/s) and mag (counts), plus BODY-frame versions
(mount-corrected; body Z = spin axis), the quaternion, host time t_s and the Mega's own ms clock.
Accelerometer: the Mega sends a short type-B accel packet every 4th slot (~3.7 Hz).  Each row
carries the LATEST accel sample (forward-filled): sensor-frame and body-frame in g, plus
accel_age_ms = how old that sample is on the Mega's clock (blank until the first one arrives, or
if the firmware has not been updated).
"""
import argparse, csv, json, math, os, threading, time
from datetime import datetime
import numpy as np
from core.mount import load_mount, MountCorrection
from core.serial_bridge import SerialBridge

HEADER = ["run", "test", "phase", "t_s", "mega_ms", "q_w", "q_x", "q_y", "q_z",
          "gyro_x_dps", "gyro_y_dps", "gyro_z_dps", "mag_x", "mag_y", "mag_z",
          "body_gyro_x_dps", "body_gyro_y_dps", "body_gyro_z_dps", "body_mag_x", "body_mag_y", "body_mag_z",
          "accel_x_g", "accel_y_g", "accel_z_g", "body_accel_x_g", "body_accel_y_g", "body_accel_z_g", "accel_age_ms"]
ACCEL_LSB_PER_G = 16384.0
ACCEL_STEPS_S2 = 800.0     # from stepper_controller_smooth.ino (documentation only, written to meta.json)
D = math.degrees


def drain(bridge, seconds):
    """Read and throw away packets for `seconds` so no stale backlog is left in the buffer."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        bridge.read_one(timeout=0.2)


def _accel_cols(bridge, mount, mega_ms):
    """Latest accel sample as 7 columns (sensor g x3, body g x3, age ms); blanks if none yet."""
    a = bridge.accel_latest
    if a is None:
        return [""] * 7
    g = np.array(a.counts, dtype=float) / ACCEL_LSB_PER_G
    body = mount.rotate_vector(g)
    return [round(float(x), 5) for x in g] + [round(float(x), 5) for x in body] + [mega_ms - a.timestamp_ms]


def _row(run, test, phase, t, p, b, accel=None):
    return [run, test, phase, round(t, 4), p.timestamp_ms, p.q_w, p.q_x, p.q_y, p.q_z,
            D(p.gyro_x), D(p.gyro_y), D(p.gyro_z), p.mag_x, p.mag_y, p.mag_z,
            D(b.gyro_x), D(b.gyro_y), D(b.gyro_z), b.mag_x, b.mag_y, b.mag_z] + (accel or [""] * 7)


def record_run(bridge, motor, mount, test, run, steps, events):
    """steps: list of dict(phase, seconds, action=None, until_done=False). Returns the rows."""
    rows, t0 = [], time.monotonic()
    for st in steps:
        th, err = None, []
        if st.get("action"):
            def wrap(fn=st["action"], e=err, name=st["phase"]):
                sent = time.monotonic() - t0
                try:
                    resp = fn()
                except Exception as ex:                      # reported in the main thread below
                    e.append(ex); resp = f"ERROR {ex}"
                events.append({"run": run, "test": test, "step": name, "sent_s": round(sent, 4),
                               "done_s": round(time.monotonic() - t0, 4), "response": resp})
            th = threading.Thread(target=wrap, daemon=True)
            th.start()
        end = time.monotonic() + st.get("seconds", 0)
        while True:
            busy = st.get("until_done") and th is not None and th.is_alive()
            if time.monotonic() >= end and not busy:
                break
            p = bridge.read_one(timeout=0.2)
            if p is None:
                continue
            rows.append(_row(run, test, st["phase"], time.monotonic() - t0, p, mount.apply(p),
                             _accel_cols(bridge, mount, p.timestamp_ms)))
        if err:
            raise err[0]
    return rows


def summarize(rows, test, rate):
    a = np.array([[r[3], r[4]] + r[9:21] for r in rows], dtype=float)  # cols: t, ms, gyro3, mag3, body_gyro3 (8:11), body_mag3
    n = len(a)
    ms = a[:, 1]
    gaps = np.diff(ms) / 1000.0
    out = {"packets": n, "rate_hz": round(float(n / max(a[-1, 0] - a[0, 0], 1e-9)), 2),
           "max_gap_s": round(float(gaps.max()), 3) if len(gaps) else None}
    ph = np.array([r[2] for r in rows])
    if test == "static":
        m = ph == "static"
        out["body_gyro_mean_dps"] = [round(float(x), 3) for x in a[m][:, 8:11].mean(0)]
        out["body_gyro_std_dps"] = [round(float(x), 3) for x in a[m][:, 8:11].std(0)]
        out["moved"] = bool(a[m][:, 8:11].std(0).max() > 1.0)
    else:
        m = ph == "steady"
        if m.any():
            gz = a[m][:, 10]
            out["steady_gz_mean_dps"] = round(float(gz.mean()), 3)
            out["steady_gz_std_dps"] = round(float(gz.std()), 3)
            out["steady_over_commanded"] = round(abs(float(gz.mean())) / rate, 3)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tel-port", required=True)
    ap.add_argument("--motor-port", required=True)
    ap.add_argument("--tel-baud", type=int, default=9600)
    ap.add_argument("--rate", type=float, default=30.0, help="top speed, deg/s (positive = clockwise)")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--tests", default="static,dynamic,easing")
    ap.add_argument("--static-seconds", type=float, default=60.0)
    ap.add_argument("--dynamic-seconds", type=float, default=60.0)
    ap.add_argument("--rest", type=float, default=3.0, help="s of recorded stillness before spin-up")
    ap.add_argument("--settle", type=float, default=4.0, help="s after the SPIN command before 'steady' starts")
    ap.add_argument("--easing-hold", type=float, default=10.0, help="s at top speed before STOP in the easing test")
    ap.add_argument("--after", type=float, default=5.0, help="s recorded after the plate has stopped")
    ap.add_argument("--pause", type=float, default=5.0, help="s between runs")
    ap.add_argument("--mount", default=None)
    ap.add_argument("--out", default="data")
    a = ap.parse_args()

    tests = [t.strip() for t in a.tests.split(",") if t.strip()]
    for t in tests:
        if t not in ("static", "dynamic", "easing"):
            raise SystemExit(f"unknown test {t!r}")
    mount = load_mount(a.mount)
    if mount is None:
        print("WARNING: no mount_calibration.json - body-frame columns equal the raw sensor frame.")
        mount = MountCorrection.identity()
    mount = mount.without_mag()

    from core.motor_controller import MotorController
    outdir = os.path.join(a.out, "characterization_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    os.makedirs(outdir, exist_ok=True)
    meta = {"created": datetime.now().isoformat(timespec="seconds"), "args": vars(a),
            "firmware_accel_steps_s2": ACCEL_STEPS_S2, "mount_is_identity": mount.is_identity,
            "note": "sensor-frame = raw, body-frame = mount-corrected; accel columns are the latest type-B sample (forward-filled)",
            "runs": [], "events": []}
    bridge = SerialBridge.from_port(a.tel_port, baud=a.tel_baud, rate_hz=15, mount=None)
    motor = MotorController(a.motor_port)
    events = meta["events"]
    spin = lambda: motor.spin(a.rate)
    stop = lambda: motor.stop()
    try:
        drain(bridge, 2.0)
        print(f"Output folder: {outdir}")
        for test in tests:
            for run in range(1, a.runs + 1):
                motor.stop()
                drain(bridge, a.pause)
                if test == "static":
                    steps = [dict(phase="static", seconds=a.static_seconds)]
                elif test == "dynamic":
                    steps = [dict(phase="rest", seconds=a.rest),
                             dict(phase="ramp", seconds=a.settle, action=spin),
                             dict(phase="steady", seconds=a.dynamic_seconds),
                             dict(phase="stopping", seconds=0, action=stop, until_done=True),
                             dict(phase="after", seconds=a.after)]
                else:
                    steps = [dict(phase="rest", seconds=a.rest),
                             dict(phase="ramp", seconds=a.settle, action=spin),
                             dict(phase="steady", seconds=a.easing_hold),
                             dict(phase="stopping", seconds=0, action=stop, until_done=True),
                             dict(phase="after", seconds=a.after)]
                print(f"[{test} run {run}/{a.runs}] recording...", flush=True)
                rows = record_run(bridge, motor, mount, test, run, steps, events)
                path = os.path.join(outdir, f"{test}_run{run}.csv")
                with open(path, "w", newline="") as f:
                    w = csv.writer(f); w.writerow(HEADER); w.writerows(rows)
                s = summarize(rows, test, a.rate)
                meta["runs"].append({"test": test, "run": run, "file": os.path.basename(path), **s})
                with open(os.path.join(outdir, "meta.json"), "w") as f:
                    json.dump(meta, f, indent=2)
                print("   ", s)
                if s["rate_hz"] < 12:
                    print("    WARNING: packet rate below 12 Hz - check the radio link.")
                if test == "static" and s["moved"]:
                    print("    WARNING: the plate moved during the static run - redo it.")
                if test != "static" and s.get("steady_over_commanded", 1) < 0.5:
                    print("    PLATE NOT TURNING at the commanded rate - stopping the suite.")
                    raise SystemExit(1)
        print(f"\nDone. Plot with:  python plot_characterization.py {outdir}")
    finally:
        try:
            motor.stop()
        except Exception:
            pass
        bridge.close()


if __name__ == "__main__":
    main()
