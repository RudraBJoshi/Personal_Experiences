// mag.cpp — HMC5883L magnetometer driver implementation

#include "mag.h"

// ── mag_init ───────────────────────────────────────────────────────────────────
bool mag_init() {
    // Config A: 8 samples averaged, 75 Hz output rate, normal measurement
    Wire.beginTransmission(MAG_I2C_ADDR);
    Wire.write(MAG_REG_CONFIG_A);
    Wire.write(0x78);  // 0b01111000 — 8 avg, 75 Hz, normal
    if (Wire.endTransmission() != 0) {
        Serial.println(F("[MAG] ERROR: Config A write failed — is bypass mode enabled?"));
        return false;
    }

    // Config B: gain = ±1.3 Ga (default, suitable for Earth's field)
    Wire.beginTransmission(MAG_I2C_ADDR);
    Wire.write(MAG_REG_CONFIG_B);
    Wire.write(0x20);  // gain = 1090 LSB/Gauss
    Wire.endTransmission();

    // Mode: continuous measurement
    Wire.beginTransmission(MAG_I2C_ADDR);
    Wire.write(MAG_REG_MODE);
    Wire.write(0x00);  // continuous measurement mode
    Wire.endTransmission();

    Serial.println(F("[MAG] HMC5883L initialized (continuous, 75 Hz, ±1.3 Ga)"));
    return true;
}

// ── mag_read ───────────────────────────────────────────────────────────────────
MagReading mag_read() {
    MagReading result = {0, 0, 0, false};

    // Request 6 bytes starting from DATA_X_H
    Wire.beginTransmission(MAG_I2C_ADDR);
    Wire.write(MAG_REG_DATA_X_H);
    if (Wire.endTransmission(false) != 0) {
        return result;
    }

    Wire.requestFrom((uint8_t)MAG_I2C_ADDR, (uint8_t)6);
    if (Wire.available() < 6) {
        return result;
    }

    // HMC5883L data order: X_H, X_L, Z_H, Z_L, Y_H, Y_L  (note: Z before Y)
    int16_t raw_x = (Wire.read() << 8) | Wire.read();
    int16_t raw_z = (Wire.read() << 8) | Wire.read();
    int16_t raw_y = (Wire.read() << 8) | Wire.read();

    // Overflow check (±2048 indicates sensor saturation)
    if (raw_x == -4096 || raw_y == -4096 || raw_z == -4096) {
        Serial.println(F("[MAG] WARN: sensor overflow"));
        return result;
    }

    result.x     = raw_x;
    result.y     = raw_y;
    result.z     = raw_z;
    result.valid = true;
    return result;
}
