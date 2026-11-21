# Calibration Day — Four Wrong Numbers and One Right One

**Part 14 of a build log for GSDSEF 2027**

## Assembly is done, so now the numbers have to be true

Part 13 ended with a plan: hand-turn the plate, run the mount calibration, then do the first closed-loop test. On November 11 that plan turned into a long day of finding out how many of the sensor's numbers were wrong. Each one looked reasonable until it was checked against something physical.

## Wrong number 1: the gyro was off by a factor of 8

The MPU-6050 reports rotation as raw register counts, and the counts only mean something once they are divided by the chip's sensitivity. The old firmware divided by 131 counts per degree per second, which is the value for the chip's slowest range (±250 °/s). But the library's DMP start-up quietly switches the chip to its fastest range (±2000 °/s), where the sensitivity is 16.4 counts per degree per second.

131 ÷ 16.4 = 8.0. Every rotation rate the plate reported was 8 times too small.

The fix is not a bigger constant. The firmware now reads the chip's live full-scale setting and picks the right sensitivity from it, so the number can't silently go stale again. It also reads the raw gyro registers directly instead of going through the DMP's own gyro handling.

## Wrong number 2: the attitude that drifted, and two wrong guesses about why

The reported attitude drifted even when it shouldn't have. Two explanations were tried first and neither held up.

The real cause was the accelerometer. Its stored calibration assumed the board was lying flat. The IMU stands upright on its bracket, so the accelerometer reported a false "Z is up", and the tilt correction that uses it kept fighting the gyro.

The way this was settled is worth remembering: instead of guessing again, the observed trajectory was simulated on the laptop with the accelerometer correction switched on and off.

- Correction on: only **148°** of a **1800°** rotation was tracked.
- Correction off: **1799.8°** of 1800° tracked.

So the attitude is now pure gyro integration (both correction gains set to zero). The accelerometer has to be recalibrated in its real mounting before the tilt correction is ever turned back on.

## Wrong number 3: the stale telemetry

While testing the closed-loop controller, the host saw 0.0 °/s while the plate was clearly turning. The cause was in the serial reader: it blocked on every empty poll, so data sat in the buffer and was read late.

The fix parses whatever is already buffered first and only then waits. A regression test fills the buffer with 40 packets: before the fix it took **3.01 s** to read them, and after the fix it is near-instant.

## The mount calibration finally has a number

`calibrate_mount.py` (Part 13) was run with the plate turned by hand. The spin axis in the sensor's own frame came out as roughly **−X**, which fits an IMU standing on its bracket. The correction was saved as a quaternion in `mount_calibration.json`, and every script now loads it automatically. No reflash was needed.

## Gyro bias at rest

With the plate still for 60 seconds:

- Z bias: **−0.049 °/s**
- noise: about **0.04 °/s**
- drift: about **−2.9 °/min**, steady

At 0.05 °/s the bias is small enough to ignore over a normal run.

## The right number: spin-rate truth

This was the check that mattered most, because it compares the sensor against the real world instead of against another sensor. The stepper was commanded to make exactly **10 turns** at 30 °/s. The number of turns was confirmed independently by eye and on video.

| Test | Turns the gyro counted | Ratio |
|---|---|---|
| 30 °/s | 9.87 | 0.987 |
| 60 °/s | 9.83 | 0.983 |

The gyro read about 1.5% low at both speeds. Because the error is the same at both speeds, it is a scale error and not a bias, and it falls inside the chip's ±3% datasheet tolerance. The fix is a single calibration factor of **1.015**, applied in the firmware before the attitude update so the reported rate and the integrated attitude are both corrected.

After the reflash the same test counted **10.01 turns** (ratio 1.001). A closed-loop run at 30 °/s then held a mean of −29.5 °/s over 20 updates, with the direction sign picked up automatically.

<!-- photo: the plate with a strip of tape on the shaft for counting turns -->

## What this day taught

- **A units error can hide for a long time** because the numbers it produces look plausible. A gyro that reads 8 times low still reads *something*.
- **Simulate the suspicion.** Replaying the observed motion on the laptop settled in minutes what two rounds of guessing had not.
- **Check the sensor against the physical world**, not just against other sensors. The tape mark on the shaft is what made the 1.5% visible.
- **Write down what was wrong too.** The two wrong guesses about the drift are part of the record.

## What's next

One more number didn't add up. With the motor spinning, one magnetometer axis was swinging by about 270 counts while the other barely moved. That is the next part.
