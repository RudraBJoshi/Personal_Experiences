"""
closed_loop.py — FlatSat closed-loop spin rate controller
============================================================
Uses the IMU's measured angular velocity (gyro, after mounting-orientation
correction) as feedback to automatically correct the stepper motor's
commanded speed, so the ACTUAL rotation rate tracks the TARGET rate —
rather than trusting the motor's open-loop commanded speed blindly.

Why this matters: the motor's commanded speed (via SPIN <deg/s>) assumes
ideal, frictionless operation. In reality, load, friction, and current
limit headroom mean the actual rotation rate can drift from what was
commanded. This controller closes that loop using real sensor feedback.

Architecture:
    SerialBridge (telemetry in, HC-05)  ──┐
                                            ├──> ClosedLoopController
    MotorController (commands out, Nano) ──┘

Usage:
    from core.serial_bridge import SerialBridge
    from core.motor_controller import MotorController
    from core.closed_loop import ClosedLoopController

    bridge = SerialBridge.from_port("COM4", baud=9600, rate_hz=15)
    motor  = MotorController("COM_NANO_PORT")  # replace with actual port

    controller = ClosedLoopController(
        bridge=bridge,
        motor=motor,
        target_deg_s=30.0,
    )
    controller.run()   # blocks, runs until Ctrl+C
"""

import time
import logging
from dataclasses import dataclass, field
from collections import deque
from typing import Optional

import numpy as np

from core.serial_bridge import SerialBridge
from core.motor_controller import MotorController
from core.packet import TelemetryPacket

log = logging.getLogger(__name__)


# ── control loop state ─────────────────────────────────────────────────────────
@dataclass
class ControlLoopStats:
    target_deg_s      : float
    measured_deg_s     : float = 0.0
    commanded_deg_s     : float = 0.0
    error_deg_s        : float = 0.0
    integral_term      : float = 0.0
    updates            : int   = 0
    last_update_time   : float = 0.0


