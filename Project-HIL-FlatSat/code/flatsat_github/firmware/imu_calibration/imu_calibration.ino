// imu_calibration.ino — MPU-6050 calibration utility
// ====================================================
// Run this ONCE with the FlatSat board lying flat and still.
// Copy the printed offsets into imu.cpp → imu_init().
//
// Takes ~60 seconds. Serial output will show converging values.
// When it prints "Calibration complete", copy the 6 offset lines.

#include <Wire.h>
#include "I2Cdev.h"
#include "MPU6050_6Axis_MotionApps20.h"

MPU6050 mpu;

void setup() {
    Wire.begin();
    Wire.setClock(400000);
    Serial.begin(115200);
    while (!Serial) { ; }

    Serial.println(F("=== MPU-6050 Calibration ==="));
    Serial.println(F("Keep the board flat and still. This takes ~60 seconds."));
    Serial.println();

    mpu.initialize();
    if (!mpu.testConnection()) {
        Serial.println(F("ERROR: MPU-6050 not found. Check wiring."));
        while (true) { ; }
    }

    // Reset all offsets to zero
    mpu.setXAccelOffset(0); mpu.setYAccelOffset(0); mpu.setZAccelOffset(0);
    mpu.setXGyroOffset(0);  mpu.setYGyroOffset(0);  mpu.setZGyroOffset(0);

    Serial.println(F("Running calibration..."));
    mpu.CalibrateAccel(6);
    mpu.CalibrateGyro(6);

    Serial.println(F("\n=== Calibration complete! Copy these into imu.cpp: ===\n"));
    Serial.print(F("  _mpu.setXGyroOffset("));  Serial.print(mpu.getXGyroOffset());  Serial.println(F(");"));
    Serial.print(F("  _mpu.setYGyroOffset("));  Serial.print(mpu.getYGyroOffset());  Serial.println(F(");"));
    Serial.print(F("  _mpu.setZGyroOffset("));  Serial.print(mpu.getZGyroOffset());  Serial.println(F(");"));
    Serial.print(F("  _mpu.setXAccelOffset(")); Serial.print(mpu.getXAccelOffset()); Serial.println(F(");"));
    Serial.print(F("  _mpu.setYAccelOffset(")); Serial.print(mpu.getYAccelOffset()); Serial.println(F(");"));
    Serial.print(F("  _mpu.setZAccelOffset(")); Serial.print(mpu.getZAccelOffset()); Serial.println(F(");"));

    Serial.println(F("\nVerification — mean readings after calibration (should be ~0,0,0,0,0,16384):"));
    mpu.PrintActiveOffsets();
}

void loop() { }
