"""
main_closed_loop.py — FlatSat closed-loop spin controller entry point
=========================================================================
Bridges live IMU telemetry (HC-05, wireless) with motor speed commands
(Nano ESP32, USB-wired) into a single PI control loop, so the FlatSat's
ACTUAL measured rotation rate tracks a TARGET rate — correcting for
motor friction/load losses in real time, using raw gyro feedback
(independent of the physics engine / attack detection pipeline — see
project notes on why the control loop stays decoupled from anything
that could be adversarially spoofed during an attack-injection run).

Usage:
    python main_closed_loop.py --tel-port COM4 --motor-port COM5 --target 30

    # Bounded test run (stops after N control updates instead of running forever):
    python main_closed_loop.py --tel-port COM4 --motor-port COM5 --target 30 --max-updates 10

    # Tune the controller gains if convergence is too slow/oscillates:
    python main_closed_loop.py --tel-port COM4 --motor-port COM5 --target 30 --kp 0.3 --ki 0.02
"""

import argparse
import logging

from core.serial_bridge import SerialBridge
from core.motor_controller import MotorController
from core.closed_loop import ClosedLoopController

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)


def main():
    parser = argparse.ArgumentParser(description="FlatSat closed-loop spin controller")

    parser.add_argument("--tel-port",   required=True,
                         help="Telemetry serial port (HC-05 Bluetooth COM port, e.g. COM4)")
    parser.add_argument("--tel-baud",   default=9600, type=int,
                         help="Telemetry baud rate (confirmed working: 9600)")
    parser.add_argument("--tel-rate",   default=15, type=int,
                         help="Telemetry packet rate Hz")

    parser.add_argument("--motor-port", required=True,
                         help="Motor controller serial port (Nano ESP32 USB, e.g. COM5)")
    parser.add_argument("--motor-baud", default=115200, type=int,
                         help="Motor controller baud rate")

    parser.add_argument("--target",     required=True, type=float,
                         help="Target rotation rate, degrees/second")

    parser.add_argument("--kp",         default=0.5, type=float,
                         help="Proportional gain")
    parser.add_argument("--ki",         default=0.05, type=float,
                         help="Integral gain")
    parser.add_argument("--update-interval", default=0.5, type=float,
                         help="Seconds between control corrections")
    parser.add_argument("--smoothing-window", default=6, type=int,
                         help="Number of gyro readings averaged per control step")
    parser.add_argument("--rate-sign", default="auto", choices=["auto", "1", "-1"],
                         help="Gyro sign vs motor direction. auto = measure it by spinning "
                              "open-loop for a few seconds before closing the loop")
    parser.add_argument("--probe-seconds", default=4.0, type=float,
                         help="Measurement time for the automatic direction probe")
    parser.add_argument("--mount", default=None,
                         help="IMU mount calibration JSON (default: ./mount_calibration.json if present)")

    parser.add_argument("--max-updates", default=None, type=int,
                         help="Stop after N control updates (omit to run until Ctrl+C)")

    args = parser.parse_args()

    log.info(f"Connecting to telemetry: {args.tel_port} @ {args.tel_baud} baud")
    from core.mount import load_mount
    mount = load_mount(args.mount)
    if mount is None:
        log.warning("No mount calibration found: gyro Z is assumed to be the spin "
                    "axis. Run calibrate_mount.py first, or the loop may read the wrong axis.")
    bridge = SerialBridge.from_port(args.tel_port, baud=args.tel_baud,
                                    rate_hz=args.tel_rate, mount=mount)

    log.info(f"Connecting to motor controller: {args.motor_port} @ {args.motor_baud} baud")
    motor = MotorController(args.motor_port, baud=args.motor_baud)

    controller = ClosedLoopController(
        bridge=bridge,
        motor=motor,
        target_deg_s=args.target,
        kp=args.kp,
        ki=args.ki,
        update_interval_s=args.update_interval,
        smoothing_window=args.smoothing_window,
        rate_sign=None if args.rate_sign == "auto" else float(args.rate_sign),
        probe_seconds=args.probe_seconds,
    )

    try:
        controller.run(max_updates=args.max_updates)
    finally:
        bridge.close()
        motor.close()
        log.info("Shutdown complete.")


if __name__ == "__main__":
    main()
