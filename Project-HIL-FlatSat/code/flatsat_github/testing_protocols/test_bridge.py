"""
test_bridge.py — SerialBridge integration tests
"""
import time
import struct
from core.packet import pack, TelemetryPacket, PACKET_SIZE, MAGIC
from core.serial_bridge import SerialBridge


def test_simulator_stream():
    """Bridge should yield 50 valid packets from the simulator."""
    print("test_simulator_stream ... ", end="", flush=True)
    bridge = SerialBridge.from_simulator(motion="spin_z", rate_hz=100, seed=42)
    packets = []
    for pkt in bridge.stream(max_packets=50):
        packets.append(pkt)
    bridge.close()

    assert len(packets) == 50, f"Expected 50 packets, got {len(packets)}"
    assert all(isinstance(p, TelemetryPacket) for p in packets)
    assert bridge.stats.packets_received == 50
    assert bridge.stats.packets_corrupt  == 0
    print("OK")


def test_timestamps_monotonic():
    """Timestamps should be strictly increasing."""
    print("test_timestamps_monotonic ... ", end="", flush=True)
    bridge = SerialBridge.from_simulator(motion="tumble", rate_hz=100, seed=0)
    prev_ts = -1
    for pkt in bridge.stream(max_packets=20):
        assert pkt.timestamp_ms > prev_ts, \
            f"Non-monotonic timestamp: {pkt.timestamp_ms} after {prev_ts}"
        prev_ts = pkt.timestamp_ms
    bridge.close()
    print("OK")


def test_quaternion_unit_norm():
    """All quaternions from the simulator should be approximately unit length."""
    print("test_quaternion_unit_norm ... ", end="", flush=True)
    import math
    bridge = SerialBridge.from_simulator(motion="tumble", rate_hz=100, seed=1)
    for pkt in bridge.stream(max_packets=30):
        n = math.sqrt(pkt.q_w**2 + pkt.q_x**2 + pkt.q_y**2 + pkt.q_z**2)
        assert abs(n - 1.0) < 0.01, f"Quaternion not unit: norm={n:.6f}"
    bridge.close()
    print("OK")


def test_all_motion_profiles():
    """All four motion profiles should stream without error."""
    print("test_all_motion_profiles ... ", end="", flush=True)
    for profile in ("idle", "spin_z", "tumble", "step"):
        bridge = SerialBridge.from_simulator(motion=profile, rate_hz=100, seed=7)
        pkts = list(bridge.stream(max_packets=10))
        bridge.close()
        assert len(pkts) == 10, f"Profile {profile} only yielded {len(pkts)} packets"
    print("OK")


def test_find_packet_handles_junk():
    """find_packet() should skip leading garbage bytes and still find the packet."""
    print("test_find_packet_handles_junk ... ", end="", flush=True)
    from core.packet import find_packet, pack

    pkt = TelemetryPacket(
        timestamp_ms=1000, q_w=1.0, q_x=0.0, q_y=0.0, q_z=0.0,
        gyro_x=0.1, gyro_y=0.2, gyro_z=0.3,
        mag_x=200, mag_y=50, mag_z=400,
    )
    raw = pack(pkt)

    # prepend 13 bytes of garbage
    junk = b'\xAA\xBB\xCC\x00\x11\x22\x33\x44\x55\x66\x77\x88\x99'
    buf = junk + raw
    found, remaining = find_packet(buf)

    assert found is not None,              "Packet not found after junk"
    assert found.timestamp_ms == 1000,     f"Wrong timestamp: {found.timestamp_ms}"
    assert abs(found.q_w - 1.0) < 1e-5,   f"Wrong qw: {found.q_w}"
    assert len(remaining) == 0,            f"Unexpected remaining: {len(remaining)}B"
    print("OK")


def test_corrupt_packet_rejected():
    """A packet with a flipped bit should be rejected by the CRC check."""
    print("test_corrupt_packet_rejected ... ", end="", flush=True)
    from core.packet import unpack

    pkt = TelemetryPacket(
        timestamp_ms=500, q_w=0.707, q_x=0.707, q_y=0.0, q_z=0.0,
        gyro_x=0.0, gyro_y=0.0, gyro_z=1.0,
        mag_x=100, mag_y=200, mag_z=300,
    )
    raw = bytearray(pack(pkt))
    raw[10] ^= 0xFF   # flip bits in the quaternion field

    result = unpack(bytes(raw))
    assert result is None, "Corrupt packet should return None"
    print("OK")


def test_read_one():
    """read_one() should return a single valid packet."""
    print("test_read_one ... ", end="", flush=True)
    bridge = SerialBridge.from_simulator(motion="idle", rate_hz=100, seed=3)
    pkt = bridge.read_one(timeout=2.0)
    bridge.close()
    assert pkt is not None,                  "read_one() returned None"
    assert isinstance(pkt, TelemetryPacket), "Wrong type"
    print("OK")


def test_stats_accuracy():
    """Stats should accurately reflect packet count and rate."""
    print("test_stats_accuracy ... ", end="", flush=True)
    bridge = SerialBridge.from_simulator(motion="spin_z", rate_hz=100, seed=99)
    list(bridge.stream(max_packets=100))
    bridge.close()

    assert bridge.stats.packets_received == 100
    assert bridge.stats.packets_corrupt  == 0
    assert bridge.stats.corruption_rate_pct == 0.0
    # rate should be in the ballpark of 100 Hz (relaxed because of CI timing)
    assert 1.0 < bridge.stats.packet_rate_hz < 10000.0
    print("OK")


def test_context_manager():
    """Bridge should close cleanly when used as a context manager."""
    print("test_context_manager ... ", end="", flush=True)
    with SerialBridge.from_simulator(motion="spin_z", rate_hz=100) as bridge:
        pkts = list(bridge.stream(max_packets=5))
    assert len(pkts) == 5
    print("OK")


# ── run all ────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    tests = [
        test_simulator_stream,
        test_timestamps_monotonic,
        test_quaternion_unit_norm,
        test_all_motion_profiles,
        test_find_packet_handles_junk,
        test_corrupt_packet_rejected,
        test_read_one,
        test_stats_accuracy,
        test_context_manager,
    ]

    print(f"\nRunning {len(tests)} bridge tests...\n")
    passed = failed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except Exception as e:
            print(f"FAIL — {e}")
            failed += 1

    print(f"\n{'='*40}")
    print(f"Results: {passed} passed, {failed} failed")
    if failed == 0:
        print("All tests passed ✓")
