# FlatSat HIL Digital Twin
### Hardware-in-the-Loop Satellite Cybersecurity Testbed
**GSDSEF 2027 — Rudra**

---

## Overview

A low-cost Hardware-in-the-Loop (HIL) cybersecurity testbed for detecting spoofed satellite attitude telemetry. A physical FlatSat — a flat, spinning aluminum baseplate carrying an Arduino Mega 2560, GY-87 IMU, and HC-05 Bluetooth radio — streams real attitude data to a Python ground station. A physics-based digital twin continuously predicts what the telemetry should look like, and any statistically significant mismatch triggers an intrusion alert.

**Motivating scenario:** a satellite streams attitude telemetry to a ground station. An attacker intercepts and spoofs that stream. A physics-based digital twin detects the intrusion in real time — catching attacks that bypass conventional threshold-based detection.

---

## Project Structure

```
flatsat/
├── core/                        # Python pipeline
│   ├── packet.py                # Binary telemetry packet schema (46 bytes)
│   ├── serial_bridge.py         # Serial/Bluetooth bridge + simulator interface
│   ├── attack_injector.py       # Freeze, drift, replay attack injection
│   ├── physics.py               # Euler equations + RK4 + quaternion kinematics
│   ├── ekf.py                   # Extended Kalman Filter (gyro + magnetometer)
│   ├── detector.py              # CUSUM + Isolation Forest anomaly detection
│   └── motor_controller.py      # Stepper motor serial interface
│
├── testing_protocols/           # Simulation + tests
│   ├── simulator.py             # Software sensor simulator (4 motion profiles)
│   ├── experiment.py            # 30-trial experiment harness + ROC curves
│   ├── test_bridge.py           # Serial bridge tests (9 tests)
│   ├── test_physics.py          # Physics engine tests (7 tests)
│   └── test_detector.py         # Anomaly detector tests (7 tests)
│
├── server/                      # Ground station
│   ├── app.py                   # Flask-SocketIO WebSocket backend
│   └── static/index.html        # Live telemetry dashboard
│
├── firmware/                    # Arduino C++
│   ├── flatsat_firmware/        # Main FlatSat sketch (Mega 2560)
│   │   ├── flatsat_firmware.ino
│   │   ├── packet.h / packet.cpp
│   │   ├── imu.h / imu.cpp      # MPU-6050 DMP driver
│   │   └── mag.h / mag.cpp      # HMC5883L magnetometer driver
│   ├── stepper_controller/      # Motor controller sketch (Nano ESP32)
│   │   └── stepper_controller.ino
│   ├── i2c_scanner/             # Utility: verify sensor addresses
│   │   └── i2c_scanner.ino
│   └── imu_calibration/         # Utility: get gyro/accel offsets
│       └── imu_calibration.ino
│
├── main.py                      # Entry point — wires full pipeline
└── requirements.txt
```

---

## Hardware

| Component | Purpose | Cost |
|-----------|---------|------|
| Arduino Mega 2560 | Main MCU — sensor loop, telemetry, UART | ~$18 |
| GY-87 (MPU-6050 + HMC5883L) | IMU + magnetometer | ~$7 |
| HC-05 Bluetooth | Wireless telemetry from spinning platform | ~$10 |
| NEMA 17 + A4988 | Spins the FlatSat at controlled rate | ~$20 |
| Arduino Nano ESP32 | Stationary motor controller | ~$20 |
| 15000mAh power bank | Powers spinning platform wirelessly | — |
| Aluminum baseplate 20×15cm | FlatSat mounting surface | ~$5 |
| M3 standoffs, jumpers, capacitors | Assembly hardware | ~$15 |
| **Total** | | **~$130** |

---

## Detection Methods

### CUSUM (Primary)
Cumulative sum statistic on quaternion residuals between physics prediction and reported attitude:

```
Sₙ = max(0, Sₙ₋₁ + residualₙ − k)
```
Alert fires when Sₙ > threshold T. Slack parameter k auto-tuned from clean data.

### Isolation Forest (Secondary)
ML corroboration layer trained on clean residual time series. Combined alert fires when either detector triggers.

### Attack Modes
- **Freeze** — attacker repeats last valid packet indefinitely
- **Drift** — attacker smoothly rotates reported attitude away from truth
- **Replay** — attacker records a window of packets then loops them

---

## Physics Engine

Propagates satellite attitude using:
- **Euler's rotational equations:** `I·ω̇ = −ω × (I·ω) + τ`
- **Quaternion kinematics:** `q̇ = J(q)·ω` where J(q) is the 4×3 kinematic Jacobian
- **Exact matrix exponential integration:** `q(t+dt) = q(t) ⊗ [cos(|ω|dt/2), sin(|ω|dt/2)·ω̂]`

---

## Quick Start

### Software only (no hardware required)
```bash
pip install -r requirements.txt
python main.py                          # runs with simulator
python main.py --attack drift           # inject drift attack
python main.py --headless               # no web server
```

Open `http://localhost:5000` for the live dashboard.

### With hardware
```bash
python main.py --port COM3              # Windows
python main.py --port /dev/ttyUSB0     # Linux
```

### Run experiments
```bash
python -m testing_protocols.experiment --all --trials 30 --roc
```

### Run tests
```bash
python -m testing_protocols.test_bridge
python -m testing_protocols.test_physics
python -m testing_protocols.test_detector
```

---

## Firmware Setup (Arduino)

1. Install libraries: **MPU6050** + **I2Cdev** (jrowberg/i2cdevlib), **AccelStepper** (Mike McCauley)
2. Upload `i2c_scanner` → verify `0x68` (MPU-6050) and `0x1E` (HMC5883L) on bus
3. Upload `imu_calibration` → board flat and still for 60s → copy 6 offset values into `imu.cpp`
4. Upload `flatsat_firmware` → main telemetry loop at 100 Hz
5. Upload `stepper_controller` to Nano ESP32 → serial commands: `SPIN 30`, `STOP`, `STATUS`

---

## License
MIT
