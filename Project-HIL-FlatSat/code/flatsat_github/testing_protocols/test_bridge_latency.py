"""
test_bridge_latency.py - the host must keep up with the stream (no growing lag).

Regression: read_one()/stream() used to do one blocking port read per packet (up to 0.1 s
each), capping the host near 10 packets/s on a 15 Hz stream. Readings then fell further
behind real time and the closed-loop probe measured the plate BEFORE it started moving.
"""
import time

from core.packet import TelemetryPacket, pack
from core.serial_bridge import SerialBridge, _ByteSource


class SlowPortSource(_ByteSource):
    """Mimics pyserial: each read() costs `read_cost` seconds when no data is waiting."""
    def __init__(self, backlog_packets, read_cost=0.1):
        self.data = b"".join(pack(TelemetryPacket(i * 66, 1.0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
                             for i in range(backlog_packets))
        self.read_cost = read_cost
        self.reads = 0

    def read(self, n):
        self.reads += 1
        if not self.data:
            time.sleep(self.read_cost)
            return b""
        out, self.data = self.data[:n], self.data[n:]
        return out

    def close(self):
        pass

    @property
    def source_name(self):
        return "slow"


def test_read_one_drains_backlog_fast():
    print("test_read_one_drains_backlog_fast ... ", end="", flush=True)
    src = SlowPortSource(backlog_packets=40)
    b = SerialBridge(src, expected_rate_hz=15)
    t0 = time.time()
    got = [b.read_one(timeout=1.0) for _ in range(40)]
    dt = time.time() - t0
    assert all(p is not None for p in got)
    assert [p.timestamp_ms for p in got] == [i * 66 for i in range(40)]
    assert dt < 0.5, f"draining 40 buffered packets took {dt:.2f}s (should be near-instant)"
    print("OK")


def test_stream_drains_backlog_fast():
    print("test_stream_drains_backlog_fast ... ", end="", flush=True)
    src = SlowPortSource(backlog_packets=40)
    b = SerialBridge(src, expected_rate_hz=15)
    t0 = time.time()
    got = list(b.stream(max_packets=40))
    dt = time.time() - t0
    assert len(got) == 40
    assert dt < 0.5, f"stream took {dt:.2f}s for a 40-packet backlog"
    print("OK")


if __name__ == "__main__":
    tests = [test_read_one_drains_backlog_fast, test_stream_drains_backlog_fast]
    print(f"\nRunning {len(tests)} latency tests...\n")
    passed = failed = 0
    for t in tests:
        try:
            t(); passed += 1
        except Exception as e:
            import traceback; print(f"FAIL - {e!r}"); traceback.print_exc(); failed += 1
    print(f"\n{'='*40}\nResults: {passed} passed, {failed} failed")
    if failed == 0:
        print("All tests passed ✓")
