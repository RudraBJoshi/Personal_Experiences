# Before the First Test — Calibrating by Data, and Catching a Runaway Before It Ran

**Part 13 of a build log for GSDSEF 2027**

## Assembly is done

The FlatSat is built: acrylic plate on bearings, motor driving it through collars, the Mega, the radio, the IMU on its bracket, a 9V battery, and a breakout board for the logic wiring. Every subsystem works on its own. The stepper turns smoothly, the radio link delivers clean packets, and the IMU streams real quaternion and gyro data.

Before putting the pieces into a live closed-loop run, three problems showed up in review that were far cheaper to catch on paper than on a spinning plate.

## Problem 1: nobody knows which way the IMU is pointing

The IMU stands upright on a bracket, so its axes don't line up with the plate's spin axis. An earlier fix in the firmware assumed a different orientation (pins to the side), and it was only a guess.

The fix replaces the guess with a measurement, done on the laptop instead of in firmware. A new script, `calibrate_mount.py`, records the gyro for about 12 seconds while the plate is turned by hand. Because the plate turns about one axis, the gyro vector points along that axis the whole time. The principal direction of the gyro samples gives the spin axis in the sensor's own frame, and a rotation that maps that axis to Z is saved to `mount_calibration.json`. Every later script loads it automatically. No reflashing of the Mega is needed, and it works whatever the firmware already does, because it measures the data as it arrives.

It also checks its own quality: if the motion wasn't clean (axis purity below 0.90, or going back and forth too much), it refuses to save.

## Problem 2: the controller could have sped up when it should have slowed down

The closed-loop controller compares the measured rotation rate with the target and adjusts the motor's speed. But "positive motor command" is just whichever way the wiring happens to spin, while the gyro's Z axis follows the right-hand rule. If those two disagree in sign, the controller sees the plate turning the wrong way, concludes it's too slow, and speeds the motor up, which makes the error larger. That's positive feedback. With the firmware's cap at 450 degrees per second, it would likely have run the plate up to that limit within about 20 seconds.

The fix has three parts:

- **A direction probe.** The controller first spins the motor at the target for a few seconds with no feedback and measures which way the gyro reads. It sets its sign from that.
- **A speed band.** The commanded speed can never leave a range from a quarter of the target to twice the target.
- **A wrong-sign trip.** If the measurement points the wrong way for three updates in a row, the controller stops the motor and says so.

It also refuses to run at all if telemetry stops or if the plate isn't turning during the probe. Nine new tests cover this with simulated plants (normal, reversed gyro, lossy motor, dead motor, dead telemetry, forced wrong sign, weak motor, negative target, zero target). To make sure the tests could actually fail, the code was broken on purpose three ways (probe disabled, watchdog off, clamp removed), and each break was caught by a test. With the clamp removed, the simulated command ran away to over 100 degrees per second.

## Problem 3: no way to tell where a motor fault is

When the stepper didn't behave, the only tools were guesswork and a multimeter. The Nano sketch now has built-in diagnostics for the Serial Monitor:

- **`TEST`** runs the full guided sequence and prints a table of symptom to likely fault.
- **`HOLD`** energizes the coils for six seconds with no stepping, so a hand test shows whether the driver has power, a working ENABLE line, and connected coils.
- **`STEPTEST`** turns exactly one revolution forward and back, so a tape mark on the shaft shows lost steps.
- **`PINTEST`** holds each control pin high and low for four seconds each, so a meter can check the voltage right at the driver.
- **`DIAG`** prints the pin levels and position.

The limits are honest ones: the Nano has no feedback from the driver or the motor, so these tests make faults easy to see but can't detect them on their own.

The first run of `TEST` showed a shaft that was free during `HOLD`, which sent the debugging to the signal path, where the D4 continuity failure turned up (see Part 12). The exact cause of that free shaft was never pinned down; after the breakout-board rewire, the motor ran correctly.

## The test count

All 41 tests pass: 9 for the serial bridge, 7 for the physics, 7 for the detector, 9 for the mount calibration, and 9 for the closed-loop controller. None of that substitutes for the real test, but it means the real test is about the hardware and not about the code.

## What's next

1. Hand-turn the plate to confirm nothing rubs.
2. Run `calibrate_mount.py` with the motor off.
3. Run the first closed-loop test at 30 degrees per second, bounded to 20 updates.
4. Run the attack-detection experiments with real telemetry.
