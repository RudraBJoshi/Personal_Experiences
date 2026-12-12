// imu.cpp — MPU-6050 DMP driver implementation

#include "imu.h"
#include "attitude.h"

// 1 = read raw gyro registers (bypasses DMP bias handling); 0 = use the DMP packet gyro.
#ifndef USE_RAW_GYRO
#define USE_RAW_GYRO 1
#endif

// 1 = report the quaternion from attitude.h (raw gyro integrated + accel tilt correction).
// 0 = report the DMP quaternion. The DMP quaternion stops tracking a steady spin about the
// vertical (its accel handling fights the gyro), so 1 is required for this rig.
#ifndef USE_GYRO_QUATERNION
#define USE_GYRO_QUATERNION 1
#endif
// Accel tilt-correction gains. DEFAULT 0 = pure gyro integration. The stored accel offsets in
// imu_init() were measured with the board in the wrong orientation and make the accelerometer
// report a fixed "Z is up" while the sensor really spins about its X axis; with KP > 0 that
// false gravity fights the gyro (measured on hardware: quaternion stalled at ~2 deg/s while the
// plate turned at 30). Only raise these after the accel has been recalibrated IN THE REAL MOUNTING
// (plate level and still, gravity along the spin axis).
#ifndef ATT_KP
#define ATT_KP  0.0f      // accel tilt-correction gain (1/s)
#endif
#ifndef ATT_KI
#define ATT_KI  0.0f      // tilt-axis gyro-bias integral gain (1/s^2)
#endif

// Gyro sensitivity calibration (this unit). spin_truth.py: the stepper made exactly 10.00 turns
// (confirmed by eye and by video), the integrated gyro saw 9.87 turns at 30 deg/s and 9.83 at
// 60 deg/s -> the gyro reads ~1.5% low (inside the datasheet's +/-3% tolerance). Speed-independent,
// so it is a scale error: multiply by 1/0.985. Applied BEFORE the attitude update, so the
// reported gyro and the integrated quaternion are both corrected. Re-measure with spin_truth.py.
// 2026-12-01: NEW GY-87 (MPU-6050 replaced). With 1.015 applied, spin_truth.py gave 10.15 turns for 10.00
// commanded (ratio 1.015), so this chip needs no correction: set to 1.000. The 1.015 above was the old chip.
#ifndef GYRO_SCALE_CAL
#define GYRO_SCALE_CAL 1.000f
#endif

// 1 = zero the three hardware accelerometer offsets in imu_init().  DEFAULT 0 = unchanged
// behaviour.  The stored offsets were measured with the board in the wrong orientation (see the
// ATT_KP note above), so the accel counts sent in the type-B packet carry a leftover bias; try 1
// with the plate still and check |a| is about 16384 counts (1 g) before trusting accel data.
#ifndef ACCEL_ZERO_OFFSETS
#define ACCEL_ZERO_OFFSETS 1   // measured 2026-11-18: with the stored offsets |a| = 2.03 g at rest (Z +1.95 g)
#endif

static Attitude _att;
static uint32_t _att_last_us = 0;

// latest raw accelerometer sample (type-B packet source)
static int16_t _last_ax = 0, _last_ay = 0, _last_az = 0;
static bool    _have_accel = false;

// ── module-level state ─────────────────────────────────────────────────────────
static MPU6050  _mpu;
static bool     _dmp_ready   = false;
static uint8_t  _dmp_status;
static uint16_t _packet_size;      // DMP packet size (42 bytes typically)
static volatile bool _imu_isr_flag = false;

// ── interrupt service routine ──────────────────────────────────────────────────
static void _imu_isr() {
    _imu_isr_flag = true;
}

// ── imu_init ──────────────────────────────────────────────────────────────────
bool imu_init() {
    Wire.begin();
    Wire.setClock(400000);  // 400 kHz fast mode
#ifdef WIRE_HAS_TIMEOUT
    // 2026-12-01: the AVR Wire library has no timeout by default, so one I2C glitch can freeze the
    // whole loop until reset (telemetry stops, L LED stays solid). With this, a stuck transfer gives
    // up after 25 ms, the TWI hardware is reset, and the read just fails. Needs Arduino AVR core 1.8.3+.
    Wire.setWireTimeout(25000, true);
#endif

    Serial.println(F("[IMU] Initializing MPU-6050..."));
    _mpu.initialize();
    pinMode(IMU_INT_PIN, INPUT);

    if (!_mpu.testConnection()) {
        Serial.println(F("[IMU] ERROR: MPU-6050 connection failed — check wiring"));
        return false;
    }
    Serial.println(F("[IMU] MPU-6050 connection OK"));

    // Load and configure DMP
    Serial.println(F("[IMU] Loading DMP firmware..."));
    _dmp_status = _mpu.dmpInitialize();

    // Calibration offsets — from imu_calibration.ino run on this board
    _mpu.setXGyroOffset(87);
    _mpu.setYGyroOffset(34);
    _mpu.setZGyroOffset(-17);
    _mpu.setXAccelOffset(-1742);
    _mpu.setYAccelOffset(-3162);
    _mpu.setZAccelOffset(5344);
#if ACCEL_ZERO_OFFSETS
    _mpu.setXAccelOffset(0);
    _mpu.setYAccelOffset(0);
    _mpu.setZAccelOffset(0);
#endif

    if (_dmp_status != 0) {
        Serial.print(F("[IMU] ERROR: DMP init failed, code="));
        Serial.println(_dmp_status);
        return false;
    }

    // DMP loaded — enable it and attach interrupt
    // NOTE: CalibrateAccel() is deliberately NOT called. It assumes the board is lying flat
    // (it forces the Z axis to read +1 g), but this IMU stands upright on a bracket, so it
    // would bake a false 1 g offset into the accelerometer and break gravity tracking.
    // The offsets set above (measured bias values) are orientation-independent and stay.
    _mpu.CalibrateGyro(6);
    _mpu.setDMPEnabled(true);

    // Enable I2C bypass mode — required so the Mega can talk directly to
    // the HMC5883L magnetometer (0x1E) sitting on the MPU-6050's auxiliary
    // I2C bus. Without this, mag_init() fails with "Config A write failed"
    // because the magnetometer is unreachable from the main I2C bus at all.
    //
    // IMPORTANT: I2C_MST_EN must be disabled FIRST. Per the MPU-6050
    // register map, if the internal I2C master mode is still active,
    // I2C_BYPASS_EN has no effect regardless of its own value — this is
    // a well-documented gotcha with this exact chip/library combination.
    _mpu.setI2CMasterModeEnabled(false);
    _mpu.setI2CBypassEnabled(true);

    attachInterrupt(digitalPinToInterrupt(IMU_INT_PIN), _imu_isr, RISING);

    att_reset(&_att);
    _packet_size = _mpu.dmpGetFIFOPacketSize();
    _dmp_ready   = true;

    Serial.print(F("[IMU] DMP ready. Packet size="));
    Serial.println(_packet_size);
    return true;
}

