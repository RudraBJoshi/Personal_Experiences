// Host test for attitude.h. Truth is generated with independent matrix math (Rodrigues).
#include <cstdio>
#include <cmath>
#include <cstdlib>
#include "attitude.h"

static const double PI_ = 3.14159265358979323846;
struct V { double x, y, z; };
static double rnd() { return (rand() / (double)RAND_MAX) * 2.0 - 1.0; }

// sensor->world rotation of truth at time t: Rz(w t) * R0, with sensor X = -Zworld, Y = -Xworld, Z = Yworld
static void truthR(double w, double t, double R[3][3]) {
    double R0[3][3] = {{0, -1, 0}, {0, 0, 1}, {-1, 0, 0}};   // columns: X->(0,0,-1), Y->(-1,0,0), Z->(0,1,0)
    double c = cos(w * t), s = sin(w * t);
    double Rz[3][3] = {{c, -s, 0}, {s, c, 0}, {0, 0, 1}};
    for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) {
        R[i][j] = 0; for (int k = 0; k < 3; k++) R[i][j] += Rz[i][k] * R0[k][j];
    }
}
// world-frame rotation about +Z since the initial attitude q0: rel = q (x) conj(q0)
static double spinAngle(const Attitude &a, const Attitude &a0) {
    double w = a0.w, x = -a0.x, y = -a0.y, z = -a0.z;                // conj(q0)
    double rw = a.w * w - a.x * x - a.y * y - a.z * z;
    double rz = a.w * z + a.x * y - a.y * x + a.z * w;
    return 2.0 * atan2(rz, rw);
}
static double tiltErrDeg(const Attitude &a, const double R[3][3]) {
    // up in sensor from truth = third row of R (world z <- sensor), compare to filter's up
    double tx = R[2][0], ty = R[2][1], tz = R[2][2];
    double vx = 2 * (a.x * a.z - a.w * a.y), vy = 2 * (a.w * a.x + a.y * a.z),
           vz = a.w * a.w - a.x * a.x - a.y * a.y + a.z * a.z;
    double d = tx * vx + ty * vy + tz * vz; if (d > 1) d = 1; if (d < -1) d = -1;
    return acos(d) * 180.0 / PI_;
}

static int fails = 0;
#define CHECK(cond, ...) do { if (!(cond)) { printf("  FAIL: "); printf(__VA_ARGS__); printf("\n"); fails++; } } while (0)

static void run(const char *name, double wdeg, double secs, double hz, double gyroBiasDeg[3],
                double gyroNoiseDeg, double accNoise, bool wrongInit, double maxTilt, double maxYawErrDeg) {
    srand(1);
    double w = wdeg * PI_ / 180.0, dt = 1.0 / hz;
    Attitude a; att_reset(&a);
    double R[3][3]; truthR(w, 0, R);
    // accel (specific force, "up") in sensor frame = R^T [0,0,1] = third row of R
    if (wrongInit) att_init_from_accel(&a, R[2][0] + 0.35, R[2][1] + 0.20, R[2][2]);   // ~20 deg wrong
    else att_init_from_accel(&a, R[2][0], R[2][1], R[2][2]);
    Attitude a0 = a; double yawPrev = 0, yawUnwrapped = 0, maxTiltSeen = 0, tiltAfter10 = 0;
    for (double t = dt; t <= secs + 1e-9; t += dt) {
        truthR(w, t, R);
        // body rates: R^T (0,0,w) = third row * w
        double gx = R[2][0] * w, gy = R[2][1] * w, gz = R[2][2] * w;
        gx += (gyroBiasDeg[0] + gyroNoiseDeg * rnd()) * PI_ / 180.0;
        gy += (gyroBiasDeg[1] + gyroNoiseDeg * rnd()) * PI_ / 180.0;
        gz += (gyroBiasDeg[2] + gyroNoiseDeg * rnd()) * PI_ / 180.0;
        att_update(&a, (float)gx, (float)gy, (float)gz,
                   (float)(R[2][0] + accNoise * rnd()), (float)(R[2][1] + accNoise * rnd()),
                   (float)(R[2][2] + accNoise * rnd()), (float)dt, 1.0f, 0.02f);
        double y = spinAngle(a, a0), d = y - yawPrev;
        while (d > PI_) d -= 2 * PI_; while (d < -PI_) d += 2 * PI_;
        yawUnwrapped += d; yawPrev = y;
        double te = tiltErrDeg(a, R);
        if (t > 10.0 && te > maxTiltSeen) maxTiltSeen = te;
        if (t >= 10.0 && t < 10.0 + dt) tiltAfter10 = te;
    }
    double yawTruthDeg = wdeg * secs, yawGotDeg = yawUnwrapped * 180.0 / PI_;
    printf("%-34s yaw %.2f vs %.2f deg (err %.2f), tilt err after 10 s: max %.2f deg\n",
           name, yawGotDeg, yawTruthDeg, yawGotDeg - yawTruthDeg, maxTiltSeen);
    CHECK(fabs(yawGotDeg - yawTruthDeg) < maxYawErrDeg, "%s: yaw error %.2f deg > %.2f", name, yawGotDeg - yawTruthDeg, maxYawErrDeg);
    CHECK(maxTiltSeen < maxTilt, "%s: tilt error %.2f deg > %.2f", name, maxTiltSeen, maxTilt);
    (void)tiltAfter10;
}

int main() {
    double zero[3] = {0, 0, 0};
    double tiltBias[3] = {0, 0.5, 0.5};        // 0.5 deg/s bias on the two TILT axes (sensor Y,Z)
    double spinBias[3] = {0.1, 0, 0};          // 0.1 deg/s on the spin axis (X) -> expected yaw drift
    printf("--- attitude.h host tests (100 Hz) ---\n");
    // clean 30 deg/s CCW spin for 60 s: yaw must track exactly (spin-axis direction is -X in the sensor)
    run("clean 30 deg/s spin, 60 s", 30, 60, 100, zero, 0, 0, false, 0.2, 0.3);
    run("reverse (-30 deg/s) spin", -30, 60, 100, zero, 0, 0, false, 0.2, 0.3);
    run("noisy gyro+accel", 30, 60, 100, zero, 0.15, 0.02, false, 1.0, 1.0);
    run("20 deg wrong initial tilt", 30, 60, 100, zero, 0.05, 0.01, true, 1.0, 12.0);
    run("0.5 deg/s bias on tilt axes", 30, 60, 100, tiltBias, 0.05, 0.01, false, 2.0, 1.5);
    // spin-axis gyro bias cannot be observed: yaw drifts by bias*t (informational, documents the limit)
    run("0.1 deg/s bias on spin axis", 30, 60, 100, spinBias, 0.05, 0.01, false, 1.0, 7.0);
    // 50 Hz and 200 Hz robustness
    run("50 Hz update rate", 30, 60, 50, zero, 0.05, 0.01, false, 1.0, 0.5);
    run("200 Hz update rate", 30, 60, 200, zero, 0.05, 0.01, false, 1.0, 0.5);
    printf(fails ? "\n%d FAILED\n" : "\nALL PASSED\n", fails);
    return fails ? 1 : 0;
}
