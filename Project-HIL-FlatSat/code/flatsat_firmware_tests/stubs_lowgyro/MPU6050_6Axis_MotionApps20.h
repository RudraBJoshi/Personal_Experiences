#pragma once
#include <stdint.h>
struct Quaternion { float w, x, y, z; };
struct VectorInt16 { int16_t x, y, z; };
struct VectorFloat { float x, y, z; };
// Fake MPU: drives a simulated 30 deg/s CCW spin about world Z; sensor X = -Zworld.
struct MPU6050 {
    static double t_s; static double rate_dps; static int fifo_calls; static bool accel_cal_called;
    void initialize() {} bool testConnection() { return true; } uint8_t dmpInitialize() { return 0; }
    void setXGyroOffset(int) {} void setYGyroOffset(int) {} void setZGyroOffset(int) {}
    void setXAccelOffset(int) {} void setYAccelOffset(int) {} void setZAccelOffset(int) {}
    void CalibrateAccel(uint8_t) { accel_cal_called = true; } void CalibrateGyro(uint8_t) {}
    void setDMPEnabled(bool) {} void setI2CMasterModeEnabled(bool) {} void setI2CBypassEnabled(bool) {}
    uint16_t dmpGetFIFOPacketSize() { return 42; } uint16_t getFIFOCount() { return 42; }
    void resetFIFO() {} void getFIFOBytes(uint8_t *b, uint16_t n) { for (uint16_t i = 0; i < n; i++) b[i] = 0; fifo_calls++; }
    uint8_t dmpGetQuaternion(Quaternion *q, const uint8_t *) { q->w = 1; q->x = q->y = q->z = 0; return 0; }
    uint8_t dmpGetGravity(VectorFloat *g, Quaternion *) { g->x = 0; g->y = 0; g->z = 1; return 0; }
    uint8_t dmpGetGyro(VectorInt16 *v, const uint8_t *) { v->x = v->y = v->z = 0; return 0; }
    uint8_t getFullScaleGyroRange() { return 3; }   // +/-2000 deg/s, 16.4 LSB per deg/s
    void getMotion6(int16_t *ax, int16_t *ay, int16_t *az, int16_t *gx, int16_t *gy, int16_t *gz) {
        // body rates for CCW spin about world up: (-w, 0, 0); up vector in sensor = (-1, 0, 0)
        *gx = (int16_t)(-rate_dps * 0.985 * 16.4 - 0.5); *gy = 0; *gz = 0;
#ifdef POISONED_ACCEL
        *ax = (int16_t)(-0.057 * 16384); *ay = (int16_t)(-0.27 * 16384); *az = (int16_t)(0.961 * 16384);  // real hardware
#else
        *ax = -16384; *ay = 0; *az = 0;
#endif
    }
};
