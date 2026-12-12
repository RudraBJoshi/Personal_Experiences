// attitude.h - gyro-integrated attitude with accelerometer tilt correction (Mahony-style).
//
// Pure C++ (no Arduino dependencies) so it can be unit-tested on a PC.
//
// Why this exists: the MPU-6050 DMP quaternion is useless for this rig. The plate spins about
// a VERTICAL axis, which the accelerometer cannot observe, and the DMP's own accel handling
// (plus CalibrateAccel() assuming the board lies flat) fights the gyro, so its quaternion stops
// tracking after ~2 s of spin. Here the spin angle comes from the gyro; the accelerometer only
// corrects roll/pitch drift.
//
// Convention (matches core/mount.py and the host pipeline): Hamilton quaternion q = (w,x,y,z)
// rotating SENSOR-frame vectors into the WORLD frame (world +Z = up). The sensor-frame "up"
// direction is the third row of R(q):
//     up_s = [ 2(qx qz - qw qy),  2(qw qx + qy qz),  qw^2 - qx^2 - qy^2 + qz^2 ]
// Yaw about the world vertical is unobservable to the accelerometer, so the initial yaw is 0
// and it then follows the gyro (it drifts with the residual gyro bias, ~0.1 deg/s).

#ifndef ATTITUDE_H
#define ATTITUDE_H

#include <math.h>

typedef struct {
    float w, x, y, z;          // quaternion, sensor -> world
    float ix, iy, iz;          // accel-error integral (rad/s), estimates tilt-axis gyro bias
    bool  ready;
} Attitude;

static inline void att_reset(Attitude *a) {
    a->w = 1.0f; a->x = a->y = a->z = 0.0f;
    a->ix = a->iy = a->iz = 0.0f;
    a->ready = false;
}

// Initialise from one accelerometer sample (any units): the minimal rotation taking the
// measured "up" direction onto world +Z. Returns false if the sample is unusable.
static inline bool att_init_from_accel(Attitude *a, float ax, float ay, float az) {
    float n = sqrtf(ax * ax + ay * ay + az * az);
    if (n < 1e-6f) return false;
    ax /= n; ay /= n; az /= n;
    float w, x, y, z;
    if (az < -0.999999f) { w = 0.0f; x = 1.0f; y = 0.0f; z = 0.0f; }   // upside down: 180 deg about X
    else { w = 1.0f + az; x = ay; y = -ax; z = 0.0f; }                // [1 + a.z, a x z]
    float m = sqrtf(w * w + x * x + y * y + z * z);
    a->w = w / m; a->x = x / m; a->y = y / m; a->z = z / m;
    a->ix = a->iy = a->iz = 0.0f;
    a->ready = true;
    return true;
}

// One update. gx,gy,gz in rad/s (sensor frame); ax,ay,az any units (specific force);
// dt in seconds; kp (1/s) and ki (1/s^2) are the Mahony gains.
static inline void att_update(Attitude *a, float gx, float gy, float gz,
                              float ax, float ay, float az, float dt,
                              float kp, float ki) {
    float n = sqrtf(ax * ax + ay * ay + az * az);
    if (n > 1e-6f) {
        ax /= n; ay /= n; az /= n;
        // estimated "up" in the sensor frame
        float vx = 2.0f * (a->x * a->z - a->w * a->y);
        float vy = 2.0f * (a->w * a->x + a->y * a->z);
        float vz = a->w * a->w - a->x * a->x - a->y * a->y + a->z * a->z;
        // error = measured x estimated
        float ex = ay * vz - az * vy;
        float ey = az * vx - ax * vz;
        float ez = ax * vy - ay * vx;
        if (ki > 0.0f) {
            a->ix += ki * ex * dt; a->iy += ki * ey * dt; a->iz += ki * ez * dt;
            const float lim = 0.1f;                       // rad/s windup limit (~5.7 deg/s)
            a->ix = fminf(fmaxf(a->ix, -lim), lim);
            a->iy = fminf(fmaxf(a->iy, -lim), lim);
            a->iz = fminf(fmaxf(a->iz, -lim), lim);
        }
        gx += kp * ex + a->ix;
        gy += kp * ey + a->iy;
        gz += kp * ez + a->iz;
    }
    // q <- q (x) dq, dq = rotation of |g| dt about g/|g| (exact for constant rate over dt)
    float gm = sqrtf(gx * gx + gy * gy + gz * gz);
    float th = gm * dt;
    float s, c = cosf(0.5f * th);
    if (gm > 1e-9f) s = sinf(0.5f * th) / gm; else s = 0.5f * dt;
    float dw = c, dx = gx * s, dy = gy * s, dz = gz * s;
    float nw = a->w * dw - a->x * dx - a->y * dy - a->z * dz;
    float nx = a->w * dx + a->x * dw + a->y * dz - a->z * dy;
    float ny = a->w * dy - a->x * dz + a->y * dw + a->z * dx;
    float nz = a->w * dz + a->x * dy - a->y * dx + a->z * dw;
    float m = sqrtf(nw * nw + nx * nx + ny * ny + nz * nz);
    a->w = nw / m; a->x = nx / m; a->y = ny / m; a->z = nz / m;
}

#endif // ATTITUDE_H
