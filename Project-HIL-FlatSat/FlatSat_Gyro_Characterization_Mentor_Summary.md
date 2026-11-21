# FlatSat Gyro Characterization — Mentor Summary

Nov 18, 2026 · Rudra Joshi

The gyro tracks the commanded 30 dps spin to within 0.1–0.9% and shows 0.04–0.05 dps of noise at rest, but the plate rebounds 18–24 dps the other way after a stop, and the magnetometer's Z axis failed its self-test.

## Static: bias and noise at rest

With the plate still for 60 s per run, the gyro reads a stable X bias of about −0.11 dps and noise of 0.04–0.05 dps on every axis. The Y and Z biases are under 0.02 dps, and the linear drift inside each run is at most 0.017 dps per minute. The X bias moved by about 0.01 dps between the first session and the later one, which is small next to the noise.

| Run | Mean X / Y / Z (dps) | Noise std X / Y / Z (dps) | Packets | Rate (Hz) |
| --- | --- | --- | --- | --- |
| 1 | −0.114 / 0.002 / 0.005 | 0.047 / 0.042 / 0.039 | 889 | 14.82 |
| 2 | −0.110 / 0.002 / 0.006 | 0.047 / 0.043 / 0.040 | 889 | 14.83 |
| 3 | −0.103 / 0.018 / −0.002 | 0.047 / 0.042 / 0.040 | 889 | 14.82 |
| 4 | −0.102 / 0.014 / −0.003 | 0.047 / 0.041 / 0.041 | 888 | 14.82 |

The plate did not move in any run. The largest gap between packets was 71 ms.

![Static test, 4 clean runs overlaid: gyro and magnetometer X, Y and Z against time](Assets/static_test_3axis.png)

*Static test, 4 clean runs overlaid, sensor frame: gyro (deg/s) on top, magnetometer (counts) below, one column per axis. The magnetometer rests at two different levels because the plate was left at a different heading in the two recordings (runs 1–2 and runs 3–4).*

## Dynamic: holding 30 dps

The steady-state spin rate lands within 0.06–0.9% of the 30 dps command in all five runs, so the gyro scale correction (×1.015) is holding. The plate reaches 95% of speed in 0.3–0.5 s after the command. Individual readings scatter by about 1.2–1.6 dps (std), with a ripple near 6.5 Hz of about 1 dps. The telemetry rate is only 14.8 Hz, so that ripple may be a faster vibration aliased down; I have not confirmed its cause.

> *Interactive chart in the original doc (chart not included in this export; the data behind it is linked): [dynamic_run4.csv](Assets/data/dynamic_run4.csv) (recording 20261118_190744), every 4th of 1,078 samples, body-frame gyro Z*

| Run | Steady mean (dps) | Mean / commanded | Std (dps) | Time to 95% (s) | Highest reading (dps) |
| --- | --- | --- | --- | --- | --- |
| 1 | 30.049 | 1.002 | 1.40 | 0.31 | 33.5 |
| 2 | 30.265 | 1.009 | 1.55 | 0.46 | 34.6 |
| 3 | 30.059 | 1.002 | 1.28 | 0.40 | 33.4 |
| 4 | 30.019 | 1.001 | 1.18 | 0.34 | 33.4 |
| 5 | 30.024 | 1.001 | 1.27 | 0.40 | 33.3 |

Each run holds 60 s of steady spin. The packet rate was 14.79–14.80 Hz in every run.

![Dynamic test, 5 clean runs overlaid: gyro and magnetometer X, Y and Z against time](Assets/dynamic_test_3axis.png)

*Dynamic test, 5 clean runs overlaid, sensor frame, time from the SPIN command. Gyro X is the spin axis (about −30 deg/s). Magnetometer Y traces a full sine wave of about ±300 counts; Z shows only noise, which is the faulty axis.*

## Easing: the stop is abrupt and the plate rebounds

