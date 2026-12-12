// flatsat_firmware.ino — FlatSat main firmware
// ==============================================
// Reads IMU + magnetometer at 100 Hz and streams TelemetryPackets
// wirelessly over Serial1 (HC-05 Bluetooth) at 9600 baud.
// Serial (USB) stays at 115200 for debug prints only — it is NOT
// the telemetry channel.
//
// Required libraries (install via Arduino Library Manager):
//   - I2Cdev          (jrowberg/i2cdevlib)
//   - MPU6050         (jrowberg/i2cdevlib → Arduino/MPU6050)
//
// Board: Arduino Mega 2560
// Upload speed: 115200 (USB upload speed — unrelated to telemetry baud)
//
// Pin connections (GY-87):
//   GY-87 VCC.in → 5V
//   GY-87 GND    → GND
//   GY-87 SCL    → Pin 21
//   GY-87 SDA    → Pin 20
//   GY-87 INTA   → Pin 2   (MPU-6050 DMP interrupt)
//
// Pin connections (HC-05):
//   HC-05 VCC  → 5V
//   HC-05 GND  → GND
//   HC-05 TXD  → Mega RX1 (pin 19)
//   HC-05 RXD  → Mega TX1 (pin 18)
//   Confirmed working: direct wire, no level shifting, 9600 baud.

#include <Wire.h>
#include "packet.h"
#include "imu.h"
#include "mag.h"

// ── timing ─────────────────────────────────────────────────────────────────────
static uint32_t _last_send_ms = 0;

// ── packet buffer ──────────────────────────────────────────────────────────────
static AccelPacket _accel_pkt = {0, 0, 0, 0, 0, 0};   // type B: magic, ts, ax, ay, az, crc
static uint8_t _slot = 0;                               // counts attitude packets sent

static TelemetryPacket _pkt = {0, 0, 1.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0, 0, 0, 0};
// Fields: magic, timestamp_ms, q_w, q_x, q_y, q_z, gyro_x, gyro_y, gyro_z,
//         mag_x, mag_y, mag_z, crc — q_w=1.0 gives identity quaternion as
// a sane default before the first valid IMU reading arrives.

// ── status LED ─────────────────────────────────────────────────────────────────
#define LED_PIN  13
// 2026-12-01 diagnostic: 1 = toggle the L LED on every packet sent (flickers while streaming,
// solid = not sending). Set to 0 to restore the old "solid = ready" meaning.
#ifndef HEARTBEAT_LED
#define HEARTBEAT_LED 1
#endif
static uint32_t _i2c_timeouts = 0;

// ── setup ─────────────────────────────────────────────────────────────────────
void setup() {
    pinMode(LED_PIN, OUTPUT);
    digitalWrite(LED_PIN, LOW);

    Serial.begin(USB_BAUD_RATE);
    while (!Serial) { ; }  // wait for USB serial on Leonardo/Mega

    Serial1.begin(HC05_BAUD_RATE);  // HC-05 telemetry link — confirmed 9600 baud

    Serial.println(F("=== FlatSat HIL Firmware ==="));
    Serial.print(F("Packet size: "));
    Serial.print(PACKET_SIZE);
    Serial.println(F(" bytes"));
    Serial.print(F("Accel packet: "));
    Serial.print(ACCEL_SIZE);
    Serial.print(F(" bytes, every "));
    Serial.print(ACCEL_EVERY_N);
    Serial.println(F(" slots"));
    Serial.print(F("Rate: "));
    Serial.print(PACKET_RATE_HZ);
    Serial.println(F(" Hz"));
    Serial.print(F("HC-05 telemetry link: Serial1 @ "));
    Serial.print(HC05_BAUD_RATE);
    Serial.println(F(" baud"));

    // Initialize IMU (MPU-6050 DMP)
    if (!imu_init()) {
        Serial.println(F("FATAL: IMU init failed. Halting."));
        while (true) {
            digitalWrite(LED_PIN, !digitalRead(LED_PIN));
            delay(200);
        }
    }

    // Initialize magnetometer (HMC5883L)
    // Must come after imu_init() — bypass mode enables direct I2C access
    if (!mag_init()) {
        Serial.println(F("FATAL: Magnetometer init failed. Halting."));
        while (true) {
            digitalWrite(LED_PIN, !digitalRead(LED_PIN));
            delay(500);
        }
    }

    digitalWrite(LED_PIN, HIGH);  // solid LED = ready
    Serial.println(F("Init complete — streaming packets..."));

    _last_send_ms = millis();
}

// ── loop ──────────────────────────────────────────────────────────────────────
void loop() {
#ifdef WIRE_HAS_TIMEOUT
    // Report I2C timeouts on the USB serial (first 20, then every 100th, so a storm cannot flood it)
    if (Wire.getWireTimeoutFlag()) {
        Wire.clearWireTimeoutFlag();
        _i2c_timeouts++;
        if (_i2c_timeouts <= 20 || (_i2c_timeouts % 100) == 0) {
            Serial.print(F("[I2C] timeout #"));
            Serial.println(_i2c_timeouts);
        }
    }
#endif
    // Read IMU EVERY loop iteration, as fast as possible — this is required
    // to drain the DMP's FIFO buffer promptly. The DMP produces data at its
    // own internal rate (much faster than our throttled send rate), so if
    // imu_read() is only called at PACKET_RATE_HZ, the FIFO overflows
    // between reads. Reading is cheap when no new data is ready (imu_read()
    // returns immediately with valid=false), so this is safe to call often.
    ImuReading imu = imu_read();
    if (imu.valid) {
        _pkt.q_w    = imu.q_w;
        _pkt.q_x    = imu.q_x;
        _pkt.q_y    = imu.q_y;
        _pkt.q_z    = imu.q_z;
        _pkt.gyro_x = imu.gyro_x;
        _pkt.gyro_y = imu.gyro_y;
        _pkt.gyro_z = imu.gyro_z;
    }
    // If not valid this iteration, _pkt retains its last known good values
    // (or the identity-quaternion defaults set at startup) — we don't
    // overwrite with zeros here since that would erase a still-valid
    // recent reading just because this particular loop iteration had
    // nothing new in the FIFO yet.

    // Magnetometer: read every iteration too (cheap I2C read, no FIFO
    // concern here, but keeping it in sync with IMU reads is simplest)
    MagReading mag = mag_read();
    if (mag.valid) {
        _pkt.mag_x = mag.x;
        _pkt.mag_y = mag.y;
        _pkt.mag_z = mag.z;
    }

    // Only SEND a packet at the throttled rate — this is what's actually
    // bandwidth-limited by the 9600 baud HC-05 link, not the sensor reads.
    uint32_t now = millis();
    if (now - _last_send_ms < PACKET_INTERVAL_MS) {
        return;
    }
    _last_send_ms = now;

    // Send packet (fills magic, timestamp, CRC, writes to Serial1)
    send_packet(&_pkt);
#if HEARTBEAT_LED
    digitalWrite(LED_PIN, !digitalRead(LED_PIN));
#endif

    // Every ACCEL_EVERY_N-th slot also send the short accelerometer packet right after it.
    // The attitude packets (and their rate) are unchanged.
    _slot++;
    if (_slot >= ACCEL_EVERY_N) {
        _slot = 0;
        int16_t ax, ay, az;                  // locals: no pointers into a packed struct
        if (imu_get_accel(&ax, &ay, &az)) {
            _accel_pkt.ax = ax; _accel_pkt.ay = ay; _accel_pkt.az = az;
            send_accel_packet(&_accel_pkt);
        }
    }
}