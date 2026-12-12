"""check_gyro_bias.py - measure gyro bias and noise with the plate STILL.

The bias on the spin axis is the number that sets how fast the attitude drifts:
    drift (deg/min) = bias (deg/s) * 60
Run with the motor OFF (12 V unplugged is fine) and the plate resting, untouched.

Usage:  python check_gyro_bias.py --port COM4 [--seconds 60] [--baud 9600]
"""
import argparse, math, time
import numpy as np
from core.mount import load_mount
from core.serial_bridge import SerialBridge

ap = argparse.ArgumentParser()
ap.add_argument("--port", required=True)
ap.add_argument("--baud", type=int, default=9600)
ap.add_argument("--seconds", type=float, default=60)
ap.add_argument("--mount", default=None)
a = ap.parse_args()

mount = load_mount(a.mount)
b = SerialBridge.from_port(a.port, baud=a.baud, rate_hz=15, mount=mount)
print(f"Keep the plate STILL for {a.seconds:.0f} s (don't touch the table either)...")
rows, t0 = [], time.time()
try:
    for p in b.stream():
        rows.append([math.degrees(p.gyro_x), math.degrees(p.gyro_y), math.degrees(p.gyro_z)])
        if time.time() - t0 > a.seconds:
            break
finally:
    b.close()

g = np.array(rows[15:])                       # drop the first second (startup backlog / settling)
if len(g) < 100:
    raise SystemExit("Too few packets - check the link.")
mean, std = g.mean(axis=0), g.std(axis=0)
# split into halves: a bias that changes between halves means the sensor is still warming up (or the plate moved)
h = len(g) // 2
half = (g[:h].mean(axis=0), g[h:].mean(axis=0))
print(f"\n{len(g)} samples ({'mount-corrected' if mount else 'RAW sensor frame'}), deg/s")
print("            X          Y          Z (spin axis)")
print(f"  bias   {mean[0]:+8.3f}   {mean[1]:+8.3f}   {mean[2]:+8.3f}")
print(f"  noise  {std[0]:8.3f}   {std[1]:8.3f}   {std[2]:8.3f}   (std per sample)")
print(f"  1st half bias Z {half[0][2]:+.3f}, 2nd half {half[1][2]:+.3f}")
drift = mean[2] * 60.0
print(f"\nSpin-axis drift if uncorrected: {drift:+.1f} deg/min")
verdict = []
if np.abs(std).max() > 1.0:
    verdict.append("MOVED: noise is large - the plate or table was disturbed. Re-run.")
if abs(half[0][2] - half[1][2]) > 0.05:
    verdict.append("DRIFTING: bias changed between halves (sensor warming up?). Let it sit 5 min and re-run.")
if not verdict:
    verdict.append("OK: bias is small and stable." if abs(mean[2]) <= 0.1 else
                   "BIAS > 0.1 deg/s: worth a software bias correction (tell me and I'll add it).")
print("\n".join(verdict))
