"""mag_sphere_test.py - is each magnetometer axis healthy?

Motor OFF. Pick up the PLATE (or just rotate it by hand) and slowly tumble it through ALL
orientations for the whole run - think "paint every direction". Each axis should then sweep the
full Earth field (about +-500 counts), if the board is healthy. An axis that sweeps far less than
the others is attenuated: a bad chip axis, or soft-iron material right next to it.

Raw SENSOR frame (no mount correction).
Usage:  python mag_sphere_test.py --port COM4 [--seconds 40] [--baud 9600]
"""
import argparse, time
import numpy as np
from core.serial_bridge import SerialBridge

ap = argparse.ArgumentParser()
ap.add_argument("--port", required=True)
ap.add_argument("--baud", type=int, default=9600)
ap.add_argument("--seconds", type=float, default=40)
a = ap.parse_args()

b = SerialBridge.from_port(a.port, baud=a.baud, rate_hz=15, mount=None)
print(f"Tumble the plate through ALL orientations for {a.seconds:.0f} s (slowly, smoothly)...")
rows, t0 = [], time.time()
try:
    for p in b.stream():
        rows.append([p.mag_x, p.mag_y, p.mag_z])
        if time.time() - t0 > a.seconds:
            break
finally:
    b.close()

M = np.array(rows[15:], dtype=float)
if len(M) < 100:
    raise SystemExit("Too few packets - check the link.")
lo, hi = M.min(0), M.max(0)
pp = hi - lo
centre = (hi + lo) / 2
print(f"\n{len(M)} samples, raw sensor axes, counts")
print("          X        Y        Z")
print(f"  min   {lo[0]:7.0f}  {lo[1]:7.0f}  {lo[2]:7.0f}")
print(f"  max   {hi[0]:7.0f}  {hi[1]:7.0f}  {hi[2]:7.0f}")
print(f"  p-p   {pp[0]:7.0f}  {pp[1]:7.0f}  {pp[2]:7.0f}   (healthy + full coverage: all three about 1000)")
print(f"  mid   {centre[0]:7.0f}  {centre[1]:7.0f}  {centre[2]:7.0f}   (hard-iron offset estimate)")
r = np.linalg.norm(M - centre, axis=1)
print(f"\n|field| after removing the offset: mean {r.mean():.0f}, spread {100 * r.std() / r.mean():.0f}% (a clean sphere: under ~10%)")
# axis-aligned ellipsoid fit (needs decent coverage): A x^2 + B y^2 + C z^2 + D x + E y + F z = 1
X = np.c_[M[:, 0] ** 2, M[:, 1] ** 2, M[:, 2] ** 2, M[:, 0], M[:, 1], M[:, 2]]
sol = np.linalg.lstsq(X, np.ones(len(M)), rcond=None)[0]
A, B, C, D, E, F = sol
if min(A, B, C) > 0:
    k = 1 + D * D / (4 * A) + E * E / (4 * B) + F * F / (4 * C)
    semi = np.sqrt(k / np.array([A, B, C]))
    print(f"ellipsoid semi-axes X/Y/Z: {semi[0]:.0f} / {semi[1]:.0f} / {semi[2]:.0f}   (ratio max/min {semi.max() / semi.min():.2f})")
spread = pp.max() / max(pp.min(), 1.0)
print()
if pp.min() < 300:
    print("COVERAGE: one axis moved < 300 counts. Tumble through more orientations and run again.")
elif spread > 1.6:
    weak = "XYZ"[int(np.argmin(pp))]
    print(f"AXIS PROBLEM: axis {weak} responds {pp.max() / pp.min():.1f}x less than the strongest. "
          f"Check for steel/magnets near the sensor, or the chip axis is bad.")
else:
    print("OK: all three axes respond about equally. Any remaining distortion is offset/soft-iron and correctable.")
