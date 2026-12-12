"""probe_motor.py - find out why the Nano's port will not connect from Python.
Close the Arduino IDE (and its Serial Monitor) first, then:   python probe_motor.py --port COM5
It opens the port three different ways, prints every error in full, lists what the Nano says by itself
after the open, sends STATUS, and checks whether the port disappears and comes back (a reboot)."""
import argparse
import sys
import time

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    sys.exit("pyserial is not installed in this Python:  pip install pyserial")

ap = argparse.ArgumentParser()
ap.add_argument("--port", default="COM5")
ap.add_argument("--baud", type=int, default=115200)
a = ap.parse_args()


def ports():
    return {p.device: f"{p.description} [{p.hwid}]" for p in list_ports.comports()}


def listen(ser, seconds):
    end, got = time.time() + seconds, []
    ser.timeout = 0.25
    while time.time() < end:
        line = ser.readline()
        if line:
            got.append(line)
    return got


print("TIP: for a clean test, unplug the Nano's USB cable, wait 3 s, plug it back in, wait 5 s, then run this.")
print(f"Ports Python can see now: {ports() or 'none'}")
if a.port not in ports():
    print(f"\n!! {a.port} is not in that list. Python does not see it at all (replug the Nano, check the COM number).")

# The same default open three times in a row tests the real question: does the Nano answer on EVERY open,
# or only on the first one after it was plugged in?
strategies = [("open #1, pyserial defaults (what TERMINUS uses)", True, True),
              ("open #2, same defaults, 3 s after #1 closed", True, True),
              ("open #3, same defaults", True, True),
              ("DTR on, RTS off", True, False),
              ("DTR off, RTS off", False, False)]
results = []
for name, dtr, rts in strategies:
    print(f"\n=== {name} ===")
    ser = serial.Serial()
    ser.port, ser.baudrate, ser.timeout, ser.write_timeout = a.port, a.baud, 1.0, 1.0
    ser.dtr, ser.rts = dtr, rts
    t0 = time.time()
    try:
        ser.open()
    except Exception as e:
        print(f"  OPEN FAILED after {time.time() - t0:.1f}s: {type(e).__name__}: {e}")
        results.append((name, "open failed: " + str(e)))
        time.sleep(3)
        continue
    print(f"  opened in {time.time() - t0:.1f}s")
    try:
        boot = listen(ser, 4)
        print(f"  heard on its own for 4 s: {len(boot)} lines" + (f"  e.g. {boot[0]!r} ... {boot[-1]!r}" if boot else ""))
        ser.reset_input_buffer()
        ser.write(b"STATUS\n"); ser.flush()
        reply = listen(ser, 2.5)
        print(f"  reply to STATUS: {reply!r}")
        results.append((name, "OK" if any(r.startswith(b"STATUS") for r in reply) else "opened but no STATUS reply"
                        + (" (it did print a banner)" if boot else " (and it said nothing)")))
    except Exception as e:
        print(f"  FAILED while talking: {type(e).__name__}: {e}")
        results.append((name, f"failed while talking: {e}"))
    finally:
        try:
            ser.close()
        except Exception:
            pass
    time.sleep(3)
    print(f"  ports afterwards: {list(ports())}")

print("\n=== SUMMARY (copy this block back) ===")
for n, r in results:
    print(f"  {n}: {r}")
print(f"  python {sys.version.split()[0]}  pyserial {serial.__version__}")
