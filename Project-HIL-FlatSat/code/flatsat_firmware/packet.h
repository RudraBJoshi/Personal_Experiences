// packet.h — FlatSat telemetry packet definition
// ================================================
// Defines the binary packet format streamed over Serial1 (HC-05
// Bluetooth) at 9600 baud. Serial (USB) stays at 115200 for debug
// prints only. Must stay in sync with core/packet.py on the Python side.
//
// Packet layout (46 bytes total):
//   [0:4]   magic      : uint32  = 0xDEADBEEF
//   [4:8]   timestamp  : uint32  milliseconds since boot
//   [8:24]  quaternion : float   w, x, y, z
//   [24:36] gyro       : float   wx, wy, wz  (rad/s)
//   [36:42] mag        : int16   mx, my, mz  (raw counts)
//   [42:46] crc        : uint32  CRC-32 over bytes [0:42]
//
// Second packet type (type B, accelerometer), sent after every ACCEL_EVERY_N-th type-A packet:
//   [0:4]   magic      : uint32  = 0xACCE1B01
//   [4:8]   timestamp  : uint32  milliseconds since boot (same clock as type A)
//   [8:14]  accel      : int16   ax, ay, az  (raw MPU-6050 counts, sensor frame, +-2 g: 16384/g)
//   [14:18] crc        : uint32  CRC-32 over bytes [0:14]

#ifndef PACKET_H
#define PACKET_H

#include <Arduino.h>

// ── magic sync word ────────────────────────────────────────────────────────────
#define PACKET_MAGIC     0xDEADBEEF
#define PACKET_SIZE      46         // total bytes per packet
#define USB_BAUD_RATE    115200     // Serial (USB) — debug prints only
#define HC05_BAUD_RATE   9600       // Serial1 (HC-05) — confirmed working rate,
                                     // telemetry packets stream over this
#define PACKET_RATE_HZ   15         // packets per second — capped to fit
                                     // within 9600 baud bandwidth.
                                     // 9600 baud / 10 bits-per-byte = 960 B/s max
                                     // 960 B/s / 46 B-per-packet ≈ 20 Hz ceiling
                                     // 15 Hz leaves safety margin below that.
#define PACKET_INTERVAL_MS (1000 / PACKET_RATE_HZ)  // 66 ms

// ── type B: accelerometer packet ───────────────────────────────────────────────
#define ACCEL_MAGIC      0xACCE1B01
#define ACCEL_SIZE       18         // total bytes per accel packet
#define ACCEL_EVERY_N    4          // one accel packet per 4 attitude packets (~3.7 Hz)
                                     // load: 15 Hz * (46 + 18/4) = ~760 B/s of 960 B/s.
                                     // 1:1 alternation (15 Hz * 64 B = 960 B/s) would saturate the link.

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

typedef struct __attribute__((packed)) {
    uint32_t magic;        // 0xACCE1B01
    uint32_t timestamp_ms; // millis() since boot
    int16_t  ax;           // raw MPU-6050 accelerometer counts
    int16_t  ay;
    int16_t  az;
    uint32_t crc;          // CRC-32 over all preceding bytes
} AccelPacket;

static_assert(sizeof(AccelPacket) == ACCEL_SIZE,
    "AccelPacket size mismatch — check padding / alignment");

// ── CRC-32 ─────────────────────────────────────────────────────────────────────
// Standard CRC-32 matching Python's zlib.crc32()
uint32_t crc32(const uint8_t* data, size_t length);

// ── helpers ────────────────────────────────────────────────────────────────────
// Fill magic + timestamp, compute and set crc field, then write to Serial
void send_packet(TelemetryPacket* pkt);

// Fill magic + timestamp + CRC and write the 18-byte accel packet to Serial1
void send_accel_packet(AccelPacket* pkt);

#endif // PACKET_H
