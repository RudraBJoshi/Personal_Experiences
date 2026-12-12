"""Tests for core/colorlog.py."""
import io, logging, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import colorlog


def _emit(use_color, level, msg):
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(colorlog.ColorFormatter("%(asctime)s [%(levelname)s] %(message)s", "%H:%M:%S", use_color))
    lg = logging.getLogger(f"t{use_color}{level}{msg}")
    lg.handlers[:] = [h]; lg.setLevel(logging.DEBUG); lg.propagate = False
    lg.log(level, msg)
    return buf.getvalue()


def test_plain_has_no_escape_codes():
    out = _emit(False, logging.WARNING, "MAG/GYRO MISMATCH t=1")
    assert "\033" not in out and "MAG/GYRO MISMATCH" in out and "WARNING" in out


def test_color_levels_and_keywords():
    assert colorlog.YELLOW in _emit(True, logging.WARNING, "plain warning")
    assert colorlog.RED in _emit(True, logging.ERROR, "bad")
    assert colorlog.MAGENTA in _emit(True, logging.WARNING, "MAG/GYRO MISMATCH t=1")
    assert colorlog.CYAN in _emit(True, logging.INFO, "mag-vs-gyro self-calibrated on 223")


def test_message_text_survives_and_resets():
    out = _emit(True, logging.INFO, "hello 50% done")
    assert "hello 50% done" in out
    assert out.count("\033[0m") >= 2


def test_color_enabled_rules():
    class T:
        def isatty(self): return True
    class F:
        def isatty(self): return False
    assert colorlog.color_enabled(T(), env={})
    assert not colorlog.color_enabled(F(), env={})
    assert not colorlog.color_enabled(T(), env={"NO_COLOR": "1"})
    assert colorlog.color_enabled(F(), use_color=True, env={})
    assert not colorlog.color_enabled(T(), use_color=False, env={})


def test_setup_logging_plain_when_not_tty():
    buf = io.StringIO()
    on = colorlog.setup_logging(stream=buf)
    logging.getLogger("x").info("hi")
    assert on is False and "\033" not in buf.getvalue() and "hi" in buf.getvalue()
