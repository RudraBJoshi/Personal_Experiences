"""Connection behaviour of MotorController: retries, boot banner, handshake (fake pyserial, no sleeping)."""
import os
import sys
import types

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import motor_controller as mc
from core.errcodes import MotorTimeout, MOTOR_NO_RESPONSE, LINK_DOWN, PORT_BUSY, classify_exception


class SerialException(Exception):
    pass


SerialException.__module__ = "serial.serialutil"

LINK_MSG = "could not open port 'COM5': PermissionError(13, 'A device attached to the system is not functioning.', None, 31)"
BUSY_MSG = "could not open port 'COM5': PermissionError(13, 'Access is denied.', None, 5)"


def make_serial_module(open_errors=(), boot_lines=(), answers=True):
    """open_errors: messages for the first N open() calls; boot_lines: lines the 'board' prints after open."""
    state = types.SimpleNamespace(opens=0, writes=[], instances=[])

    class Serial:
        def __init__(self):
            self.port = self.baudrate = None
            self.timeout = self.write_timeout = None
            self.dtr, self.rts = True, True
            self.is_open = False
            self._rx = []
            state.instances.append(self)

        def open(self):
            state.opens += 1
            if state.opens <= len(open_errors):
                raise SerialException(open_errors[state.opens - 1])
            self.is_open = True
            self._rx = [l if isinstance(l, bytes) else l.encode() for l in boot_lines]

        def readline(self):
            return self._rx.pop(0) if self._rx else b""

        def reset_input_buffer(self):
            self._rx.clear()

        def write(self, b):
            state.writes.append(b)
            if isinstance(answers, list):
                if b.decode().strip() == "STATUS" and answers:
                    self._rx.append(answers.pop(0))
            elif answers:
                cmd = b.decode().strip()
                self._rx.append({"STATUS": b"STATUS 0.000 stopped\n", "STOP": b"OK STOP\n"}.get(cmd, b"OK\n"))

        def flush(self):
            pass

        def close(self):
            self.is_open = False

    return types.SimpleNamespace(Serial=Serial, SerialException=SerialException), state


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(mc.time, "sleep", lambda s: None)


def connect(mod, monkeypatch, **kw):
    monkeypatch.setitem(sys.modules, "serial", mod)
    kw.setdefault("boot_wait_s", 0.3)
    return mc.MotorController("COM5", **kw)


def test_connects_with_dtr_high_and_rts_left_at_the_default(monkeypatch):
    mod, st = make_serial_module(boot_lines=["=== FlatSat Stepper Controller ===\n", "Ready. Commands: SPIN\n"])
    m = connect(mod, monkeypatch)
    ser = st.instances[0]
    assert ser.dtr is True and ser.rts is True and ser.port == "COM5" and ser.baudrate == 115200
    assert b"STATUS\n" in st.writes
    assert m._ser.timeout == 2.0           # read timeout restored after the boot wait


def test_works_when_the_board_does_not_reboot(monkeypatch):
    mod, st = make_serial_module(boot_lines=[])
    connect(mod, monkeypatch)
    assert b"STATUS\n" in st.writes


def test_first_open_fails_with_link_error_then_succeeds(monkeypatch):
    mod, st = make_serial_module(open_errors=[LINK_MSG, LINK_MSG], boot_lines=["Ready.\n"])
    connect(mod, monkeypatch, retry_s=0)
    assert st.opens == 3


def test_gives_up_after_open_attempts_and_keeps_the_error(monkeypatch):
    mod, st = make_serial_module(open_errors=[LINK_MSG] * 5)
    with pytest.raises(SerialException) as ei:
        connect(mod, monkeypatch, open_attempts=3, retry_s=0)
    assert st.opens == 3 and classify_exception(ei.value)[0] is LINK_DOWN


def test_busy_port_is_not_retried(monkeypatch):
    mod, st = make_serial_module(open_errors=[BUSY_MSG] * 5)
    with pytest.raises(SerialException) as ei:
        connect(mod, monkeypatch, retry_s=0)
    assert st.opens == 1 and classify_exception(ei.value)[0] is PORT_BUSY


def test_silent_board_gives_dc301_with_hint_and_closes_port(monkeypatch):
    mod, st = make_serial_module(boot_lines=[], answers=False)
    with pytest.raises(MotorTimeout) as ei:
        connect(mod, monkeypatch)
    assert ei.value.code is MOTOR_NO_RESPONSE
    assert "never answered STATUS" in ei.value.detail and "serial monitor" in ei.value.detail
    assert st.instances[0].is_open is False


def test_late_boot_banner_is_waited_for(monkeypatch):
    # banner arrives after some empty reads: still connects
    mod, st = make_serial_module(boot_lines=[b"", b"", b"Ready. Commands\n"])
    connect(mod, monkeypatch)


def test_garbled_status_reply_is_retried_then_accepted(monkeypatch):
    mod, st = make_serial_module(answers=[b"STATUS 0.0\x00\x00\x08", b"STATUS 0.000 stopped\r\n"])
    connect(mod, monkeypatch)
    assert st.writes.count(b"STATUS\n") == 2


def test_always_garbled_gives_dc301(monkeypatch):
    mod, st = make_serial_module(answers=[b"STATUS 0.0\x00\x00\x08"] * 5)
    with pytest.raises(MotorTimeout) as ei:
        connect(mod, monkeypatch)
    assert "garbled" in ei.value.detail