After the stop command the plate drops below half speed in 0.2–0.3 s and passes through zero after 0.3–0.4 s, swings the other way, and settles within 1.5 dps after 0.9–1.1 s. The lowest reading is −18 to −24 dps in every run, about two-thirds of the spin speed in reverse. This behavior predates the calibration work and does not affect it, so it is accepted as a known characteristic of the rig and the analysis accounts for it.

> *Interactive chart in the original doc (chart not included in this export; the data behind it is linked): easing_run1–5.csv in [Assets/data](Assets/data) (recording 20261118_190744), body-frame gyro Z, all samples from 1 s before to 2.3 s after the stop command*

| Run | Steady mean before stop (dps) | Time below 15 dps (s) | Settled within 1.5 dps (s) | Lowest reading (dps) |
| --- | --- | --- | --- | --- |
| 1 | 30.09 | 0.20 | 0.88 | −20.3 |
| 2 | 30.09 | 0.24 | 0.89 | −18.4 |
| 3 | 30.09 | 0.23 | 0.87 | −21.9 |
| 4 | 30.04 | 0.20 | 0.95 | −23.6 |
| 5 | 30.07 | 0.28 | 1.14 | −21.7 |

Each run holds about 10 s at speed before the stop command. Times are measured from the stop command.

![Easing test, 5 clean runs overlaid: gyro and magnetometer X, Y and Z against time](Assets/easing_test_3axis.png)

*Easing test, 5 clean runs overlaid, sensor frame, time from the STOP command. Gyro X swings to about +20 deg/s after the stop (the rebound) and the plate is at rest within about 1 s.*

## Magnetometer: Z axis is faulty

The HMC5883L's Z axis does not respond to rotation, so heading cannot come from the magnetometer alone. The spin axis runs along sensor X, which leaves Y and Z as the two horizontal axes. Y swings about 600 counts peak to peak as the plate turns, as Earth's field predicts. Z swings about 6 counts, and its fit against rotation angle is flat.

> *Interactive chart in the original doc (chart not included in this export; the data behind it is linked): [mag_ab_motor.csv](Assets/data/mag_ab_motor.csv), every 5th of 905 samples while the plate was turning; angle integrated from the sensor-X gyro*

| Check | X | Y | Z |
| --- | --- | --- | --- |
| Built-in self-test (expected 243–575 counts) | 443 (pass) | 435 (pass) | **168 (fail)** |
| Noise with the plate still (counts) | about ±1 | about ±1 | about ±30 |

The result is the same when the plate is turned by hand and when the stepper turns it, so neither the motor field nor uneven hand-turning explains it. The chip ID reads correctly (H43), and the standalone test sketch bypasses the flight firmware, so the firmware is ruled out too. The fault is in the chip. A replacement board is not available.

A "virtual Z" rebuilt from the working Y axis lets the detector keep a mag-versus-gyro consistency check while the plate spins. On runs it was not fitted to, the check's residual noise is 3°, and it flags a simulated gyro freeze within 0.5 s and a +5 to +10 dps drift within 1.1–2.6 s. Those attacks were injected into recorded data, not run live. The check needs the plate to be turning, and an attacker who spoofs the mag and gyro consistently would defeat it.

## Excluded runs and open items

A loose connector affected the first runs of the session. Static runs 1–3 (run 3 showed about twice the noise of the later runs) and dynamic runs 1–2 were excluded and re-recorded, which is why the tables above mix three recording folders. In the tables, static runs 1–2 and dynamic runs 3–5 come from the first recording, while static runs 3–4 and dynamic runs 1–2 are the re-recorded ones. All five easing runs came after the fix.

- Run the baseline set (20–30 clean runs) and tune the CUSUM threshold with `tune_from_runs`.
- Account for the roughly 1 s post-stop rebound when tuning detector thresholds.
- Calibrate the accelerometer: the logger already records it, and its Y/Z bias fit from the dynamic runs is ready (about 1.15 g and −0.87 g from five runs), but it has not been applied.
- Run the virtual-Z mag check live: it is wired into the pipeline (off by default, armed only while the plate is commanded to spin) and tested on recorded data, but has not yet run on the hardware.