// ── imu_data_ready ────────────────────────────────────────────────────────────
bool imu_data_ready() {
    return _imu_isr_flag;
}

// ── imu_get_accel ─────────────────────────────────────────────────────────────
bool imu_get_accel(int16_t* ax, int16_t* ay, int16_t* az) {
    if (!_have_accel) return false;
    *ax = _last_ax; *ay = _last_ay; *az = _last_az;
    return true;
}

// ── imu_read ──────────────────────────────────────────────────────────────────
ImuReading imu_read() {
    ImuReading result = {0, 0, 0, 1, 0, 0, 0, false};  // identity quaternion default

    if (!_dmp_ready || !_imu_isr_flag) {
        return result;
    }
    _imu_isr_flag = false;

    // Check FIFO count
    uint16_t fifo_count = _mpu.getFIFOCount();
    if (fifo_count == 1024) {
        // FIFO overflow — reset and skip this reading
        _mpu.resetFIFO();
        Serial.println(F("[IMU] WARN: FIFO overflow, resetting"));
        return result;
    }

    if (fifo_count < _packet_size) {
        return result;  // not enough data yet
    }

    // Read one DMP packet
    uint8_t fifo_buf[64];
    _mpu.getFIFOBytes(fifo_buf, _packet_size);

    // Parse quaternion (DMP gives us int16 fixed-point, scale by 1/16384)
    Quaternion q;
    VectorInt16 gyro_raw;
    VectorFloat gravity;

    _mpu.dmpGetQuaternion(&q, fifo_buf);
    _mpu.dmpGetGravity(&gravity, &q);
    _mpu.dmpGetGyro(&gyro_raw, fifo_buf);

    result.q_w = q.w;
    result.q_x = q.x;
    result.q_y = q.y;
    result.q_z = q.z;

    // Gyro scale: dmpInitialize() sets the MPU-6050 to +/-2000 deg/s (16.4 LSB per deg/s),
    // NOT the +/-250 deg/s (131 LSB) that GYRO_SENSITIVITY assumes. Read the live range
    // so the scale is always right (this was an 8x error).
    static const float _FS_LSB[4] = {131.0f, 65.5f, 32.8f, 16.4f};
    const float lsb = _FS_LSB[_mpu.getFullScaleGyroRange() & 3];

#if USE_RAW_GYRO || USE_GYRO_QUATERNION
    // One burst read of raw accel + gyro. Raw gyro bypasses the DMP's own gyro processing;
    // raw accel feeds the tilt correction. Hardware offsets still apply.
    int16_t rax, ray, raz, rgx, rgy, rgz;
    _mpu.getMotion6(&rax, &ray, &raz, &rgx, &rgy, &rgz);
    _last_ax = rax; _last_ay = ray; _last_az = raz; _have_accel = true;
#endif
#if USE_RAW_GYRO
    gyro_raw.x = rgx; gyro_raw.y = rgy; gyro_raw.z = rgz;
#endif

    result.gyro_x = (float)gyro_raw.x / lsb * DEG_TO_RAD * GYRO_SCALE_CAL;
    result.gyro_y = (float)gyro_raw.y / lsb * DEG_TO_RAD * GYRO_SCALE_CAL;
    result.gyro_z = (float)gyro_raw.z / lsb * DEG_TO_RAD * GYRO_SCALE_CAL;

#if USE_GYRO_QUATERNION
    {
        const uint32_t now_us = micros();
        if (!_att.ready) {
            // first sample: take roll/pitch from gravity, yaw starts at 0
            if (att_init_from_accel(&_att, (float)rax, (float)ray, (float)raz)) {
                _att_last_us = now_us;
            }
        } else {
            float dt = (now_us - _att_last_us) * 1e-6f;
            _att_last_us = now_us;
            if (dt < 0.0005f) dt = 0.0005f;
            if (dt > 0.05f)   dt = 0.05f;      // guard against a stalled loop / micros() wrap
            att_update(&_att, result.gyro_x, result.gyro_y, result.gyro_z,
                       (float)rax, (float)ray, (float)raz, dt, ATT_KP, ATT_KI);
        }
        result.q_w = _att.w;
        result.q_x = _att.x;
        result.q_y = _att.y;
        result.q_z = _att.z;
    }
#endif

    result.valid = true;
    return result;
}