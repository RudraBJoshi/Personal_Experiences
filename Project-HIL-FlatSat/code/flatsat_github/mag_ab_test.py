"""mag_ab_test.py - is the weak magnetometer axis caused by the MOTOR or by the sensor itself?

Run it twice with the same settings and compare the two printed tables:

  1) MOTOR OFF - you turn the plate by hand (12 V supply off, or driver disabled):
        python mag_ab_test.py --tel-port COM4 --mode hand --seconds 60
     Turn the plate slowly and steadily about the vertical (spin) axis, about 3 full turns in the 60 s.

  2) MOTOR ON - the stepper spins the plate:
        python mag_ab_test.py --tel-port COM4 --motor-port COM5 --mode motor --seconds 60 --rate 30

Raw SENSOR-frame magnetometer counts are used (no mount correction), so the two runs are directly
comparable.  The spin axis is the axis with the smallest swing; the other two axes are the
horizontal ones, and they should swing by about the same amount (about +-260 counts).
Writes mag_ab_<mode>.csv.
"""
import argparse, csv, math, time
import numpy as np

N_BINS = 12


def analyze(mag, gyro_dps, ts_s):
    """mag: (n,3) counts, gyro_dps: (n,3) deg/s (sensor frame), ts_s: (n,) seconds. Returns a dict."""
    mag = np.asarray(mag, float); gyro = np.asarray(gyro_dps, float); t = np.asarray(ts_s, float)
    pp = mag.max(0) - mag.min(0)                           # raw peak-to-peak (spikes inflate it)
    lo, hi = np.percentile(mag, [2, 98], axis=0)
    swing = hi - lo                                        # 2nd-98th percentile swing (ignores spikes)
    amp = mag.std(0) * 2 * math.sqrt(2)                    # sine-equivalent peak-to-peak from the std
    spin_axis = int(np.argmin(amp))                        # least swing = along the spin axis
    h = [i for i in range(3) if i != spin_axis]
    a, b = h
    big, small = (a, b) if amp[a] >= amp[b] else (b, a)
    ratio = float(amp[big] / max(amp[small], 1e-9))        # robust: uses std, not peak-to-peak
    # angular coverage in the horizontal plane (centred on the midpoint of each axis)
    ca = (mag[:, a].max() + mag[:, a].min()) / 2
    cb = (mag[:, b].max() + mag[:, b].min()) / 2
    ang = np.arctan2(mag[:, b] - cb, mag[:, a] - ca)
    bins = np.histogram(ang, bins=N_BINS, range=(-math.pi, math.pi))[0]
    covered = int((bins > 0).sum())
    # turns from the gyro (sensor-frame magnitude is robust to which axis spins)
    dt = np.diff(t, prepend=t[0])
    wmag = np.linalg.norm(gyro, axis=1)
    turns = float(np.sum(wmag * dt) / 360.0)
    return {"p2p": pp, "swing": swing, "amp": amp, "min": mag.min(0), "max": mag.max(0), "std": mag.std(0), "spin_axis": spin_axis,
            "horiz": (a, b), "ratio": ratio, "weak_axis": small, "bins_covered": covered, "turns": turns,
            "n": len(mag)}


def verdict(r):
    if r["turns"] < 1.0 or r["bins_covered"] < 9:
        return (f"NOT ENOUGH ROTATION ({r['turns']:.1f} turns, {r['bins_covered']}/{N_BINS} angle bins). "
                "Turn the plate through at least 1 full turn, steadily, and rerun.")
    if r["ratio"] < 1.5:
        return f"OK: both horizontal axes swing alike (ratio {r['ratio']:.2f})."
    return (f"WEAK AXIS: sensor {'XYZ'[r['weak_axis']]} swings {r['ratio']:.1f}x less than "
            f"sensor {'XYZ'[r['horiz'][0] if r['horiz'][1] == r['weak_axis'] else r['horiz'][1]]}.")


def report(r, mode):
    print(f"\n=== MAG A/B  mode={mode}  ({r['n']} samples, {r['turns']:.1f} turns, "
          f"{r['bins_covered']}/{N_BINS} angle bins) ===")
    print("axis   min     max   peak-peak  swing(2-98%)  std   sine-amp(std)")
    for i, n in enumerate("XYZ"):
        tag = "  <- spin axis" if i == r["spin_axis"] else ""
        print(f"  {n}  {r['min'][i]:7.0f} {r['max'][i]:7.0f} {r['p2p'][i]:8.0f} {r['swing'][i]:11.0f} "
              f"{r['std'][i]:7.1f} {r['amp'][i]:9.0f}{tag}")
    print("(peak-peak is inflated by spikes; compare sine-amp, it comes from the std.)")
    print(f"horizontal axis ratio (big/small sine-amp): {r['ratio']:.2f}   (expected about 1.0)")
    print("VERDICT:", verdict(r))


def record(bridge, seconds, motor=None, rate=30.0):
    rows, t0 = [], time.monotonic()
    if motor is not None:
        motor.spin(rate)
        t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < seconds:
            p = bridge.read_one(timeout=0.3)
            if p is None:
                continue
            rows.append([time.monotonic() - t0, p.mag_x, p.mag_y, p.mag_z,
                         math.degrees(p.gyro_x), math.degrees(p.gyro_y), math.degrees(p.gyro_z)])
    finally:
        if motor is not None:
            motor.stop()
    return np.array(rows, float)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tel-port", required=True)
    ap.add_argument("--motor-port", default=None)
    ap.add_argument("--tel-baud", type=int, default=9600)
    ap.add_argument("--mode", choices=["hand", "motor"], required=True)
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--rate", type=float, default=30.0, help="deg/s in motor mode")
    a = ap.parse_args()
    if a.mode == "motor" and not a.motor_port:
        raise SystemExit("motor mode needs --motor-port")
    from core.serial_bridge import SerialBridge
    bridge = SerialBridge.from_port(a.tel_port, baud=a.tel_baud, rate_hz=15, mount=None)
    motor = None
    try:
        if a.mode == "motor":
            from core.motor_controller import MotorController
            motor = MotorController(a.motor_port)
            print(f"Spinning at {a.rate} deg/s for {a.seconds:.0f} s ...")
        else:
            print(f"MOTOR OFF. Turn the plate by hand slowly and steadily about the vertical axis, "
                  f"about 3 full turns in {a.seconds:.0f} s. Starting in 5 s ...")
            time.sleep(5)
            print("GO")
        data = record(bridge, a.seconds, motor, a.rate)
    finally:
        bridge.close()
    if len(data) < 20:
        raise SystemExit("too few packets - check the telemetry link")
    out = f"mag_ab_{a.mode}.csv"
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_s", "mag_x", "mag_y", "mag_z", "gyro_x_dps", "gyro_y_dps", "gyro_z_dps"])
        w.writerows(data.tolist())
    r = analyze(data[:, 1:4], data[:, 4:7], data[:, 0])
    report(r, a.mode)
    print(f"saved {out}")


if __name__ == "__main__":
    main()
