"""calibrate_mag.py - fit the in-plane magnetometer ellipse while the plate turns.

Motor mode : python calibrate_mag.py --tel-port COM4 --motor-port COM5 [--rate 30] [--seconds 60]
Hand mode  : python calibrate_mag.py --tel-port COM4 --seconds 60     (12 V OFF, turn the plate by hand, steady)
Add --save to write the correction into mount_calibration.json (only happens if the fit passes its quality gate).
Reports the fit; with --save and a good fit, saves it. Run mount calibration first.
"""
import argparse, time
import numpy as np
from core.mount import load_mount, fit_mag_ellipse, DEFAULT_PATH
from core.serial_bridge import SerialBridge

ap = argparse.ArgumentParser()
ap.add_argument("--tel-port", required=True)
ap.add_argument("--motor-port", default=None)
ap.add_argument("--rate", type=float, default=30.0)
ap.add_argument("--seconds", type=float, default=60.0)
ap.add_argument("--tel-baud", type=int, default=9600)
ap.add_argument("--mount", default=None)
ap.add_argument("--save", action="store_true")
a = ap.parse_args()

mount = load_mount(a.mount)
if mount is None:
    raise SystemExit("No mount_calibration.json - run calibrate_mount.py first.")
raw_mount = mount.without_mag()                    # fit on the uncorrected-by-mag body frame
bridge = SerialBridge.from_port(a.tel_port, baud=a.tel_baud, rate_hz=15, mount=raw_mount)
motor = None
if a.motor_port:
    from core.motor_controller import MotorController
    motor = MotorController(a.motor_port)
rows, gz, ts = [], [], []
try:
    for _ in range(30):
        bridge.read_one(timeout=0.5)
    if motor:
        motor.spin(a.rate)
        print(f"Spinning at {a.rate:+.0f} deg/s for {a.seconds:.0f} s...")
    else:
        print(f"Turn the plate by hand, steady, for {a.seconds:.0f} s...")
    t0 = time.time()
    for p in bridge.stream():
        rows.append([p.mag_x, p.mag_y, p.mag_z]); gz.append(p.gyro_z); ts.append(p.timestamp_ms)
        if time.time() - t0 > a.seconds:
            break
finally:
    if motor:
        try: motor.stop()
        except Exception: pass
    bridge.close()

B = np.array(rows[20:], dtype=float)
np.savetxt("mag_run.csv", np.c_[np.array(ts[20:]), B], delimiter=",", fmt="%.0f", header="ms,x,y,z")
t = np.array(ts[20:], dtype=float) / 1000.0
g = np.degrees(np.array(gz[20:]))
turns = np.sum(g[1:] * np.diff(t)) / 360.0
print(f"{len(B)} samples; gyro says the plate turned {turns:+.2f} turns (need >= 2 in one direction)")
print("axis      min      max      std   (mount-corrected body frame; x,y = in-plane, z = spin axis)")
for i, n in enumerate("xyz"):
    print(f"  {n}  {B[:, i].min():7.0f}  {B[:, i].max():7.0f}  {B[:, i].std():7.1f}")
try:
    fit = fit_mag_ellipse(B)
except ValueError as e:
    print("FIT FAILED:", e)
    print("Saved the raw run to mag_run.csv - paste the table above to me.")
    raise SystemExit(1)
print(f"semi-axes {fit.semi_major:.0f} / {fit.semi_minor:.0f}  (ratio {fit.ratio:.2f}; 1.0 = perfect circle)")
print(f"centre {fit.center[0]:.0f}, {fit.center[1]:.0f}   axial z {fit.z_mean:.0f} +- {fit.z_std:.0f}")
print(f"coverage {fit.coverage}/12 bins, first-half vs second-half disagreement {fit.half_diff_pct:.0f}%")
print("QUALITY:", "OK" if fit.ok else "NOT OK (do not trust this fit)")
if a.save:
    if fit.ok:
        mount.with_mag(fit.center, fit.w).to_json(a.mount or DEFAULT_PATH)
        print("Saved mag correction.")
    else:
        print("Not saved - fit failed its quality gate.")
