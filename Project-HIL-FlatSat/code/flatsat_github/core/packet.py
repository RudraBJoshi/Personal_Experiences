"""
packet.py — FlatSat telemetry packet definition
================================================
Single source of truth for the binary packet schema.
Both the Arduino firmware and the Python parser must agree on this layout.

Packet layout (46 bytes total):
  [0:4]   magic      : uint32  = 0xDEADBEEF  (sync word)
  [4:8]   timestamp  : uint32  (milliseconds since boot)
  [8:24]  quaternion : float32 × 4  (w, x, y, z)  — unit quaternion
  [24:36] gyro       : float32 × 3  (wx, wy, wz)  — rad/s
  [36:42] mag        : int16  × 3   (mx, my, mz)  — raw magnetometer counts
  [42:46] crc        : uint32  (CRC-32 over bytes [0:42])

All values little-endian (matches Arduino's native byte order).

Second packet type (type B, accelerometer), sent in every Nth slot between type-A packets:
  [0:4]   magic      : uint32  = 0xACCE1B01  (different sync word from type A)
  [4:8]   timestamp  : uint32  (milliseconds since boot, same clock as type A)
  [8:14]  accel      : int16  × 3   (ax, ay, az) - raw MPU-6050 counts, sensor frame
  [14:18] crc        : uint32  (CRC-32 over bytes [0:14])
At the default +-2 g range 1 g = 16384 counts.  Type A is unchanged, so an old host just
skips type-B bytes as garbage.
"""

import struct
import zlib
from dataclasses import dataclass
from typing import Optional

# ── constants ──────────────────────────────────────────────────────────────────
MAGIC          = 0xDEADBEEF
CRC_FMT        = "<I"        # crc32
FULL_FMT       = "<II4f3f3hI"   # full packet in one struct (magic+ts+quat+gyro+mag+crc)

PAYLOAD_FMT    = "<II4f3f3h"    # everything except CRC
PAYLOAD_SIZE   = struct.calcsize(PAYLOAD_FMT)      # 42
CRC_OFFSET     = PAYLOAD_SIZE                       # CRC starts at byte 42
CRC_SIZE       = struct.calcsize(CRC_FMT)          # 4
PACKET_SIZE    = PAYLOAD_SIZE + CRC_SIZE            # 46

# type B: accelerometer packet
ACCEL_MAGIC        = 0xACCE1B01
ACCEL_PAYLOAD_FMT  = "<II3h"
ACCEL_PAYLOAD_SIZE = struct.calcsize(ACCEL_PAYLOAD_FMT)    # 14
ACCEL_SIZE         = ACCEL_PAYLOAD_SIZE + CRC_SIZE         # 18
ACCEL_LSB_PER_G    = 16384.0                               # MPU-6050 at +-2 g
ACCEL_EVERY_N      = 4                                     # firmware sends one B every N slots


# ── dataclass ──────────────────────────────────────────────────────────────────
@dataclass
class TelemetryPacket:
    """Parsed telemetry packet from the FlatSat."""
    timestamp_ms : int              # milliseconds since Arduino boot
    q_w          : float            # quaternion scalar
    q_x          : float
    q_y          : float
    q_z          : float
    gyro_x       : float            # rad/s
    gyro_y       : float
    gyro_z       : float
    mag_x        : int              # raw magnetometer counts
    mag_y        : int
    mag_z        : int

    # ── convenience properties ─────────────────────────────────────────────────
    @property
    def quaternion(self) -> tuple[float, float, float, float]:
        return (self.q_w, self.q_x, self.q_y, self.q_z)

    @property
    def gyro(self) -> tuple[float, float, float]:
        return (self.gyro_x, self.gyro_y, self.gyro_z)

    @property
    def mag(self) -> tuple[int, int, int]:
        return (self.mag_x, self.mag_y, self.mag_z)

    @property
    def timestamp_s(self) -> float:
        return self.timestamp_ms / 1000.0

    def __repr__(self) -> str:
        return (
            f"TelemetryPacket(t={self.timestamp_ms}ms "
            f"q=({self.q_w:.3f},{self.q_x:.3f},{self.q_y:.3f},{self.q_z:.3f}) "
            f"ω=({self.gyro_x:.3f},{self.gyro_y:.3f},{self.gyro_z:.3f}) rad/s "
            f"mag=({self.mag_x},{self.mag_y},{self.mag_z}))"
        )


# ── serialization ──────────────────────────────────────────────────────────────
def pack(pkt: TelemetryPacket) -> bytes:
    """Serialize a TelemetryPacket to bytes, appending CRC-32."""
    payload = struct.pack(
        PAYLOAD_FMT,
        MAGIC,
        pkt.timestamp_ms,
        pkt.q_w, pkt.q_x, pkt.q_y, pkt.q_z,
        pkt.gyro_x, pkt.gyro_y, pkt.gyro_z,
        pkt.mag_x, pkt.mag_y, pkt.mag_z,
    )
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    return payload + struct.pack(CRC_FMT, crc)


