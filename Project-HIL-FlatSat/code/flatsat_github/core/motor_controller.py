"""
motor_controller.py — FlatSat stepper motor controller
========================================================
Sends spin commands to the stationary Arduino Nano driving the
NEMA 17 + A4988. Separate serial connection from the telemetry
bridge (Mega + HC-05) — this one is wired directly via USB since
the Nano doesn't spin.

Usage:
    motor = MotorController("/dev/ttyUSB1")   # Nano's USB port
    motor.spin(30.0)     # start spinning at 30 deg/s (CW)
    motor.spin(-15.0)    # 15 deg/s CCW
    motor.stop()         # decelerate to stop
    status = motor.status()
    motor.close()

    # context manager
    with MotorController("/dev/ttyUSB1") as motor:
        motor.spin(30.0)
        ...
"""

import re
import time
import logging
from dataclasses import dataclass
from typing import Optional

from core.errcodes import MotorTimeout, MotorFault, MOTOR_NO_RESPONSE, MOTOR_FAULT

log = logging.getLogger(__name__)
_STATUS_RE = re.compile(r"^STATUS\s+-?\d+(?:\.\d+)?\s+(?:running|stopped)$")


@dataclass
class MotorStatus:
    deg_per_sec : float
    running     : bool


class MotorController:
    """
    Serial interface to the stepper controller (Arduino Nano).

    Protocol (newline-terminated text commands at 115200 baud):
        SPIN <deg_per_sec>  → OK SPIN <deg_per_sec>
        STOP                → OK STOP
        STATUS              → STATUS <deg_per_sec> <running|stopped>

    Parameters
    ----------
    port : str
        Serial port for the Nano (e.g. "/dev/ttyUSB1" or "COM4").
    baud : int
        Must match stepper_controller.ino (115200).
    timeout : float
        Read timeout in seconds for command responses.
    """

    def __init__(self, port: str, baud: int = 115200, timeout: float = 2.0,
                 open_attempts: int = 3, retry_s: float = 2.0, boot_wait_s: float = 8.0,
                 handshake_attempts: int = 3):
        import serial
        self._port = port
        self._ser = self._open(serial, port, baud, timeout, open_attempts, retry_s)
        # The Nano ESP32 often reboots when a program opens its port, and its USB port can vanish and
        # come back while it does. Wait for its boot banner instead of sleeping a fixed time, then
        # confirm it really answers before anyone trusts it.
        banner = self._await_boot(boot_wait_s)
        self._handshake(handshake_attempts, banner)
        log.info(f"Connected to motor controller on {port}")

    # ── connecting ─────────────────────────────────────────────────────────────
    @staticmethod
    def _open(serial, port, baud, timeout, attempts, retry_s):
        from core.errcodes import is_serial_error, classify_port_error, PORT_BUSY
        for attempt in range(1, max(1, attempts) + 1):
            ser = serial.Serial()
            ser.port, ser.baudrate = port, baud
            ser.timeout = ser.write_timeout = timeout
            # Leave RTS alone and assert DTR (pyserial's defaults). Measured on this Nano ESP32 with
            # probe_motor.py: defaults gave clean replies; RTS off gave a garbled reply; DTR off gave
            # none at all (the firmware's `while (!Serial)` waits for DTR before it can talk).
            ser.dtr = True
            try:
                ser.open()
                return ser
            except Exception as e:
                code = classify_port_error(e) if is_serial_error(e) else None
                if code is None or code is PORT_BUSY or attempt >= attempts:
                    raise
                log.warning(f"Could not open {port} (attempt {attempt}/{attempts}): {e}. "
                            f"Retrying in {retry_s:g} s...")
                time.sleep(retry_s)

    def _await_boot(self, wait_s: float) -> bool:
        """Read until the firmware's 'Ready' line appears (True) or wait_s passes with nothing (False)."""
        old, self._ser.timeout = self._ser.timeout, 0.25
        deadline, seen, heard = time.monotonic() + wait_s, False, 0
        try:
            while time.monotonic() < deadline:
                line = self._ser.readline()
                if not line:
                    if seen or (heard == 0 and time.monotonic() > deadline - wait_s + 2.0):
                        break          # quiet: either finished booting, or it never rebooted
                    continue
                heard += 1
                if b"Ready" in line:
                    seen = True
                    break
        finally:
            self._ser.timeout = old
        self._ser.reset_input_buffer()
        log.debug(f"Nano boot banner {'seen' if seen else 'not seen'} ({heard} lines)")
        return seen

    def _handshake(self, attempts: int, banner: bool) -> None:
        last = ""
        for i in range(1, max(1, attempts) + 1):
            try:
                resp = self._send("STATUS")
                if _STATUS_RE.match(resp):
                    return
                last = f"garbled or unexpected reply {resp!r}"
            except MotorTimeout as e:
                last = e.detail
            log.debug(f"Motor handshake {i}/{attempts} failed: {last}")
            time.sleep(0.5)
        try:
            self._ser.close()
        except Exception:
            pass
        raise MotorTimeout(MOTOR_NO_RESPONSE,
                           f"{self._port} opened but the Nano never answered STATUS ({last}); "
                           f"boot banner {'was' if banner else 'was NOT'} seen. "
                           "If the Arduino IDE serial monitor is open, close it; otherwise unplug and replug the Nano.")

    # ── context manager ────────────────────────────────────────────────────────
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    # ── commands ───────────────────────────────────────────────────────────────
    def spin(self, deg_per_sec: float) -> str:
        """
        Start or update continuous spin rate.

        Parameters
        ----------
        deg_per_sec : float
            Rotation rate in degrees/second.
            Positive = CW, negative = CCW.

        Returns
        -------
        str — raw response from the controller, e.g. "OK SPIN 30.000"
        """
        return self._send(f"SPIN {deg_per_sec}")

    def stop(self) -> str:
        """Decelerate to a stop."""
        return self._send("STOP")

    def status(self) -> MotorStatus:
        """Query current speed and running state."""
        resp = self._send("STATUS")
        # Expected format: "STATUS <deg_per_sec> <running|stopped>"
        parts = resp.split()
        if len(parts) != 3 or parts[0] != "STATUS":
            raise ValueError(f"Unexpected status response: {resp!r}")
        return MotorStatus(
            deg_per_sec = float(parts[1]),
            running     = (parts[2] == "running"),
        )

    # ── internal ───────────────────────────────────────────────────────────────
    def _send(self, command: str) -> str:
        """Send a command and read the response line."""
        self._ser.reset_input_buffer()
        self._ser.write((command + "\n").encode("ascii"))
        self._ser.flush()

        response = self._ser.readline().decode("ascii", errors="replace").strip()
        if not response:
            raise MotorTimeout(MOTOR_NO_RESPONSE, f"no response to {command!r}")
        if response.startswith("ERR"):
            raise MotorFault(MOTOR_FAULT, f"{response} (command {command!r})")

        log.debug(f"SENT: {command!r}  RECV: {response!r}")
        return response

    def close(self):
        """Stop the motor and close the serial connection."""
        try:
            self.stop()
        except Exception as e:
            log.warning(f"Error stopping motor on close: {e}")
        if self._ser.is_open:
            self._ser.close()
            log.info(f"Closed motor controller on {self._port}")

    def __repr__(self) -> str:
        return f"MotorController(port={self._port})"
