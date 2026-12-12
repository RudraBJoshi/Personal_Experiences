"""Tests for the type-B accelerometer packet and the mixed A/B stream."""
import os, random, struct, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import pytest

from core.packet import (TelemetryPacket, AccelPacket, pack, unpack, pack_accel, unpack_accel,
                         find_frame, find_packet, PACKET_SIZE, ACCEL_SIZE, ACCEL_MAGIC, ACCEL_LSB_PER_G,
                         ACCEL_EVERY_N)
from core.serial_bridge import SerialBridge, _ByteSource
from core.mount import MountCorrection


def A(i):
    return TelemetryPacket(1000 + 66 * i, 1.0, 0.0, 0.0, 0.0, 0.01 * i, 0.0, -0.5, 1, 2, 3)


def B(i, ax=100, ay=-200, az=16384):
    return AccelPacket(1000 + 66 * i, ax, ay, az)


class Feed(_ByteSource):
    """Hands out a byte string in random-sized chunks, like a serial port."""
    def __init__(self, data, seed=0, max_chunk=70):
        self.data, self.rng, self.max = data, random.Random(seed), max_chunk
    def read(self, n):
        k = self.rng.randint(1, self.max)
        out, self.data = self.data[:k], self.data[k:]
        return out


def stream_bytes(n, every=ACCEL_EVERY_N):
    out = b""
    for i in range(n):
        out += pack(A(i))
        if i % every == every - 1:
            out += pack_accel(B(i, ax=i, ay=-i, az=16384))
    return out


# ── sizes / round trip ──────────────────────────────────────────────────────────
def test_sizes_and_magic_differ():
    assert ACCEL_SIZE == 18 and PACKET_SIZE == 46
    assert len(pack_accel(B(0))) == ACCEL_SIZE
    assert struct.unpack_from("<I", pack_accel(B(0)), 0)[0] == ACCEL_MAGIC != 0xDEADBEEF


def test_roundtrip_and_g_conversion():
    p = B(3, 1, -2, 16384)
    q = unpack_accel(pack_accel(p))
    assert q == p
    assert q.g == (1 / ACCEL_LSB_PER_G, -2 / ACCEL_LSB_PER_G, 1.0)


def test_int16_extremes():
    p = AccelPacket(5, -32768, 32767, 0)
    assert unpack_accel(pack_accel(p)) == p


def test_unpack_accel_rejects_bad_crc_size_magic():
    raw = bytearray(pack_accel(B(0)))
    assert unpack_accel(bytes(raw[:-1])) is None
    bad = bytearray(raw); bad[9] ^= 0x40
    assert unpack_accel(bytes(bad)) is None
    assert unpack_accel(pack(A(0))[:ACCEL_SIZE]) is None


def test_type_a_unchanged():
    p = A(7)
    q = unpack(pack(p))
    assert q.timestamp_ms == p.timestamp_ms and (q.mag_x, q.mag_y, q.mag_z) == (1, 2, 3)
    assert np.allclose(q.quaternion, p.quaternion) and np.allclose(q.gyro, p.gyro, atol=1e-6)
    assert len(pack(p)) == PACKET_SIZE


# ── find_frame ──────────────────────────────────────────────────────────────────
def test_find_frame_both_types_and_order():
    buf = pack(A(0)) + pack_accel(B(1)) + pack(A(2))
    f1, buf = find_frame(buf); f2, buf = find_frame(buf); f3, buf = find_frame(buf)
    assert isinstance(f1, TelemetryPacket) and isinstance(f2, AccelPacket) and isinstance(f3, TelemetryPacket)
    assert buf == b""


def test_find_frame_partial_waits():
    raw = pack_accel(B(1))
    f, rest = find_frame(raw[:10])
    assert f is None and rest == raw[:10]
    f, rest = find_frame(pack(A(0))[:30])
    assert f is None


def test_find_frame_skips_garbage():
    f, rest = find_frame(b"\x01\x02\x03" + pack_accel(B(2)) + b"xx")
    assert isinstance(f, AccelPacket) and rest == b"xx"


def test_corrupt_b_does_not_swallow_next_a():
    bad = bytearray(pack_accel(B(1))); bad[10] ^= 0xFF
    buf = bytes(bad) + pack(A(2))
    f, buf = find_frame(buf)
    assert f is None
    f, buf = find_frame(buf)          # resyncs and finds the following A
    assert isinstance(f, TelemetryPacket) and f.timestamp_ms == A(2).timestamp_ms


def test_old_find_packet_still_works_on_a_only_streams():
    pkt, rest = find_packet(pack(A(4)) + pack(A(5)))
    assert pkt.timestamp_ms == A(4).timestamp_ms and rest == pack(A(5))


# ── bridge ──────────────────────────────────────────────────────────────────────
def collect(data, seed=0, mount=None):
    br = SerialBridge(Feed(data, seed), expected_rate_hz=15, mount=mount)
    got = []
    while True:
        p = br.read_one(timeout=0.05)
        if p is None:
            break
        got.append(p)
    return br, got