def unpack(raw: bytes) -> Optional[TelemetryPacket]:
    """
    Deserialize bytes into a TelemetryPacket.
    Returns None if magic mismatch, wrong size, or CRC failure.
    """
    if len(raw) != PACKET_SIZE:
        return None

    # CRC check
    received_crc = struct.unpack_from(CRC_FMT, raw, CRC_OFFSET)[0]
    computed_crc = zlib.crc32(raw[:CRC_OFFSET]) & 0xFFFFFFFF
    if received_crc != computed_crc:
        return None

    # Magic check
    magic = struct.unpack_from("<I", raw, 0)[0]
    if magic != MAGIC:
        return None

    _, ts, qw, qx, qy, qz, gx, gy, gz, mx, my, mz, _ = struct.unpack(FULL_FMT, raw)

    return TelemetryPacket(
        timestamp_ms=ts,
        q_w=qw, q_x=qx, q_y=qy, q_z=qz,
        gyro_x=gx, gyro_y=gy, gyro_z=gz,
        mag_x=mx, mag_y=my, mag_z=mz,
    )


def find_packet(buf: bytes) -> tuple[Optional[TelemetryPacket], bytes]:
    """
    Scan a byte buffer for a valid packet, skipping any leading garbage.
    Returns (packet, remaining_buffer) or (None, original_buffer).
    Used by the serial bridge to handle partial / misaligned reads.
    """
    magic_bytes = struct.pack("<I", MAGIC)
    idx = buf.find(magic_bytes)
    if idx == -1:
        # No magic found — discard all but last 3 bytes (could be partial magic)
        return None, buf[-3:]
    if idx > 0:
        buf = buf[idx:]   # skip leading garbage
    if len(buf) < PACKET_SIZE:
        return None, buf  # wait for more data

    pkt = unpack(buf[:PACKET_SIZE])
    remaining = buf[PACKET_SIZE:]
    return pkt, remaining


# ── type B: accelerometer packet ───────────────────────────────────────────────
@dataclass
class AccelPacket:
    """Accelerometer sample (raw MPU-6050 counts, sensor frame)."""
    timestamp_ms : int
    ax           : int
    ay           : int
    az           : int

    @property
    def counts(self) -> tuple[int, int, int]:
        return (self.ax, self.ay, self.az)

    @property
    def g(self) -> tuple[float, float, float]:
        return (self.ax / ACCEL_LSB_PER_G, self.ay / ACCEL_LSB_PER_G, self.az / ACCEL_LSB_PER_G)


def pack_accel(pkt: AccelPacket) -> bytes:
    payload = struct.pack(ACCEL_PAYLOAD_FMT, ACCEL_MAGIC, pkt.timestamp_ms, pkt.ax, pkt.ay, pkt.az)
    return payload + struct.pack(CRC_FMT, zlib.crc32(payload) & 0xFFFFFFFF)


def unpack_accel(raw: bytes) -> Optional[AccelPacket]:
    """Returns None on wrong size, CRC failure or magic mismatch."""
    if len(raw) != ACCEL_SIZE:
        return None
    if struct.unpack_from(CRC_FMT, raw, ACCEL_PAYLOAD_SIZE)[0] != (zlib.crc32(raw[:ACCEL_PAYLOAD_SIZE]) & 0xFFFFFFFF):
        return None
    magic, ts, ax, ay, az = struct.unpack_from(ACCEL_PAYLOAD_FMT, raw, 0)
    if magic != ACCEL_MAGIC:
        return None
    return AccelPacket(timestamp_ms=ts, ax=ax, ay=ay, az=az)


# ── mixed stream ───────────────────────────────────────────────────────────────
_MAGIC_A = struct.pack("<I", MAGIC)
_MAGIC_B = struct.pack("<I", ACCEL_MAGIC)


def find_frame(buf: bytes):
    """
    Scan a byte buffer for the next valid frame of EITHER type.
    Returns (frame, remaining): frame is a TelemetryPacket, an AccelPacket, or None.
      - no magic found     -> (None, last 3 bytes)
      - frame incomplete   -> (None, buf starting at the magic)  [wait for more data]
      - corrupt type A     -> (None, buf after the 46 bytes)      [same as find_packet]
      - corrupt type B     -> (None, buf after the 4 magic bytes) [resync; a short frame must not
                              swallow the start of the next type-A packet]
    """
    ia, ib = buf.find(_MAGIC_A), buf.find(_MAGIC_B)
    cands = [i for i in (ia, ib) if i != -1]
    if not cands:
        return None, buf[-3:]
    idx = min(cands)
    if idx > 0:
        buf = buf[idx:]
    if buf[:4] == _MAGIC_A:
        if len(buf) < PACKET_SIZE:
            return None, buf
        return unpack(buf[:PACKET_SIZE]), buf[PACKET_SIZE:]
    if len(buf) < ACCEL_SIZE:
        return None, buf
    pkt = unpack_accel(buf[:ACCEL_SIZE])
    if pkt is None:
        return None, buf[4:]
    return pkt, buf[ACCEL_SIZE:]
