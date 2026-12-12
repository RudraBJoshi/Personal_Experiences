"""
TERMINUS error codes: three sets, one per kind of failure.

    DC-xxx  DISCONNECTED  a link or device is not reachable          (exit code 30)
    HW-xxx  HARDWARE      the rig is reachable but not behaving       (exit code 10)
    SW-xxx  SOFTWARE      our code, files or arguments are wrong      (exit code 20)

Each code has a short title and a plain-English fix. Code that detects a problem raises
`TerminusError(CODE, detail)`; `main.py` turns any exception into one coded log line plus the
category's process exit code, and TERMINUS (index.py) shows the category when a run ends.
Run `python -m core.errcodes` for the full table.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

DC, HW, SW = "DC", "HW", "SW"
CATEGORY_NAME: Dict[str, str] = {DC: "DISCONNECTED", HW: "HARDWARE", SW: "SOFTWARE"}
EXIT_CODE: Dict[str, int] = {HW: 10, SW: 20, DC: 30}


@dataclass(frozen=True)
class ErrorCode:
    code: str      # "DC-102"
    title: str     # short, shown in the log line
    hint: str      # what to do about it

    @property
    def category(self) -> str:
        return self.code.split("-")[0]

    @property
    def exit_code(self) -> int:
        return EXIT_CODE[self.category]


REGISTRY: Dict[str, ErrorCode] = {}


def _reg(code: str, title: str, hint: str) -> ErrorCode:
    assert code not in REGISTRY, f"duplicate error code {code}"
    assert code.split("-")[0] in EXIT_CODE, f"unknown category in {code}"
    REGISTRY[code] = ErrorCode(code, title, hint)
    return REGISTRY[code]


# ── DC: disconnected ───────────────────────────────────────────────────────────
PORT_NOT_FOUND = _reg(
    "DC-101", "Serial port not found",
    "Windows has no such COM port. Check the USB cable / pairing, then compare the COM numbers in "
    "TERMINUS Settings (s) with Device Manager > Ports (option p lists what Python sees).")
LINK_DOWN = _reg(
    "DC-102", "Bluetooth link is down",
    "The COM port exists but the HC-05 is not answering. Check the plate has power (9 V battery) and the "
    "HC-05 LED is blinking, power-cycle the plate, wait ~10 s, and try again (the first open after the plate "
    "was off often fails). If it keeps failing, re-pair the HC-05.")
PORT_BUSY = _reg(
    "DC-103", "Serial port is busy or access was denied",
    "Another program holds the port: Arduino IDE / serial monitor, another Python window, or an old run. "
    "Close it (Task Manager > python.exe) and try again.")
PORT_OPEN_FAILED = _reg(
    "DC-104", "Serial port could not be opened",
    "Unrecognised open error. Unplug and replug the device, check the COM number, and read the detail text.")
TELEMETRY_STALLED = _reg(
    "DC-201", "Telemetry stopped arriving",
    "No valid packet for several seconds mid-run. The plate probably lost power or the Bluetooth link "
    "dropped. If bytes are arriving but none are valid, check the baud rate (9600).")
PORT_LOST = _reg(
    "DC-202", "Serial port lost mid-run",
    "The port disappeared while reading (cable pulled, Bluetooth dropped, device reset). "
    "Reconnect it and start the run again.")
MOTOR_NO_RESPONSE = _reg(
    "DC-301", "Motor controller is not answering",
    "The Nano opened but did not reply. Check its USB cable and 12 V supply, and that the motor port in "
    "Settings is the Nano's (not the HC-05's).")

# ── HW: hardware ───────────────────────────────────────────────────────────────
MOTOR_NOT_SPINNING = _reg(
    "HW-101", "Motor commanded but the plate is not turning",
    "The gyro shows (almost) no rotation although a spin was commanded. Check the 12 V motor supply, the "
    "A4988 and motor wires (a loose wire does this), and that the coupling is not slipping. The motor was stopped.")
MOTOR_FAULT = _reg(
    "HW-102", "Motor controller reported an error",
    "The Nano answered with ERR. Read the detail text; usually a bad command value or a driver fault. "
    "Power-cycle the Nano.")
HIGH_CORRUPTION = _reg(
    "HW-201", "High packet corruption",
    "More than 5% of telemetry packets fail their CRC. Usual causes: a loose connector or wire on the "
    "plate, a weak battery, or the plate too far from the PC.")

GYRO_OFFSET = _reg(
    "HW-301", "Gyro zero point is wrong (it reads rotation on a stopped plate)",
    "The Mega zeroes its gyro when it powers up and assumes the plate is perfectly still; if the plate was "
    "moving then (or the power was bouncing), every reading is off by a constant. Stop the motor, leave the "
    "plate untouched, power-cycle the plate (unplug and reconnect the 9 V), wait ~10 s, and run again. "
    "TERMINUS option a (gyro bias check) shows the offset directly.")

# ── SW: software ───────────────────────────────────────────────────────────────
BASELINE_MISSING = _reg(
    "SW-101", "Baseline file not found",
    "Record clean runs (TERMINUS option 7) and tune them (option 8) to create baseline.json, or fix the path.")
BASELINE_INVALID = _reg(
    "SW-102", "Baseline file is unreadable or invalid",
    "The file is not a baseline made by tune_baseline.py. Re-run TERMINUS option 8 to regenerate it.")
FILE_MISSING = _reg(
    "SW-103", "A required file is missing",
    "A file named in the detail text does not exist (for example --mount JSON). Check the path, or run the "
    "step that creates it (calibrate_mount.py for mount_calibration.json).")
BAD_ARGUMENTS = _reg(
    "SW-201", "Invalid arguments",
    "A flag combination is not allowed (for example --motor-port needs --spin). Use TERMINUS, or run "
    "main.py --help.")
TRAINING_FAILED = _reg(
    "SW-301", "Detector training failed",
    "Training produced no usable residuals. On hardware, make sure the plate is spinning and packets are flowing.")
INTERNAL_ERROR = _reg(
    "SW-401", "Unexpected internal error",
    "This is a bug. Copy the traceback above (it is printed just before this line) and send it over.")


# ── exceptions ─────────────────────────────────────────────────────────────────
class TerminusError(Exception):
    """An error that already knows its code."""
    def __init__(self, code: ErrorCode, detail: str = ""):
        super().__init__(f"[{code.code}] {code.title}" + (f": {detail}" if detail else ""))
        self.code = code
        self.detail = detail


# Compatible subclasses: existing `except ValueError / TimeoutError / RuntimeError` keeps working.
class ArgumentError(TerminusError, ValueError):
    pass


class MotorTimeout(TerminusError, TimeoutError):
    pass


class MotorFault(TerminusError, RuntimeError):
    pass


class TrainingFailed(TerminusError, RuntimeError):
    pass


# ── classification ─────────────────────────────────────────────────────────────
def is_serial_error(exc: BaseException) -> bool:
    return type(exc).__module__.startswith("serial")


def classify_port_error(exc: BaseException) -> ErrorCode:
    """pyserial wraps the OS error in a SerialException whose text is all we get, e.g.
    "could not open port 'COM4': PermissionError(13, 'A device attached to the system is not functioning.', None, 31)"."""
    msg = str(exc)
    low = msg.lower()
    # 31 = "device attached is not functioning"; 1168 = "Element not found". On the HC-05's outgoing
    # Bluetooth COM port both mean Windows has the port but cannot reach the paired radio right now.
    if "not functioning" in low or re.search(r"None,\s*(?:31|1168)\)", msg) \
            or "winerror 31" in low or "winerror 1168" in low or "element not found" in low:
        return LINK_DOWN
    if "filenotfounderror" in low or "cannot find the" in low or re.search(r"\((?:2|3),", msg) \
            or "no such file" in low:
        return PORT_NOT_FOUND
    if "permissionerror" in low or "access is denied" in low or "resource busy" in low or "busy" in low:
        return PORT_BUSY
    return PORT_OPEN_FAILED


def classify_exception(exc: BaseException) -> Tuple[ErrorCode, str]:
    """Any exception -> (code, detail). Unknown exceptions become SW-401."""
    if isinstance(exc, TerminusError):
        return exc.code, exc.detail
    if is_serial_error(exc):
        return classify_port_error(exc), str(exc)
    if isinstance(exc, FileNotFoundError):
        return FILE_MISSING, str(exc)
    return INTERNAL_ERROR, f"{type(exc).__name__}: {exc}"


def report(code: ErrorCode, detail: str = "", logger=None) -> int:
    """Log one coded error (and its fix) and return the process exit code for its category."""
    if logger is None:
        import logging
        logger = logging.getLogger(__name__)
    logger.error(f"[{code.code}] {code.title}" + (f": {detail}" if detail else ""))
    logger.error(f"[{code.code}] Fix: {code.hint}")
    return code.exit_code


def warn(code: ErrorCode, detail: str = "", logger=None) -> None:
    """Same line format, for conditions that do not stop the run."""
    if logger is None:
        import logging
        logger = logging.getLogger(__name__)
    logger.warning(f"[{code.code}] {code.title}" + (f": {detail}" if detail else "") + f"  Fix: {code.hint}")


def describe_exit(code: int) -> str:
    """Process exit code -> words ('' when it is not one of ours)."""
    for cat, n in EXIT_CODE.items():
        if code == n:
            return f"{CATEGORY_NAME[cat]} error ({cat}-xxx, see the line above)"
    return ""


# ── tables ─────────────────────────────────────────────────────────────────────
def rows() -> List[ErrorCode]:
    return sorted(REGISTRY.values(), key=lambda c: (("DC", "HW", "SW").index(c.category), c.code))


def table_lines(color: bool = False) -> List[str]:
    from core import colorlog as K
    paint = {DC: K.YELLOW, HW: K.MAGENTA, SW: K.CYAN}
    bold, dim, reset = (K.BOLD, K.DIM, K.RESET) if color else ("", "", "")
    out: List[str] = []
    for cat in ("DC", "HW", "SW"):
        col = paint[cat] if color else ""
        out.append(f"\n  {bold}{col}{CATEGORY_NAME[cat]}  (exit code {EXIT_CODE[cat]}){reset}")
        for c in rows():
            if c.category == cat:
                out.append(f"   {col}{c.code}{reset}  {c.title}")
                out.append(f"          {dim}{c.hint}{reset}")
    return out


def markdown_table() -> str:
    lines = ["| Code | Category | Exit | Meaning | What to do |", "|---|---|---|---|---|"]
    for c in rows():
        lines.append(f"| {c.code} | {CATEGORY_NAME[c.category]} | {c.exit_code} | {c.title} | {c.hint} |")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    try:
        from core.colorlog import color_enabled
        use = color_enabled(sys.stdout)
    except Exception:
        use = False
    print("\n".join(table_lines(use)))