@pytest.mark.parametrize("seed", range(5))
def test_bridge_mixed_stream_all_telemetry_and_accel_recovered(seed):
    n = 60
    br, got = collect(stream_bytes(n), seed)
    assert [p.timestamp_ms for p in got] == [A(i).timestamp_ms for i in range(n)]
    assert br.stats.packets_received == n
    assert br.stats.accel_received == n // ACCEL_EVERY_N
    assert br.stats.packets_corrupt == 0
    last_b_index = max(i for i in range(n) if i % ACCEL_EVERY_N == ACCEL_EVERY_N - 1)
    assert br.accel_latest.ax == last_b_index and br.accel_latest.ay == -last_b_index


def test_bridge_stream_generator_same_result_and_no_garbage_accounting():
    n = 40
    br = SerialBridge(Feed(stream_bytes(n), 3), expected_rate_hz=15)
    got = list(br.stream(max_packets=n, on_corrupt="silent"))
    assert len(got) == n
    assert br.stats.bytes_discarded == 0          # good B packets are not "garbage"
    assert br.stats.accel_received >= n // ACCEL_EVERY_N - 1


def test_bridge_a_only_stream_unchanged_and_no_accel():
    data = b"".join(pack(A(i)) for i in range(30))
    br, got = collect(data, 1)
    assert len(got) == 30 and br.accel_latest is None and br.latest_accel() is None


def test_bridge_corrupt_b_counts_and_stream_survives():
    data = b""
    for i in range(20):
        data += pack(A(i))
        if i % 4 == 3:
            b = bytearray(pack_accel(B(i)))
            if i == 7:
                b[11] ^= 0x55
            data += bytes(b)
    br = SerialBridge(Feed(data, 2), expected_rate_hz=15)
    got = list(br.stream(max_packets=20, on_corrupt="silent"))
    assert len(got) == 20
    assert br.stats.packets_corrupt >= 1
    # B packets follow A3, A7, A11, A15, A19; the stream stops right after A19 (B19 never read)
    # and the one at A7 is corrupt -> 3 good ones
    assert br.stats.accel_received == 3


def test_bridge_garbage_between_frames():
    data = pack(A(0)) + b"\x00\xff\x13" + pack_accel(B(1)) + b"junk" + pack(A(2))
    br, got = collect(data, 4)
    assert [p.timestamp_ms for p in got] == [A(0).timestamp_ms, A(2).timestamp_ms]
    assert br.stats.accel_received == 1


def test_latest_accel_body_frame_uses_mount():
    # a mount that maps sensor +X (spin axis) to body Z: gravity along -X sensor
    m = MountCorrection.from_spin_axis(np.array([-1.0, 0.0, 0.0]))
    data = pack(A(0)) + pack_accel(AccelPacket(1010, -16384, 0, 0)) + pack(A(1))
    br = SerialBridge(Feed(data, 5), expected_rate_hz=15, mount=m)
    for _ in range(2):
        br.read_one(timeout=0.05)
    raw, ms = br.latest_accel()
    assert raw == (-16384, 0, 0) and ms == 1010
    (bx, by, bz), _ = br.latest_accel(body=True)
    assert np.allclose([bx, by, bz], m.rotate_vector(np.array([-16384.0, 0, 0])))
    assert abs(bz) > 15000 and abs(bx) < 1 and abs(by) < 1       # spin axis lands on body Z


# ── bandwidth ───────────────────────────────────────────────────────────────────
def test_link_budget_one_in_four_fits_with_margin():
    hz = 15.15                                # firmware: 1000 // 15 = 66 ms slots
    bytes_per_s = hz * (PACKET_SIZE + ACCEL_SIZE / ACCEL_EVERY_N)
    assert bytes_per_s < 0.80 * 960
    one_to_one = hz * (PACKET_SIZE + ACCEL_SIZE)
    assert one_to_one > 0.95 * 960             # why 1:1 alternation was rejected


# ── characterize rows ───────────────────────────────────────────────────────────
def test_characterize_row_matches_header_with_and_without_accel():
    import characterize as ch
    m = MountCorrection.identity()
    p = A(0)
    row = ch._row(1, "static", "static", 0.1, p, m.apply(p))
    assert len(row) == len(ch.HEADER)
    assert row[-7:] == [""] * 7

    br = SerialBridge(Feed(pack(A(0)) + pack_accel(AccelPacket(1030, 0, 0, 16384)) + pack(A(1))), 15)
    br.read_one(timeout=0.05); br.read_one(timeout=0.05)
    cols = ch._accel_cols(br, m, A(1).timestamp_ms)
    assert cols[:3] == [0.0, 0.0, 1.0] and cols[3:6] == [0.0, 0.0, 1.0]
    assert cols[6] == A(1).timestamp_ms - 1030
    row = ch._row(1, "static", "static", 0.1, A(1), m.apply(A(1)), cols)
    assert len(row) == len(ch.HEADER)


def test_characterize_blank_before_first_accel():
    import characterize as ch
    br = SerialBridge(Feed(b""), 15)
    assert ch._accel_cols(br, MountCorrection.identity(), 1234) == [""] * 7
