// mag.h — HMC5883L magnetometer driver (via GY-87)
// ==================================================
// Reads raw 3-axis magnetometer counts over I2C.
// On the GY-87, the HMC5883L is connected to the MPU-6050's auxiliary I2C
// bus in bypass mode. We enable bypass mode in imu_init() so the Mega can
// talk to it directly at address 0x1E.
//
// Wire: shares SDA/SCL with MPU-6050 (pins 20/21 on Mega)
// I2C address: 0x1E

#ifndef MAG_H
#define MAG_H

#include <Arduino.h>
#include <Wire.h>

#define MAG_I2C_ADDR    0x1E
#define MAG_REG_CONFIG_A  0x00
#define MAG_REG_CONFIG_B  0x01
#define MAG_REG_MODE      0x02
#define MAG_REG_DATA_X_H  0x03   // first data register

// ── result struct ──────────────────────────────────────────────────────────────
typedef struct {
    int16_t x, y, z;   // raw counts — no unit conversion (Python side handles it)
    bool    valid;
} MagReading;

// ── public API ─────────────────────────────────────────────────────────────────

// Call after imu_init() (bypass mode must be enabled first).
// Returns true on success.
bool mag_init();

// Read latest magnetometer values.
MagReading mag_read();

#endif // MAG_H
