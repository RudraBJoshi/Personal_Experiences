// i2c_scanner.ino — I2C bus scanner utility
// ===========================================
// Run this first to confirm your GY-87 is wired correctly.
// Expected output:
//   Found device at 0x68  ← MPU-6050
//   Found device at 0x1E  ← HMC5883L
//
// If you see 0x69 instead of 0x68, the AD0 pin is pulled HIGH.
// If you see nothing, check SDA/SCL wiring and 5V/GND.

#include <Wire.h>

void setup() {
    Wire.begin();
    Serial.begin(115200);
    while (!Serial) { ; }

    Serial.println(F("=== I2C Bus Scanner ==="));
    Serial.println(F("Scanning addresses 0x01 to 0x7F..."));
    Serial.println();

    uint8_t found = 0;
    for (uint8_t addr = 1; addr < 127; addr++) {
        Wire.beginTransmission(addr);
        uint8_t err = Wire.endTransmission();

        if (err == 0) {
            Serial.print(F("  Found device at 0x"));
            if (addr < 16) Serial.print(F("0"));
            Serial.print(addr, HEX);

            // Annotate known addresses
            if (addr == 0x68) Serial.print(F("  ← MPU-6050 (expected)"));
            if (addr == 0x69) Serial.print(F("  ← MPU-6050 (AD0=HIGH)"));
            if (addr == 0x1E) Serial.print(F("  ← HMC5883L (expected)"));
            if (addr == 0x77) Serial.print(F("  ← BMP180 (bonus)"));

            Serial.println();
            found++;
        }
    }

    Serial.println();
    if (found == 0) {
        Serial.println(F("No devices found. Check wiring:"));
        Serial.println(F("  SDA → Mega pin 20"));
        Serial.println(F("  SCL → Mega pin 21"));
        Serial.println(F("  VCC → 5V"));
        Serial.println(F("  GND → GND"));
    } else {
        Serial.print(found);
        Serial.println(F(" device(s) found."));

        bool mpu_ok = false, mag_ok = false;
        // re-scan just to set flags (tiny boards, fine to scan twice)
        for (uint8_t addr = 1; addr < 127; addr++) {
            Wire.beginTransmission(addr);
            if (Wire.endTransmission() == 0) {
                if (addr == 0x68 || addr == 0x69) mpu_ok = true;
                if (addr == 0x1E) mag_ok = true;
            }
        }
        Serial.println();
        Serial.print(F("MPU-6050 : "));
        Serial.println(mpu_ok ? F("OK") : F("NOT FOUND"));
        Serial.print(F("HMC5883L : "));
        Serial.println(mag_ok ? F("OK") : F("NOT FOUND"));

        if (mpu_ok && mag_ok) {
            Serial.println(F("\nAll expected sensors found. Ready to upload firmware."));
        } else {
            Serial.println(F("\nMissing sensors — check wiring before uploading firmware."));
        }
    }
}

void loop() {
    // Nothing — scanner runs once in setup()
}
