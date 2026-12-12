"""core/colorlog.py - ANSI-coloured console logging for main.py.

Colours turn off automatically when output is not a terminal, when NO_COLOR is set, or with
use_color=False. On Windows, ANSI is switched on for the console (Windows Terminal / PowerShell 7 ok).
"""
import logging
import os
import sys

RESET, DIM, BOLD = "\033[0m", "\033[2m", "\033[1m"
GREEN, YELLOW, RED, CYAN, MAGENTA, BLUE, WHITE = (
    "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[35m", "\033[34m", "\033[97m")
BG_RED = "\033[41m"

LEVEL_COLOR = {"DEBUG": DIM, "INFO": GREEN, "WARNING": YELLOW, "ERROR": RED, "CRITICAL": BG_RED + WHITE}
# message keyword -> colour for the whole message (first match wins)
KEYWORDS = [
    ("[DC-", BOLD + YELLOW),       # error codes (core/errcodes.py): disconnected / hardware / software
    ("[HW-", BOLD + MAGENTA),
    ("[SW-", BOLD + CYAN),
    ("MAG/GYRO MISMATCH", BOLD + MAGENTA),
    ("INTRUSION ALERT", BOLD + RED),
    ("self-calibrated", BOLD + CYAN),
    ("Pipeline running", BOLD + GREEN),
    ("Detector trained", CYAN),
    ("BridgeStats", DIM),
]


def color_enabled(stream=None, use_color=None, env=None) -> bool:
    env = os.environ if env is None else env
    if use_color is not None:
        return use_color
    if env.get("NO_COLOR"):
        return False
    stream = stream or sys.stderr
    return bool(getattr(stream, "isatty", lambda: False)())


def enable_windows_ansi():
    if os.name == "nt":
        os.system("")      # flips the console into ANSI mode


class ColorFormatter(logging.Formatter):
    def __init__(self, fmt, datefmt=None, use_color=True):
        super().__init__(fmt, datefmt)
        self.use_color = use_color

    def format(self, record):
        if not self.use_color:
            return super().format(record)
        msg = record.getMessage()
        c = next((col for key, col in KEYWORDS if key in msg), None)
        r = logging.makeLogRecord(record.__dict__)
        r.msg, r.args = (f"{c}{msg}{RESET}" if c else msg), None
        r.levelname = f"{LEVEL_COLOR.get(record.levelname, '')}{record.levelname:<7}{RESET}"
        out = super().format(r)
        # dim the timestamp (everything before the first space after the clock)
        head, sep, tail = out.partition(" ")
        return f"{DIM}{head}{RESET}{sep}{tail}"


def setup_logging(level=logging.INFO, use_color=None, stream=None):
    stream = stream or sys.stderr
    on = color_enabled(stream, use_color)
    if on:
        enable_windows_ansi()
    h = logging.StreamHandler(stream)
    h.setFormatter(ColorFormatter("%(asctime)s [%(levelname)s] %(message)s", "%H:%M:%S", use_color=on))
    root = logging.getLogger()
    root.handlers[:] = [h]
    root.setLevel(level)
    return on
