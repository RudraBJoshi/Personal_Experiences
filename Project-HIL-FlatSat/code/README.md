# FlatSat HIL Digital Twin ("TERMINUS") — Code

Source code for the FlatSat hardware-in-the-loop (HIL) satellite cybersecurity testbed: a spinning plate carrying an IMU is monitored for spoofed telemetry. The blog posts and assets for the project are one level up in this repository.

## Layout

| Folder | What it is |
|---|---|
| `flatsat_github/` | Host-side Python software: serial bridge, packet parser, detector (windowed residual + CUSUM + Isolation Forest), mag/gyro checks, attack injector, characterization and trial tooling, Flask-SocketIO dashboard, and the test suite (`testing_protocols/`). The `TERMINUS` console is `index.py`. |
| `flatsat_firmware/` | Arduino Mega 2560 flight firmware (GY-87 IMU, HC-05 Bluetooth telemetry). |
| `flatsat_firmware_tests/` | Host-side C++ unit tests for the firmware attitude code, with Arduino/Wire stubs. |
| `stepper_controller_smooth/` | Arduino Nano ESP32 sketch that drives the NEMA17 + A4988 (commands `SPIN`, `STOP`, `STATUS`, ...). |
| `mag_selftest/`, `mag_bypass_scan/` | Diagnostic sketches for the HMC5883L magnetometer. |

## Running the tests

```
cd flatsat_github
pip install -r requirements.txt pytest
python -m pytest testing_protocols
```

The tests use fixture CSVs in `testing_protocols/fixtures/` and need no hardware.

## Notes

- **Firmware vs. flashed build.** The sources in `flatsat_firmware/` include an I2C timeout (`Wire.setWireTimeout`) and a heartbeat LED that have not been flashed to the Mega yet. The flashed build contains the gyro-scale change only (`GYRO_SCALE_CAL = 1.000f`).
- **Calibration files are hardware-specific.** `baseline.json` (25 clean runs, CUSUM tuned) and `mount_calibration.json` were recorded on 2026-12-21 for the current IMU board and mount. They are not valid for another board or if the IMU is moved: rerun the mount calibration (`i`), record the baseline (`7`) and tune it (`8`). `terminus_config.json` holds the author's COM ports.
- **Dashboard secret.** `server/app.py` uses a placeholder Flask `SECRET_KEY` for local development only.
- **Not included:** recorded trial data (`data/`), logs, and local backups.
- `flatsat_github/README.md` is older and describes an earlier layout.
