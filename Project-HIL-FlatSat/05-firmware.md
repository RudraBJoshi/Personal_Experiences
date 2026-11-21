# Firmware — Getting an Arduino and a Real IMU Talking

**Part 5 of a build log for GSDSEF 2027**

## From Python simulator to real C++

With the Python side fully built and tested against simulated data, the next step was writing firmware that would produce *identical* bytes to what the simulator had been faking all along — same 46-byte packet, same magic word, same CRC-32.

## The packet struct, byte for byte

The trickiest part of writing `packet.h` wasn't the logic — it was making sure the C struct's memory layout matched Python's `struct.unpack` format exactly:

```cpp
typedef struct __attribute__((packed)) {
    uint32_t magic;
    uint32_t timestamp_ms;
    float    q_w, q_x, q_y, q_z;
    float    gyro_x, gyro_y, gyro_z;
    int16_t  mag_x, mag_y, mag_z;
    uint32_t crc;
} TelemetryPacket;
```

The `__attribute__((packed))` is doing real work here — without it, the compiler is free to insert padding bytes between fields for alignment, which would silently break byte-for-byte compatibility with the Python parser. A compile-time `static_assert` checks `sizeof(TelemetryPacket) == 46` so any future accidental misalignment fails loudly at build time instead of silently corrupting every packet.

CRC-32 needed to match `zlib.crc32()`'s exact polynomial (`0xEDB88320`) too — an easy thing to get subtly wrong if you reach for a different CRC variant without checking.

## The sensor drivers

**IMU (`imu.cpp`)**: wraps the MPU-6050's DMP (Digital Motion Processor), which does onboard sensor fusion and hands back a ready-to-use quaternion via an interrupt-driven FIFO read, rather than doing raw accelerometer/gyro fusion in software.

**Magnetometer (`mag.cpp`)**: the HMC5883L on the GY-87 board sits behind the MPU-6050's auxiliary I2C bus in bypass mode, so it needs bypass mode enabled during IMU init before the Mega can talk to it directly at its own address.

## Two utility sketches, on purpose

Before ever flashing the main firmware, two small standalone sketches:

- **`i2c_scanner.ino`** — scans the I2C bus and reports which addresses respond. The whole point of running this first is catching wiring mistakes (wrong pins, bad connections) *before* trying to debug a much more complex sketch that assumes the sensors are already working.
- **`imu_calibration.ino`** — runs the MPU-6050's built-in calibration routine with the board flat and still, then prints the resulting gyro/accel offsets to paste into the main firmware. Skipping this step means the DMP drifts badly, since factory-default offsets are essentially meaningless for any individual chip.

This two-step gate — verify wiring, then calibrate, *then* run the real thing — turned out to matter a lot once actual hardware debugging started, which is a story for a later post.

## The stepper controller — a second, independent firmware

The motor side runs on a completely separate microcontroller (an Arduino Nano ESP32) sitting on the *stationary* base, since the FlatSat plate itself spins and can't stay wired to anything. Its firmware is much simpler — no sensors, just a serial command interface:

```
SPIN <deg_per_sec>   — start/update continuous spin
STOP                 — decelerate to a stop
STATUS               — report current state
```

using the AccelStepper library to drive an A4988 stepper driver. On paper, this looked like the easy half of the firmware — no DMP, no I2C bus, no CRC. It was, in practice, the source of by far the longest debugging saga of the entire project. That's its own post.

---
*Next: [The Parts Arrive, and So Do the First Surprises](./06-hardware-arrives.md)*
