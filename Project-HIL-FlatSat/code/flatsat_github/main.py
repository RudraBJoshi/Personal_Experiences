"""
main.py — FlatSat HIL Digital Twin entry point
===============================================
Wires the full pipeline together:

  SerialBridge → AttackInjector → EKF → PhysicsEngine → AnomalyDetector → Flask

Usage:
    # Run with simulator (no hardware):
    python main.py

    # Run with real hardware (confirmed: HC-05 @ 9600 baud, ~15Hz):
    python main.py --port COM4 --baud 9600 --rate 15

    # Run with a specific attack mode pre-loaded:
    python main.py --port COM4 --attack drift

    # Headless (no server, just print to console):
    python main.py --headless
"""

import argparse
import threading
import logging
import time

from core.serial_bridge import SerialBridge
from core.attack_injector import AttackInjector
from core.physics import PhysicsEngine
from core.ekf import EKF
from core.detector import AnomalyDetector
from testing_protocols.simulator import Simulator

log = logging.getLogger(__name__)
from core.colorlog import setup_logging
from core.errcodes import (TerminusError, ArgumentError, TrainingFailed, classify_exception, report, warn,
                           BAD_ARGUMENTS, TRAINING_FAILED, MOTOR_NOT_SPINNING, HIGH_CORRUPTION, GYRO_OFFSET,
                           BASELINE_MISSING, BASELINE_INVALID, INTERNAL_ERROR)
from core.spinwatch import SpinWatch
from core.rawlog import RawPacketLog
from core import gyrorest
from core.winresid import WindowedResidual, DEFAULT_WINDOW
setup_logging()      # coloured on a terminal; plain when piped or NO_COLOR is set


