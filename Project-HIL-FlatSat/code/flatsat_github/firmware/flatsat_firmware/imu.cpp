// imu.cpp — MPU-6050 DMP driver implementation

#include "imu.h"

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

    // Factory calibration offsets (these will be replaced by your calibration run)
    // Run the IMU_Calibration sketch once to get your board's specific offsets
    _mpu.setXGyroOffset(0);
    _mpu.setYGyroOffset(0);
    _mpu.setZGyroOffset(0);
    _mpu.setXAccelOffset(0);
    _mpu.setYAccelOffset(0);
    _mpu.setZAccelOffset(0);

    if (_dmp_status != 0) {
        Serial.print(F("[IMU] ERROR: DMP init failed, code="));
        Serial.println(_dmp_status);
        return false;
    }

    // DMP loaded — enable it and attach interrupt
    _mpu.CalibrateAccel(6);
    _mpu.CalibrateGyro(6);
    _mpu.setDMPEnabled(true);

    attachInterrupt(digitalPinToInterrupt(IMU_INT_PIN), _imu_isr, RISING);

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

    // Convert gyro from raw LSB to rad/s
    result.gyro_x = (float)gyro_raw.x / GYRO_SENSITIVITY * DEG_TO_RAD;
    result.gyro_y = (float)gyro_raw.y / GYRO_SENSITIVITY * DEG_TO_RAD;
    result.gyro_z = (float)gyro_raw.z / GYRO_SENSITIVITY * DEG_TO_RAD;

    result.valid = true;
    return result;
}
