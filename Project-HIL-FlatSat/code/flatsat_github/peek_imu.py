"""peek_imu.py - live raw view of telemetry. Turn the plate by hand and watch which numbers change.
Usage: python peek_imu.py --port COM4 [--baud 9600] [--seconds 20]"""
import argparse, math, time
from core.serial_bridge import SerialBridge

ap = argparse.ArgumentParser()
ap.add_argument("--port", required=True)
ap.add_argument("--baud", type=int, default=9600)
ap.add_argument("--seconds", type=float, default=20)
a = ap.parse_args()

b = SerialBridge.from_port(a.port, baud=a.baud, rate_hz=15)
t0 = time.time(); n = 0; prev = None; same = 0
q_prev = None; t_prev = None; q_total = 0.0; g_total = 0.0
print("  ms      quaternion (w x y z)              gyro deg/s (x y z)       mag")
try:
    for p in b.stream():
        n += 1
        cur = (p.q_w, p.q_x, p.q_y, p.q_z, p.gyro_x, p.gyro_y, p.gyro_z)
        # how far did the QUATERNION turn vs how far does the GYRO say we turned?
        if q_prev is not None and p.timestamp_ms > t_prev:
            d = abs(sum(a * b for a, b in zip(q_prev, (p.q_w, p.q_x, p.q_y, p.q_z))))
            q_total += math.degrees(2.0 * math.acos(min(1.0, d)))
            g_total += math.degrees(math.sqrt(p.gyro_x**2 + p.gyro_y**2 + p.gyro_z**2)) * (p.timestamp_ms - t_prev) / 1000.0
        q_prev = (p.q_w, p.q_x, p.q_y, p.q_z); t_prev = p.timestamp_ms
        same += (cur == prev); prev = cur
        if n % 5 == 0:
            g = [math.degrees(v) for v in (p.gyro_x, p.gyro_y, p.gyro_z)]
            print(f"{p.timestamp_ms:7d}  {p.q_w:+.3f} {p.q_x:+.3f} {p.q_y:+.3f} {p.q_z:+.3f}   "
                  f"{g[0]:+8.1f} {g[1]:+8.1f} {g[2]:+8.1f}   {p.mag_x} {p.mag_y} {p.mag_z}")
        if time.time() - t0 > a.seconds:
            break
finally:
    b.close()
print(f"\n{n} packets, {same} were exact repeats of the previous one")
print(f"quaternion turned {q_total:.0f} deg; gyro says the plate turned {g_total:.0f} deg")
if g_total < 90:
    print("INCONCLUSIVE: the plate barely turned. Start SPIN 30 a few seconds in and run at least 20 s.")
else:
    ratio = q_total / g_total
    print(f"ratio quaternion/gyro = {ratio:.2f}")
    print("PASS: the quaternion tracks the spin." if 0.85 <= ratio <= 1.15 else
          "FAIL: the quaternion does not track the gyro (expected ratio 0.85-1.15). Old firmware still flashed?")
