"""spin_truth.py - does the plate really turn at the commanded rate?

Spins at --rate for --seconds, integrates the (mount-corrected) gyro, and prints the turns
the gyro saw next to the turns the motor was commanded to make. YOU provide the third,
independent number: put a strip of tape on the plate edge and COUNT the physical turns.

    commanded turns = rate * seconds / 360   (minus a small spin-up allowance)
    gyro turns      = integral of the gyro
    your count      = tape mark passing a fixed point

If your count matches the commanded turns, the motor/microstepping is right. If the gyro
disagrees with both, the gyro scale is wrong.

Usage:  python spin_truth.py --tel-port COM4 --motor-port COM5 [--rate 30] [--seconds 120]
"""
import argparse, math, time
from core.mount import load_mount
from core.motor_controller import MotorController
from core.serial_bridge import SerialBridge

ap = argparse.ArgumentParser()
ap.add_argument("--tel-port", required=True)
ap.add_argument("--motor-port", required=True)
ap.add_argument("--rate", type=float, default=30.0, help="deg/s (positive = clockwise)")
ap.add_argument("--seconds", type=float, default=120.0)
ap.add_argument("--tel-baud", type=int, default=9600)
ap.add_argument("--mount", default=None)
a = ap.parse_args()

mount = load_mount(a.mount)
bridge = SerialBridge.from_port(a.tel_port, baud=a.tel_baud, rate_hz=15, mount=mount)
motor = MotorController(a.motor_port)
try:
    # settle: drain the startup backlog so the first sample is current
    for _ in range(30):
        bridge.read_one(timeout=0.5)
    print(f"Spinning at {a.rate:+.1f} deg/s for {a.seconds:.0f} s. WATCH THE TAPE MARK and count turns...")
    motor.spin(a.rate)
    t_start = time.time()
    prev_ms, total_deg, n = None, 0.0, 0
    for p in bridge.stream():
        w = math.degrees(p.gyro_z)                       # corrected spin-axis rate, + = CCW
        if prev_ms is not None and p.timestamp_ms > prev_ms:
            total_deg += w * (p.timestamp_ms - prev_ms) / 1000.0
            n += 1
        prev_ms = p.timestamp_ms
        if time.time() - t_start >= a.seconds:
            break
    motor.stop()
    t_stop_deg = abs(total_deg)
    wait = 3.0                                           # let the plate coast to a stop, still integrating
    t1 = time.time()
    for p in bridge.stream():
        if prev_ms is not None and p.timestamp_ms > prev_ms:
            total_deg += math.degrees(p.gyro_z) * (p.timestamp_ms - prev_ms) / 1000.0
        prev_ms = p.timestamp_ms
        if time.time() - t1 >= wait:
            break
finally:
    try:
        motor.stop()
    except Exception:
        pass
    bridge.close()

cmd_turns = abs(a.rate) * a.seconds / 360.0
gyro_turns = abs(total_deg) / 360.0
print(f"\nCommanded: {cmd_turns:.2f} turns   (rate x time, ignores the short spin-up/stop ramps)")
print(f"Gyro saw : {gyro_turns:.2f} turns   (ratio gyro/commanded = {gyro_turns / cmd_turns:.3f})")
print("Now compare with YOUR tape-mark count. All three should agree within a few percent")
print("(the ramps add/remove a fraction of a turn).")
