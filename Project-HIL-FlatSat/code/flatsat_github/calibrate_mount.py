"""
calibrate_mount.py — measure how the IMU bracket is oriented relative to the plate
===================================================================================
Run once after the bracket is glued/screwed down (and again if it is ever moved).

    python calibrate_mount.py --port COM4 --duration 12

While it records, turn the plate BY HAND about the motor axis, COUNTER-CLOCKWISE
as seen from above, at a steady ~30-90 degrees/s (motor unpowered, plate on its
bearing).  A smooth full turn or two is plenty; stopping and reversing is OK.

It writes mount_calibration.json, which main.py and main_closed_loop.py load
automatically.  No firmware change or reflash is needed.
"""

import argparse
import logging
import math
import sys
import time

import numpy as np

from core.mount import MountCorrection, DEFAULT_PATH
from core.serial_bridge import SerialBridge

logging.basicConfig(level=logging.WARNING)


def collect(bridge: SerialBridge, duration_s: float) -> np.ndarray:
    gyro = []
    t_end = time.time() + duration_s
    last_print = 0.0
    for pkt in bridge.stream():
        gyro.append(pkt.gyro)
        now = time.time()
        if now - last_print > 1.0:
            mag = math.degrees(math.sqrt(sum(x * x for x in pkt.gyro)))
            print(f"  {len(gyro):4d} packets   |gyro| = {mag:6.1f} deg/s", flush=True)
            last_print = now
        if now >= t_end:
            break
    return np.array(gyro, dtype=float)


def report(est, mc: MountCorrection, gyro: np.ndarray) -> None:
    u = est.axis_sensor
    print("\nResult")
    print(f"  spin axis in sensor frame : ({u[0]:+.3f}, {u[1]:+.3f}, {u[2]:+.3f})")
    print(f"  axis purity               : {est.purity:.3f}   (want >= 0.90)")
    print(f"  one-direction ratio       : {est.sign_ratio:.3f}   (want >= 0.50)")
    print(f"  RMS rate                  : {math.degrees(est.rms_rate):.1f} deg/s")
    print(f"  mount quaternion m        : ({mc.m[0]:+.4f}, {mc.m[1]:+.4f}, {mc.m[2]:+.4f}, {mc.m[3]:+.4f})")
    corrected = np.array([mc.rotate_vector(g) for g in gyro])
    mean = corrected.mean(axis=0)
    print(f"  mean corrected gyro (rad/s): ({mean[0]:+.3f}, {mean[1]:+.3f}, {mean[2]:+.3f})"
          f"   <- X,Y should be ~0, Z positive")


def main() -> int:
    ap = argparse.ArgumentParser(description="Measure IMU mounting orientation")
    ap.add_argument("--port", required=True, help="Telemetry port, e.g. COM4")
    ap.add_argument("--baud", default=9600, type=int)
    ap.add_argument("--rate", default=15, type=int)
    ap.add_argument("--duration", default=12.0, type=float, help="Seconds to record")
    ap.add_argument("--out", default=DEFAULT_PATH)
    ap.add_argument("--force", action="store_true",
                    help="Save even if the quality checks fail")
    args = ap.parse_args()

    # No mount here: we need the data exactly as received.
    bridge = SerialBridge.from_port(args.port, baud=args.baud, rate_hz=args.rate)
    print(f"Recording {args.duration:.0f}s. Turn the plate COUNTER-CLOCKWISE (from above) "
          f"about the motor axis by hand. Go!")
    try:
        gyro = collect(bridge, args.duration)
    finally:
        bridge.close()

    try:
        est = MountCorrection.estimate_spin_axis(gyro)
    except ValueError as e:
        print(f"\nCalibration failed: {e}")
        return 1

    mc = MountCorrection.from_spin_axis(
        est.axis_sensor,
        meta={"spin_axis_sensor": [float(x) for x in est.axis_sensor],
              "purity": est.purity, "sign_ratio": est.sign_ratio,
              "samples": est.n},
    )
    report(est, mc, gyro)

    if not est.ok and not args.force:
        print("\nNot saved: the motion was not clean enough. Turn the plate smoothly about "
              "the vertical axis only (no tilting) and one way, then re-run. "
              "Use --force to save anyway.")
        return 2

    mc.to_json(args.out)
    print(f"\nSaved {args.out}. main.py and main_closed_loop.py will use it automatically.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
