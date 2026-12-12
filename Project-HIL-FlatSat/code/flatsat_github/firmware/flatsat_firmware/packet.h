// packet.h — FlatSat telemetry packet definition
// ================================================
// Defines the binary packet format streamed over UART at 115200 baud.
// Must stay in sync with core/packet.py on the Python side.
//
// Packet layout (46 bytes total):
//   [0:4]   magic      : uint32  = 0xDEADBEEF
//   [4:8]   timestamp  : uint32  milliseconds since boot
//   [8:24]  quaternion : float   w, x, y, z
//   [24:36] gyro       : float   wx, wy, wz  (rad/s)
//   [36:42] mag        : int16   mx, my, mz  (raw counts)
//   [42:46] crc        : uint32  CRC-32 over bytes [0:42]

#ifndef PACKET_H
#define PACKET_H

#include <Arduino.h>

// ── magic sync word ────────────────────────────────────────────────────────────
#define PACKET_MAGIC     0xDEADBEEF
#define PACKET_SIZE      46         // total bytes per packet
#define BAUD_RATE        115200
#define PACKET_RATE_HZ   100        // packets per second
#define PACKET_INTERVAL_MS (1000 / PACKET_RATE_HZ)  // 10 ms

// ── packet struct ──────────────────────────────────────────────────────────────
// __attribute__((packed)) prevents the compiler from adding padding bytes,
// which would break the byte-for-byte agreement with Python's struct.unpack.
typedef struct __attribute__((packed)) {
    uint32_t magic;        // 0xDEADBEEF — lets the Python parser sync on this
    uint32_t timestamp_ms; // millis() since boot
    float    q_w;          // quaternion scalar component
    float    q_x;
    float    q_y;
    float    q_z;
    float    gyro_x;       // angular velocity rad/s
    float    gyro_y;
    float    gyro_z;
    int16_t  mag_x;        // raw HMC5883L counts
    int16_t  mag_y;
    int16_t  mag_z;
    uint32_t crc;          // CRC-32 over all preceding bytes
} TelemetryPacket;

// Compile-time size check — will error if struct layout doesn't match
static_assert(sizeof(TelemetryPacket) == PACKET_SIZE,
    "TelemetryPacket size mismatch — check padding / alignment");

// ── CRC-32 ─────────────────────────────────────────────────────────────────────
// Standard CRC-32 matching Python's zlib.crc32()
uint32_t crc32(const uint8_t* data, size_t length);

// ── helpers ────────────────────────────────────────────────────────────────────
// Fill magic + timestamp, compute and set crc field, then write to Serial
void send_packet(TelemetryPacket* pkt);

#endif // PACKET_H
