#include "Arduino.h"
#include "Wire.h"
#include "MPU6050_6Axis_MotionApps20.h"
#include "../imu.h"
#include <cmath>
isr_t g_isr = 0; uint32_t g_micros = 0; SerialStub Serial; WireStub Wire;
double MPU6050::t_s = 0, MPU6050::rate_dps = 30; int MPU6050::fifo_calls = 0; bool MPU6050::accel_cal_called = false;
int main() {
    if (!imu_init()) { printf("FAIL: imu_init\n"); return 1; }
    if (MPU6050::accel_cal_called) { printf("FAIL: CalibrateAccel still called\n"); return 1; }
    // loop at ~100 Hz sensor interrupt rate for 60 s of simulated time
    ImuReading r{}; double spin = 0, lastZ = 0; bool have0 = false; double q0[4] = {1, 0, 0, 0};
    int n = 0; double gx_sum = 0;
    for (int i = 0; i < 6000; i++) {
        g_micros += 10000; if (g_isr) g_isr();
        r = imu_read();
        if (!r.valid) continue;
        n++; gx_sum += r.gyro_x;
        if (!have0) { q0[0] = r.q_w; q0[1] = r.q_x; q0[2] = r.q_y; q0[3] = r.q_z; have0 = true; }
        // relative world rotation q (x) conj(q0), angle about z
        double w = q0[0], x = -q0[1], y = -q0[2], z = -q0[3];
        double rz = r.q_w * z + r.q_x * y - r.q_y * x + r.q_z * w, rw = r.q_w * w - r.q_x * x - r.q_y * y - r.q_z * z;
        double ang = 2 * atan2(rz, rw), d = ang - lastZ;
        while (d > M_PI) d -= 2 * M_PI; while (d < -M_PI) d += 2 * M_PI;
        spin += d; lastZ = ang;
    }
    double gx_dps = gx_sum / n * 180.0 / M_PI;
    printf("valid reads: %d, mean gyro x: %.2f deg/s (expect -30), integrated spin: %.1f deg (expect 1800 for 60 s)\n",
           n, gx_dps, spin * 180.0 / M_PI);
    bool ok = fabs(gx_dps + 30.0) < 0.1 && fabs(spin * 180.0 / M_PI - 1800.0) < 5.0;
    printf(ok ? "PASS\n" : "FAIL\n"); return ok ? 0 : 1;
}
