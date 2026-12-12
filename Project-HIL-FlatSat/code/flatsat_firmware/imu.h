// imu.h — MPU-6050 driver (via GY-87 board)
// ===========================================
// Wraps the I2Cdev / MPU6050 library to:
//   - Initialize the MPU-6050 DMP (Digital Motion Processor)
//   - Read quaternion output at 100 Hz
//   - Read raw gyroscope values (rad/s)
//
// I2C address: 0x68 (AD0 pin LOW, which is the GY-87 default)
//
// Wire connections (GY-87 → Arduino Mega):
//   VCC  → 5V
//   GND  → GND
//   SCL  → Pin 21 (SCL / I2C clock)
//   SDA  → Pin 20 (SDA / I2C data)
//   INT  → Pin 2  (interrupt, required for DMP FIFO ready signal)

#ifndef IMU_H
#define IMU_H

#include <Arduino.h>
#include <Wire.h>
#include "I2Cdev.h"
#include "MPU6050_6Axis_MotionApps20.h"

// ── interrupt pin ──────────────────────────────────────────────────────────────
#define IMU_INT_PIN  2          // must be an interrupt-capable pin on Mega

// ── gyro scale ────────────────────────────────────────────────────────────────
// MPU-6050 default full-scale: ±250 deg/s → 131 LSB/(deg/s)
// To convert raw → rad/s: raw / 131.0 * (PI / 180.0)
#define GYRO_SENSITIVITY  131.0f
#define DEG_TO_RAD        (PI / 180.0f)

// ── result struct ──────────────────────────────────────────────────────────────
typedef struct {
    float q_w, q_x, q_y, q_z;   // unit quaternion from DMP
    float gyro_x, gyro_y, gyro_z; // angular velocity in rad/s
    bool  valid;                  // false if FIFO overflow or DMP not ready
} ImuReading;

// ── public API ─────────────────────────────────────────────────────────────────

// Call once in setup(). Returns true on success.
// Blocks up to 3 seconds waiting for DMP calibration.
bool imu_init();

// Call in loop(). Returns the latest reading if DMP FIFO has data,
// or a reading with valid=false if no new data is available yet.
ImuReading imu_read();

// Latest raw accelerometer sample (the same getMotion6 burst that feeds the gyro / attitude, so
// no extra I2C traffic and it is in step with the quaternion).  Raw counts, sensor frame,
// +-2 g (16384 counts per g).  Returns false until the first sample has been read.
bool imu_get_accel(int16_t* ax, int16_t* ay, int16_t* az);

// Returns true if the DMP FIFO ready interrupt has fired.
// Checked inside imu_read() — exposed here for diagnostics.
bool imu_data_ready();

#endif // IMU_H