# ── pipeline class ─────────────────────────────────────────────────────────────
class FlatSatPipeline:
    """
    Full telemetry processing pipeline.

    Attributes
    ----------
    bridge   : SerialBridge
    injector : AttackInjector
    ekf      : EKF
    physics  : PhysicsEngine
    detector : AnomalyDetector
    """

    CLEAN_TRAIN_PACKETS = 300   # packets used to train the detector
    REST_SAMPLES        = 40    # packets measured on the stopped plate (about 2.7 s)
    REST_DISCARD_S      = 2.5   # let the motor stop and the packets queued before that drain first
    CUSUM_K_SIGMAS      = 6.0   # windowed residual: CUSUM slack k = mean + 6 sd of the training window (was 4: a clean 0.8 s excursion reached 8 sd and alarmed)
    CUSUM_T_SIGMAS      = 8.0   #                    CUSUM threshold T = 8 sd
    IFOREST_GATE_SIGMAS = 10.0  # a forest hit only counts when the residual is also > mean + 10 sd (clean runs reach 6.4)

    def __init__(
        self,
        port    : str | None = None,
        baud    : int        = 9600,
        motion  : str        = "spin_z",
        rate_hz : int        = 15,
        attack  : str        = "none",
        mount_path : str | None = None,
        mag_check_path : str | None = None,
        spin_dps   : float | None = None,
        motor_port : str | None = None,
        mag_settle_s : float = 8.0,
        mag_log_path : str | None = None,
        mag_autocal_s : float = 15.0,
        stall_timeout_s : float | None = None,
        raw_log_path : str | None = None,
        residual_window : int = DEFAULT_WINDOW,
        attack_delay_s : float = 0.0,
        run_seconds : float | None = None,
        drift_rate_deg_s : float | None = None,
        replay_window : int | None = None,
        trial_meta_path : str | None = None,
    ):
        # Bridge — real port or simulator
        self._port = port
        self._baud = baud

        if port:
            # IMU mounting correction (calibrate_mount.py). Explicit path must
            # exist; with None, ./mount_calibration.json is used if present.
            from core.mount import load_mount
            mount = load_mount(mount_path)
            if mount is None:
                log.warning("No mount calibration found: IMU axes are assumed to "
                            "match the plate. Run calibrate_mount.py first.")
            self.bridge = SerialBridge.from_port(port, baud=baud, rate_hz=rate_hz,
                                                 mount=mount)
            log.info(f"Using real hardware: {port} @ {baud} baud")
        else:
            self.bridge = SerialBridge.from_simulator(motion=motion, rate_hz=rate_hz, seed=42)
            log.info(f"Using simulator (motion={motion})")

        inj_kw = {}
        if drift_rate_deg_s is not None:
            inj_kw["drift_rate_deg_s"] = float(drift_rate_deg_s)
        if replay_window is not None:
            inj_kw["replay_window"] = int(replay_window)
        self.injector = AttackInjector(**inj_kw)
        # Trial controls (run_trials.py): start the attack `attack_delay_s` seconds (packet clock) after the
        # main loop starts, stop after `run_seconds`, and write what happened to `trial_meta_path`.
        self._attack_delay_s = float(attack_delay_s or 0.0)
        self._run_seconds = float(run_seconds) if run_seconds else None
        self._trial_meta_path = trial_meta_path
        self._attack_params = {"drift_rate_deg_s": drift_rate_deg_s, "replay_window": replay_window}
        self._attack_pending = False       # attack requested but not started yet
        self._t0_ms = None                 # packet clock of the first packet in the main loop
        self._onset_ms = None              # packet clock when the attack was switched on
        self._last_ms = None
        self._n_loop_packets = 0
        self.train_info = None
        self.ekf      = EKF()
        self.physics  = PhysicsEngine(dt=1.0/rate_hz)
        # residual_window > 0: the detector sees how far the two attitudes turned over the last N packets
        # (stationary on a clean run). 0 = the original residual, which drifts away on long runs.
        self._res_window = int(residual_window)
        self.winres   = WindowedResidual(self._res_window)
        self.detector = AnomalyDetector(iforest_gate_sigmas=self.IFOREST_GATE_SIGMAS if self._res_window else None)

        # Opt-in mag-vs-gyro check (dead sensor-Z workaround). OFF unless --mag-check is given.
        # `armed` follows what the HOST commanded (spin_dps / motor), never the reported gyro.
        self.magstage = None
        self._maglog_path = mag_log_path
        self._maglog = None
        self.motor    = None
        self._spin_dps = spin_dps
        if mag_check_path:
            from core.magstage import MagCheckStage
            try:
                self.magstage = MagCheckStage.from_json(mag_check_path, settle_s=mag_settle_s,
                                                       autocal_s=mag_autocal_s)
            except FileNotFoundError as e:
                raise TerminusError(BASELINE_MISSING, f"{mag_check_path}: {e}") from e
            except (ValueError, KeyError, TypeError, OSError) as e:
                raise TerminusError(BASELINE_INVALID, f"{mag_check_path}: {type(e).__name__}: {e}") from e
            log.info(f"Mag-vs-gyro check enabled ({mag_check_path}), settle {mag_settle_s}s")
            if spin_dps is None:
                log.warning("--mag-check without --spin: the check stays unarmed "
                            "(it needs a commanded steady spin).")
        if motor_port:
            if spin_dps is None:
                raise ArgumentError(BAD_ARGUMENTS, "--motor-port needs --spin DPS")
            from core.motor_controller import MotorController
            self.motor = MotorController(motor_port)
        # Only when the host really drives the motor: then "commanded spin but no rotation" is a fault.
        self.spinwatch = SpinWatch(settle_s=mag_settle_s) if self.motor is not None else None
        self._settle_s = mag_settle_s
        self.rawlog = RawPacketLog(raw_log_path) if raw_log_path else None   # per-packet diagnostic CSV
        self._stall_s = stall_timeout_s if port else None      # the simulator cannot stall
        self._corruption_warned = False

        self._motion         = motion
        self._rate_hz        = rate_hz
        self._initial_attack = attack
        self._trained        = False
        self._running        = False
        self.last_mag_result = None

        # broadcast callback — set by server
        self._broadcast_fn = None

    def set_broadcast(self, fn):
        self._broadcast_fn = fn

    def reset(self):
        self.physics.reset()
        self.winres.reset()
        self.ekf.reset()
        self.detector.reset()
        self.injector.set_mode("none")

    # ── training phase ─────────────────────────────────────────────────────────
    def _train(self):
        """
        Collect clean packets and train the anomaly detector.

        IMPORTANT: when running against real hardware, training MUST also
        use real hardware — not the simulator. Real sensor noise has
        different statistical characteristics (magnetometer jitter, gyro
        bias, DMP quantization) than synthetic simulator noise. Training
        against simulated noise and then detecting against real noise
        would miscalibrate the CUSUM threshold and Isolation Forest
        entirely — the detector needs to learn what THIS board's clean
        residual distribution actually looks like.

        For real hardware: reads live packets from self.bridge itself
        during a training window (board should be spinning normally,
        no attack active) BEFORE the main detection loop begins.

        For simulator: uses a separate simulator instance, as before.
        """
        log.info(f"Training detector on {self.CLEAN_TRAIN_PACKETS} clean packets...")
        clean_residuals = []

        if self._port:
            # Real hardware — train on live packets from the actual bridge.
            # Board must be spinning normally with no attack active during
            # this window (injector defaults to "none" until set otherwise).
            log.info(
                f"Training against REAL hardware ({self._port}). "
                f"Ensure the FlatSat is spinning normally with no attack active."
            )
            train_phys = PhysicsEngine(dt=1.0/self._rate_hz)
            train_ekf  = EKF()
            train_win  = WindowedResidual(self._res_window)

            for pkt in self.bridge.stream(max_packets=self.CLEAN_TRAIN_PACKETS,
                                          stall_timeout_s=self._stall_s):
                train_ekf.update(pkt)
                result = train_phys.update(pkt)
                if result.initialized:
                    clean_residuals.append(train_win.update(result))
            # NOTE: do NOT close self.bridge here — it's the live bridge
            # used for the rest of the pipeline's run() loop afterward.

        else:
            # Simulator — use a separate simulator instance matching the
            # live pipeline's motion profile and rate.
            train_bridge = SerialBridge.from_simulator(
                motion=self._motion, rate_hz=self._rate_hz, seed=0
            )
            train_phys = PhysicsEngine(dt=1.0/self._rate_hz)
            train_ekf  = EKF()
            train_win  = WindowedResidual(self._res_window)

            for pkt in train_bridge.stream(max_packets=self.CLEAN_TRAIN_PACKETS):
                train_ekf.update(pkt)
                result = train_phys.update(pkt)
                if result.initialized:
                    clean_residuals.append(train_win.update(result))
            train_bridge.close()

        if not clean_residuals:
            raise TrainingFailed(
                TRAINING_FAILED,
                "no residuals: bridge or physics engine failed; cannot train the detector")

        if self._res_window:
            # The first `window` residuals are a growing window, not yet the steady-state one: leave them out.
            steady = clean_residuals[self._res_window:]
            if len(steady) >= 50:
                clean_residuals = steady
            tuning = self.detector.train(clean_residuals, k_sigmas=self.CUSUM_K_SIGMAS,
                                         t_sigmas=self.CUSUM_T_SIGMAS)
        else:
            tuning = self.detector.train(clean_residuals)
        log.info(
            f"Detector trained: k={tuning['k']:.3f}  "
            f"threshold={tuning['threshold']:.3f}°  "
            f"mu={tuning['mu']:.3f}  std={tuning['std']:.3f}  "
            f"(n={len(clean_residuals)} residuals, "
            f"source={'hardware' if self._port else 'simulator'})"
        )
        self.train_info = {k: float(tuning[k]) for k in ('k', 'threshold', 'mu', 'std') if k in tuning}
        self.train_info['n_residuals'] = len(clean_residuals)
        self._trained = True

    # ── mag-vs-gyro check ──────────────────────────────────────────────────────
    def _mag_check(self, raw_pkt, pkt):
        """Run the opt-in mag-vs-gyro stage. raw_pkt = bridge packet (mount applied, pre-injection);
        pkt = after attack injection. Mag Y comes from the RAW sensor-frame packet, gyro from pkt."""
        if self.magstage is None:
            return None
        raw = getattr(self.bridge, "last_raw", None) or raw_pkt
        import math
        res = self.magstage.update(float(raw.mag_y), math.degrees(pkt.gyro_z),
                                   pkt.timestamp_ms / 1000.0)
        if self._maglog_path:
            if self._maglog is None:
                self._maglog = open(self._maglog_path, "w", buffering=1)
                self._maglog.write("t_ms,raw_mag_x,raw_mag_y,raw_mag_z,gyro_z_dps,gyro_angle_deg,"
                                   "armed,residual_deg,cusum,alarm\n")
            r = "" if res.residual_deg is None else f"{res.residual_deg:.3f}"
            self._maglog.write(f"{pkt.timestamp_ms},{raw.mag_x},{raw.mag_y},{raw.mag_z},"
                               f"{math.degrees(pkt.gyro_z):.4f},{self.magstage._angle:.3f},"
                               f"{int(res.armed)},{r},{res.cusum:.3f},{int(res.alarm)}\n")
        if res.alarm:
            log.warning(f"MAG/GYRO MISMATCH t={pkt.timestamp_ms}ms residual={res.residual_deg:.1f} deg "
                        f"CUSUM={res.cusum:.1f}")
        return res

    def _check_gyro_rest(self):
        """HW-301. Hardware with a host-driven motor: stop the motor, and before spinning, confirm the gyro
        reads ~0 on the stopped plate. A bad zero point (see core/gyrorest.py) otherwise passes every other
        check and quietly corrupts the whole run."""
        if self.motor is None or not self._port or self._spin_dps is None:
            return
        self.motor.stop()
        log.info("Checking the gyro zero point on the stopped plate (keep the plate still)...")
        t_end = time.monotonic() + self.REST_DISCARD_S
        samples = []
        for pkt in self.bridge.stream(stall_timeout_s=self._stall_s):
            if not self._running:
                return
            if time.monotonic() < t_end:
                continue
            samples.append(pkt.gyro)
            if len(samples) >= self.REST_SAMPLES:
                break
        r = gyrorest.judge(samples)
        if r.verdict == gyrorest.OFFSET:
            raise TerminusError(
                GYRO_OFFSET,
                f"the stopped plate reads {r.bias_dps:.1f} dps (mostly on the {r.dominant_axis} axis; scatter only "
                f"{r.noise_dps:.2f} dps over {r.n} samples). A {self._spin_dps:g} dps spin would show up as "
                f"about {self._spin_dps - r.bias_dps:.1f} dps. The limit is {gyrorest.DEFAULT_LIMIT_DPS:g} dps")
        if r.verdict == gyrorest.MOVING:
            log.warning(f"Gyro rest check skipped: the plate was not still ({r.bias_dps:.1f} dps mean, "
                        f"{r.noise_dps:.1f} dps scatter). Leave it alone while TERMINUS starts.")
        elif r.verdict == gyrorest.TOO_FEW:
            log.warning("Gyro rest check skipped: too few packets arrived.")
        else:
            log.info(f"Gyro zero point OK: {r.bias_dps:.2f} dps on the stopped plate (limit {gyrorest.DEFAULT_LIMIT_DPS:g}).")

    def _start_spin(self):
        if self._spin_dps is None:
            return
        if self.motor is not None:
            self.motor.spin(self._spin_dps)
        if self.magstage is not None:
            self.magstage.command(self._spin_dps)
        if self.spinwatch is not None:
            self.spinwatch.command(self._spin_dps)

    def _settle_spin(self):
        """Hardware with a host-driven motor: let the plate reach steady spin before the detector trains.
        Live 2026-11-20 the training window included the spin-up (training mean residual 1.24 deg against
        ~0.2 deg once settled), so the first seconds after training raised INTRUSION ALERTs on a clean run."""
        if self.motor is None or not self._port or self._settle_s <= 0:
            return
        log.info(f"Waiting {self._settle_s:g} s for the plate to reach steady spin before training...")
        t_end = time.monotonic() + self._settle_s
        for _pkt in self.bridge.stream(stall_timeout_s=self._stall_s):
            if time.monotonic() >= t_end or not self._running:
                break

    def _check_spin(self, raw_pkt):
        """HW-101: motor commanded but the (raw, pre-attack) gyro shows no rotation."""
        if self.spinwatch is None:
            return
        import math
        if self.spinwatch.update(math.degrees(raw_pkt.gyro_z)):
            raise TerminusError(
                MOTOR_NOT_SPINNING,
                f"commanded {self._spin_dps:g} dps but the median gyro rate over the last "
                f"{self.spinwatch.window_s:g} s is {self.spinwatch.last_median:.1f} dps")

    def _check_link_quality(self):
        """HW-201 warning (once): >5% of packets failing CRC."""
        st = self.bridge.stats
        if (not self._corruption_warned and st.packets_received + st.packets_corrupt >= 200
                and st.corruption_rate_pct > 5.0):
            self._corruption_warned = True
            warn(HIGH_CORRUPTION, f"{st.corruption_rate_pct:.1f}% of {st.packets_received + st.packets_corrupt} "
                                  f"packets corrupt", log)

    def _shutdown(self, close_bridge: bool = True):
        """Stop and close the motor (always attempted), close the mag log, optionally the bridge."""
        if self._maglog is not None:
            self._maglog.close()
            self._maglog = None
        if self.rawlog is not None:
            self.rawlog.close()
        if self.motor is not None:
            try:
                self.motor.stop()
            except Exception as e:          # never mask the real shutdown
                log.error(f"motor stop failed: {e}")
            try:
                self.motor.close()
            except Exception as e:
                log.error(f"motor close failed: {e}")
            self.motor = None
        if close_bridge:
            self.bridge.close()

    # ── main loop ──────────────────────────────────────────────────────────────
    def run(self):
        """Start the pipeline loop (blocking)."""
        self._running = True

        # Start the spin BEFORE training: on hardware the detector must be trained on a spinning plate,
        # and the mag check's settle timer runs during the ~20 s training window.
        # Ctrl+C (or any error) during this phase must still stop the motor.
        try:
            self._check_gyro_rest()
            self._start_spin()
            self._settle_spin()

            # Train first
            self._train()

            # Set initial attack mode. With --attack-delay the attack starts later, inside the loop.
            if self._initial_attack != "none":
                if self._attack_delay_s > 0:
                    self._attack_pending = True
                    log.info(f"Attack {self._initial_attack} will start {self._attack_delay_s:g} s into the run")
                else:
                    self.injector.set_mode(self._initial_attack)
                    self._attack_pending = True      # onset time is noted on the first packet
                    self._attack_delay_s = 0.0
                    log.info(f"Attack mode pre-loaded: {self._initial_attack}")
        except KeyboardInterrupt:
            log.info("Interrupted before the main loop; stopping motor...")
            self._shutdown()
            return
        except BaseException:
            self._shutdown()
            raise

        log.info("Pipeline running. Press Ctrl+C to stop.")

        try:
            for raw_pkt in self.bridge.stream(stall_timeout_s=self._stall_s):
                if not self._running:
                    break

                self._check_spin(raw_pkt)

                # Trial timing (packet clock): attack onset and the end of the run
                if self._t0_ms is None:
                    self._t0_ms = raw_pkt.timestamp_ms
                self._last_ms = raw_pkt.timestamp_ms
                self._n_loop_packets += 1
                t_run_s = (raw_pkt.timestamp_ms - self._t0_ms) / 1000.0
                if self._run_seconds is not None and t_run_s >= self._run_seconds:
                    log.info(f"Run length reached ({self._run_seconds:g} s); stopping.")
                    break
                if self._attack_pending and t_run_s >= self._attack_delay_s:
                    if self.injector.mode == "none":
                        self.injector.set_mode(self._initial_attack)
                    self._attack_pending = False
                    self._onset_ms = raw_pkt.timestamp_ms
                    log.info(f"ATTACK START mode={self._initial_attack} t={self._onset_ms}ms ({t_run_s:.1f} s into the run)")

                # Attack injection
                pkt = self.injector.process(raw_pkt)

                # EKF fusion
                self.ekf.update(pkt)

                # Physics prediction + residual
                result = self.physics.update(pkt)
                win_res = self.winres.update(result)      # what the detector sees (window 0 = original)

                # Anomaly detection
                alert = None
                if result.initialized and self._trained:
                    alert = self.detector.update(win_res, pkt.timestamp_ms)
                    if alert.triggered:
                        log.warning(
                            f"INTRUSION ALERT t={pkt.timestamp_ms}ms  "
                            f"residual={win_res:.2f}°  "
                            f"CUSUM={alert.cusum_stat:.2f}  "
                            f"latency={alert.latency_ms}ms"
                        )

                # Opt-in mag-vs-gyro check (None when disabled)
                self.last_mag_result = self._mag_check(raw_pkt, pkt)

                # Opt-in per-packet diagnostic log (--raw-log)
                if self.rawlog is not None:
                    self.rawlog.record(raw_pkt, pkt, result, alert, getattr(self.bridge, "last_raw", None),
                                       win_residual=win_res)

                # Broadcast to frontend
                if self._broadcast_fn:
                    self._broadcast_fn(pkt, result, alert)

                # Periodic stats log
                if self.bridge.stats.packets_received % 100 == 0:
                    self._check_link_quality()
                if self.bridge.stats.packets_received % 500 == 0:
                    log.info(self.bridge.stats)

        except KeyboardInterrupt:
            log.info("Stopping pipeline...")
        finally:
            self._shutdown(close_bridge=False)
            self.bridge.close()
            self._write_trial_meta()
            log.info(f"Final stats: {self.bridge.stats}")

    def _write_trial_meta(self):
        """--trial-meta: what run_trials.py/analyze_trials.py need to score this run."""
        if not self._trial_meta_path:
            return
        import json
        meta = {
            "attack_mode": self._initial_attack,
            "attack_params": self._attack_params,
            "attack_delay_s": self._attack_delay_s,
            "run_seconds": self._run_seconds,
            "onset_ms": self._onset_ms,
            "first_ms": self._t0_ms,
            "last_ms": self._last_ms,
            "loop_packets": self._n_loop_packets,
            "residual_window": self._res_window,
            "cusum_k_sigmas": self.CUSUM_K_SIGMAS, "cusum_t_sigmas": self.CUSUM_T_SIGMAS,
            "iforest_gate_sigmas": self.IFOREST_GATE_SIGMAS,
            "train": self.train_info,
            "hardware": bool(self._port),
        }
        try:
            with open(self._trial_meta_path, "w") as f:
                json.dump(meta, f, indent=2)
        except OSError as e:
            log.error(f"could not write {self._trial_meta_path}: {e}")

    def stop(self):
        self._running = False
        self.bridge.stop()