class ClosedLoopController:
    """
    PI (proportional-integral) controller that adjusts the motor's
    commanded speed based on the IMU's actual measured rotation rate.

    The measured rate is taken from the gyro's Z-component, which is the
    spin axis ONLY after the bridge's mount correction has been applied
    (run calibrate_mount.py once; main_closed_loop.py auto-loads
    mount_calibration.json). Without it, the sensor's own axes are used
    and Z is just whatever the bracket happens to point along.
    GYRO_AXIS_INDEX below should stay 2 once calibrated.

    Parameters
    ----------
    bridge : SerialBridge
        Already-connected telemetry bridge (real hardware or simulator).
    motor : MotorController
        Already-connected motor controller.
    target_deg_s : float
        Desired rotation rate in degrees/second.
    kp : float
        Proportional gain — how aggressively to correct based on
        instantaneous error. Start conservative (e.g. 0.5) and increase
        if correction feels too slow; decrease if it oscillates.
    ki : float
        Integral gain — corrects persistent steady-state error (e.g.
        motor always running slightly slow due to friction) that
        proportional-only control can't fully eliminate. Start small
        (e.g. 0.05) since integral windup can cause overshoot/oscillation
        if too aggressive.
    update_interval_s : float
        How often to send a corrected SPIN command. At 15Hz telemetry,
        each update_interval_s window contains roughly
        (update_interval_s / 0.067s) packets to average over — don't
        shrink this so far that smoothing_window no longer fits within
        one interval's worth of fresh data (see smoothing_window below).
        0.5s is a tighter, more responsive default that still averages
        over ~7-8 real packets per update.
    smoothing_window : int
        Number of recent gyro readings to average before computing
        error. Should roughly match how many packets arrive per
        update_interval_s (~15 packets/sec × update_interval_s) so the
        controller isn't averaging in stale data from a previous
        update cycle.
    max_correction_per_update : float
        Safety clamp — max change (deg/s) allowed in a single update,
        preventing the controller from commanding an abrupt, jarring
        speed change even if the raw PI output would suggest one.
    integral_windup_limit : float
        Clamp on the accumulated integral term, preventing runaway
        correction if the motor is persistently unable to reach target
        (e.g. mechanically stalled) — without this, the integral term
        could grow unbounded and cause a large overshoot once whatever
        was blocking the motor is cleared.
    """

    GYRO_AXIS_INDEX = 2   # 0=gyro_x, 1=gyro_y, 2=gyro_z — verify against
                           # imu.cpp's verify_mounting_rotation() test first

    def __init__(
        self,
        bridge                     : SerialBridge,
        motor                      : MotorController,
        target_deg_s               : float,
        kp                         : float = 0.5,
        ki                         : float = 0.05,
        update_interval_s          : float = 0.5,
        smoothing_window           : int   = 6,
        max_correction_per_update  : float = 10.0,
        integral_windup_limit      : float = 20.0,
        rate_sign                  : Optional[float] = None,
        probe_seconds              : float = 4.0,
        probe_settle_s             : float = 1.5,
        min_probe_fraction         : float = 0.25,
        max_command_multiple       : float = 2.0,
    ):
        if abs(target_deg_s) < 1e-6:
            raise ValueError("target_deg_s must be non-zero")
        self.bridge  = bridge
        self.motor   = motor
        self.target_deg_s = target_deg_s

        self.kp = kp
        self.ki = ki
        self.update_interval_s = update_interval_s
        self.max_correction_per_update = max_correction_per_update
        self.integral_windup_limit = integral_windup_limit

        # Sign convention: SPIN > 0 is whichever way the wiring makes it go, and the
        # calibrated gyro axis points along +Z by the right-hand rule, so the two
        # may disagree. rate_sign (+1/-1) flips the gyro so that "positive command"
        # always means "positive measured rate". None = measure it in run() by
        # spinning open-loop for probe_seconds (probe_direction()).
        self.rate_sign = rate_sign
        self.probe_seconds = probe_seconds
        self.probe_settle_s = probe_settle_s
        self.min_probe_fraction = min_probe_fraction
        self.max_command_multiple = max_command_multiple
        self._wrong_sign_count = 0

        self._gyro_buf: deque[float] = deque(maxlen=smoothing_window)
        self._integral = 0.0
        self._running  = False

        self.stats = ControlLoopStats(target_deg_s=target_deg_s)

        # Start the motor at the initial target as a reasonable first guess —
        # the loop will correct from there based on measured feedback.
        self.motor.spin(target_deg_s)
        self.stats.commanded_deg_s = target_deg_s
        log.info(f"Closed-loop controller initialized. Target: {target_deg_s} deg/s")

    # ── core control step ──────────────────────────────────────────────────────
    def _measured_rate_deg_s(self, pkt: TelemetryPacket) -> float:
        """Extract the spin-axis angular velocity from a packet, in deg/s."""
        gyro_rad_s = [pkt.gyro_x, pkt.gyro_y, pkt.gyro_z][self.GYRO_AXIS_INDEX]
        return float(np.degrees(gyro_rad_s)) * (self.rate_sign if self.rate_sign is not None else 1.0)

    def probe_direction(self) -> float:
        """
        Spin open-loop at the target for a few seconds and decide the gyro sign.

        Returns the mean raw gyro rate (deg/s) over the probe window. Raises
        RuntimeError if telemetry stops or the plate is not turning, so a wiring
        or axis fault stops here instead of the loop driving the motor blind.
        """
        log.info(f"Probing rotation direction: spinning at {self.target_deg_s} deg/s "
                 f"for {self.probe_settle_s + self.probe_seconds:.1f}s (open loop)...")
        t0 = time.time()
        t_end = t0 + self.probe_settle_s + self.probe_seconds
        last_rx = t0
        samples = []
        all_axes = []
        while time.time() < t_end:
            pkt = self.bridge.read_one(timeout=1.0)
            now = time.time()
            if pkt is None:
                if now - last_rx > 3.0:
                    raise RuntimeError("No telemetry during direction probe "
                                       "(check HC-05 link / COM port).")
                continue
            last_rx = now
            if now - t0 >= self.probe_settle_s:
                g3 = [pkt.gyro_x, pkt.gyro_y, pkt.gyro_z]
                all_axes.append([float(np.degrees(v)) for v in g3])
                samples.append(float(np.degrees(g3[self.GYRO_AXIS_INDEX])))
        if len(samples) < 3:
            raise RuntimeError("Too little telemetry during direction probe.")
        mean = float(np.mean(samples))
        axes = np.mean(np.array(all_axes), axis=0)
        log.info(f"Probe: {len(samples)} samples, mean gyro x/y/z = "
                 f"{axes[0]:+.1f} {axes[1]:+.1f} {axes[2]:+.1f} deg/s "
                 f"(spin axis = index {self.GYRO_AXIS_INDEX})")
        if abs(mean) < self.min_probe_fraction * abs(self.target_deg_s):
            raise RuntimeError(
                f"Plate is not turning: gyro axis reads {mean:.1f} deg/s while the motor "
                f"is commanded {self.target_deg_s} deg/s (mean x/y/z = {axes[0]:+.1f} "
                f"{axes[1]:+.1f} {axes[2]:+.1f}, {len(samples)} samples). Check the motor "
                f"(run TEST on the Nano), the coupling, and that mount_calibration.json "
                f"matches the bracket.")
        self.rate_sign = 1.0 if mean * self.target_deg_s > 0 else -1.0
        log.info(f"Probe: mean gyro {mean:+.1f} deg/s -> rate_sign = {self.rate_sign:+.0f}")
        return mean

    def _update_control(self):
        """Run one PI control step: compute error, adjust motor command."""
        if len(self._gyro_buf) == 0:
            return  # no data yet

        measured = float(np.mean(self._gyro_buf))
        error    = self.target_deg_s - measured

        # Integral term with windup protection
        self._integral += error * self.update_interval_s
        self._integral = np.clip(
            self._integral, -self.integral_windup_limit, self.integral_windup_limit
        )

        # PI output: this is a CORRECTION to add to the current commanded speed,
        # not a replacement for it — keeps the controller anchored near the
        # target rather than re-deriving an absolute command from scratch
        # each time, which is more stable in practice.
        correction = self.kp * error + self.ki * self._integral

        # Clamp the correction magnitude — safety limit against abrupt jumps
        correction = np.clip(
            correction, -self.max_correction_per_update, self.max_correction_per_update
        )

        new_commanded = self.stats.commanded_deg_s + correction

        # Safety: keep the command in a sane band around the target so a bad
        # measurement can never run the motor away. Direction always follows target.
        tmag = abs(self.target_deg_s)
        lo = 0.25 * tmag
        hi = max(self.max_command_multiple * tmag, tmag + 5.0)
        new_commanded = float(np.sign(self.target_deg_s) *
                              np.clip(abs(new_commanded), lo, hi))

        # Safety: the measurement pointing the wrong way for several updates means
        # the gyro sign convention is wrong (positive feedback). Stop, don't chase it.
        if measured * self.target_deg_s < 0 and abs(measured) > 0.2 * tmag:
            self._wrong_sign_count += 1
            if self._wrong_sign_count >= 3:
                raise RuntimeError(
                    f"Measured rate ({measured:.1f} deg/s) has the opposite sign to the target "
                    f"({self.target_deg_s} deg/s) for {self._wrong_sign_count} updates; "
                    f"the gyro sign is wrong. Re-run with automatic probing, or --rate-sign -1.")
        else:
            self._wrong_sign_count = 0

        # Send the corrected command to the motor
        self.motor.spin(new_commanded)

        # Update stats
        self.stats.measured_deg_s   = measured
        self.stats.commanded_deg_s  = new_commanded
        self.stats.error_deg_s      = error
        self.stats.integral_term    = self._integral
        self.stats.updates         += 1
        self.stats.last_update_time = time.time()

        log.info(
            f"[Update {self.stats.updates}] "
            f"target={self.target_deg_s:.2f}  measured={measured:.2f}  "
            f"error={error:.2f}  commanded={new_commanded:.2f} deg/s"
        )

    # ── main loop ──────────────────────────────────────────────────────────────
    def run(self, max_updates: Optional[int] = None):
        """
        Run the closed-loop control loop. Blocks until Ctrl+C or
        max_updates is reached (useful for bounded testing).
        """
        self._running = True
        last_control_time = time.time()

        log.info("Closed-loop control started. Press Ctrl+C to stop.")

        try:
            if self.rate_sign is None:
                self.probe_direction()
                last_control_time = time.time()
                self._gyro_buf.clear()

            for pkt in self.bridge.stream():
                if not self._running:
                    break

                measured = self._measured_rate_deg_s(pkt)
                self._gyro_buf.append(measured)

                now = time.time()
                if now - last_control_time >= self.update_interval_s:
                    self._update_control()
                    last_control_time = now

                    if max_updates is not None and self.stats.updates >= max_updates:
                        break

        except KeyboardInterrupt:
            log.info("Stopping closed-loop controller...")
        finally:
            self.motor.stop()
            log.info(f"Final stats: {self.stats}")

    def stop(self):
        self._running = False
        self.motor.stop()
