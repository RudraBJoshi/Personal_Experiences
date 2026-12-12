// flatsat_firmware.ino — FlatSat main firmware
// ==============================================
// Reads IMU + magnetometer at 100 Hz and streams TelemetryPackets
// over UART (USB serial) at 115200 baud.
//
// Required libraries (install via Arduino Library Manager):
//   - I2Cdev          (jrowberg/i2cdevlib)
//   - MPU6050         (jrowberg/i2cdevlib → Arduino/MPU6050)
//
// Board: Arduino Mega 2560
// Upload speed: 115200
//
// Pin connections (GY-87):
//   GY-87 VCC  → 5V
//   GY-87 GND  → GND
//   GY-87 SCL  → Pin 21
//   GY-87 SDA  → Pin 20
//   GY-87 INT  → Pin 2   (MPU-6050 DMP interrupt)

#include <Wire.h>
#include "packet.h"
#include "imu.h"
#include "mag.h"

// ── timing ─────────────────────────────────────────────────────────────────────
static uint32_t _last_send_ms = 0;

// ── packet buffer ──────────────────────────────────────────────────────────────
static TelemetryPacket _pkt;

// ── status LED ─────────────────────────────────────────────────────────────────
#define LED_PIN  13

// ── setup ─────────────────────────────────────────────────────────────────────
void setup() {
    pinMode(LED_PIN, OUTPUT);
    digitalWrite(LED_PIN, LOW);

    Serial.begin(BAUD_RATE);
    while (!Serial) { ; }  // wait for USB serial on Leonardo/Mega

    Serial.println(F("=== FlatSat HIL Firmware ==="));
    Serial.print(F("Packet size: "));
    Serial.print(PACKET_SIZE);
    Serial.println(F(" bytes"));
    Serial.print(F("Rate: "));
    Serial.print(PACKET_RATE_HZ);
    Serial.println(F(" Hz"));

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
    uint32_t now = millis();

    // Enforce 100 Hz send rate
    if (now - _last_send_ms < PACKET_INTERVAL_MS) {
        return;
    }
    _last_send_ms = now;

    // Read IMU
    ImuReading imu = imu_read();
    if (!imu.valid) {
        // DMP not ready yet — send zeros with valid timestamp so Python
        // side can detect the gap via dropout detection
        _pkt.q_w    = 1.0f;
        _pkt.q_x    = 0.0f;
        _pkt.q_y    = 0.0f;
        _pkt.q_z    = 0.0f;
        _pkt.gyro_x = 0.0f;
        _pkt.gyro_y = 0.0f;
        _pkt.gyro_z = 0.0f;
    } else {
        _pkt.q_w    = imu.q_w;
        _pkt.q_x    = imu.q_x;
        _pkt.q_y    = imu.q_y;
        _pkt.q_z    = imu.q_z;
        _pkt.gyro_x = imu.gyro_x;
        _pkt.gyro_y = imu.gyro_y;
        _pkt.gyro_z = imu.gyro_z;
    }

    // Read magnetometer
    MagReading mag = mag_read();
    _pkt.mag_x = mag.valid ? mag.x : 0;
    _pkt.mag_y = mag.valid ? mag.y : 0;
    _pkt.mag_z = mag.valid ? mag.z : 0;

    // Send packet (fills magic, timestamp, CRC, writes to Serial)
    send_packet(&_pkt);
}