# ── CLI ────────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="FlatSat HIL Digital Twin")
    parser.add_argument("--port",     default=None,     help="Serial port (e.g. COM4, /dev/ttyUSB0)")
    parser.add_argument("--baud",     default=9600, type=int, help="Baud rate (confirmed working: 9600 for HC-05)")
    parser.add_argument("--rate",     default=15, type=int, help="Packet rate Hz (bandwidth-limited to ~20Hz at 9600 baud)")
    parser.add_argument("--motion",   default="spin_z", help="Simulator motion profile (ignored with --port)")
    parser.add_argument("--attack",   default="none",   choices=["none","freeze","drift","drift_consistent","replay"])
    parser.add_argument("--mount",    default=None,
                        help="IMU mount calibration JSON (default: ./mount_calibration.json if present)")
    parser.add_argument("--mag-check", default=None, metavar="BASELINE.json",
                        help="enable the mag-vs-gyro check using a tune_baseline.py JSON (off by default)")
    parser.add_argument("--spin", default=None, type=float, metavar="DPS",
                        help="commanded spin rate (deg/s); arms --mag-check after --mag-settle seconds")
    parser.add_argument("--motor-port", default=None, help="Nano port; with --spin the host starts the motor")
    parser.add_argument("--mag-autocal", default=15.0, type=float, metavar="S",
                        help="refit the mag Y offset/amplitude on the first S seconds of steady spin "
                             "(default 15; 0 = use the baseline file as is)")
    parser.add_argument("--mag-log", default=None, metavar="FILE.csv",
                        help="write one CSV row per packet from the mag-vs-gyro check (for diagnosis)")
    parser.add_argument("--raw-log", default=None, metavar="FILE.csv",
                        help="write one CSV row per packet (gyro, reported vs predicted attitude, residual) "
                             "and warn when the residual jumps; for diagnosis")
    parser.add_argument("--residual-window", default=DEFAULT_WINDOW, type=int, metavar="N",
                        help=f"detector residual = how far predicted and reported attitude turned over the last "
                             f"N packets (default {DEFAULT_WINDOW}); 0 = the original residual, which drifts "
                             f"on long runs")
    parser.add_argument("--attack-delay", default=0.0, type=float, metavar="S",
                        help="start the attack S seconds (packet clock) after the main loop starts "
                             "(default 0 = right after training); the clean seconds before it measure false alarms")
    parser.add_argument("--duration", default=None, type=float, metavar="S",
                        help="stop after S seconds of the main loop (default: run until Ctrl+C)")
    parser.add_argument("--drift-rate", default=None, type=float, metavar="DEG_S",
                        help="drift / drift_consistent attack rate in deg/s (default 2)")
    parser.add_argument("--replay-window", default=None, type=int, metavar="N",
                        help="replay attack: packets recorded before the loop starts (default 200)")
    parser.add_argument("--trial-meta", default=None, metavar="FILE.json",
                        help="write attack onset, run length and detector training stats here (run_trials.py)")
    parser.add_argument("--mag-settle", default=8.0, type=float, help="seconds after SPIN before the check arms")
    parser.add_argument("--stall-timeout", default=5.0, type=float, metavar="S",
                        help="hardware only: stop with DC-201 if no valid packet arrives for S seconds (0 = never)")
    parser.add_argument("--no-color", action="store_true", help="plain log output (no ANSI colours)")
    parser.add_argument("--headless", action="store_true", help="No web server")
    parser.add_argument("--host",     default="0.0.0.0")
    parser.add_argument("--port-web", default=5000, type=int)
    args = parser.parse_args()
    if args.no_color:
        setup_logging(use_color=False)

    try:
        pipeline = FlatSatPipeline(
            port    = args.port,
            baud    = args.baud,
            motion  = args.motion,
            rate_hz = args.rate,
            attack  = args.attack,
            mount_path = args.mount,
            mag_check_path = args.mag_check,
            spin_dps   = args.spin,
            motor_port = args.motor_port,
            mag_settle_s = args.mag_settle,
            mag_log_path = args.mag_log,
            mag_autocal_s = args.mag_autocal,
            stall_timeout_s = args.stall_timeout or None,
            raw_log_path = args.raw_log,
            residual_window = args.residual_window,
            attack_delay_s = args.attack_delay,
            run_seconds = args.duration,
            drift_rate_deg_s = args.drift_rate,
            replay_window = args.replay_window,
            trial_meta_path = args.trial_meta,
        )

        if not args.headless:
            from server.app import run_server, set_pipeline, broadcast_telemetry
            set_pipeline(pipeline)
            pipeline.set_broadcast(broadcast_telemetry)

            # Run server in background thread
            server_thread = threading.Thread(
                target=run_server,
                kwargs={"host": args.host, "port": args.port_web},
                daemon=True,
            )
            server_thread.start()
            log.info(f"Ground station UI: http://localhost:{args.port_web}")

        pipeline.run()
    except SystemExit:
        raise
    except Exception as e:
        # Every failure ends as one coded line plus the category's exit code:
        # 30 = DC (disconnected), 10 = HW (hardware), 20 = SW (software). See core/errcodes.py.
        code, detail = classify_exception(e)
        if code is INTERNAL_ERROR:
            log.error("Unexpected error (traceback follows)", exc_info=e)
        raise SystemExit(report(code, detail, log))


if __name__ == "__main__":
    main()
