# Teaching the Software to Cross-Check Itself — The Mag-vs-Gyro Check, and Its First Live Run

**Part 17 of a build log for GSDSEF 2027**

## The weakness in the detector

The detector compares two things: the attitude reported by the Mega, and the attitude the laptop predicts by integrating the gyro. But the Mega's reported attitude is itself the gyro integrated (the accelerometer correction is switched off, see Part 14). The two share a source, so on clean data their difference is close to zero *by construction*.

That means the detector catches a packet stream that disagrees with itself: a frozen quaternion while the gyro says the plate is turning, a timestamp that doesn't fit. It would not catch an attacker who falsifies the gyro and the attitude consistently.

The fix is an independent witness. The magnetometer has nothing to do with the gyro. With one working axis (Part 15) it can still tell how far the plate has turned.

## The check

Every packet adds a point to two running angles:

- the **magnetic heading**, rebuilt from the virtual Z (Part 15)
- the **gyro angle**, from integrating the gyro's Z rate

Over a window of 45 samples (about 3 seconds), the change in heading should equal the change in gyro angle. The difference is the residual. A gyro that is frozen, drifting, or replaying old data stops agreeing with the magnetometer.

## Four bugs that testing found

**1. The check that a freeze attack could switch off.** The first version only checked when the gyro said the plate was turning. A frozen gyro says the plate is *not* turning, so the check turned itself off exactly when it was needed, and a freeze never raised an alarm. It now watches the magnetometer's own rate instead.

**2. Ramps and stops looked like attacks.** In clean recorded data, 90 of 1078 samples per run exceeded the threshold, and they were all during ramps and stops, where the heading's direction is ambiguous. The check now has an `armed` flag. It is armed only when the host has *commanded* a steady spin and a settling time has passed, never from what the gyro reports.

**3. A confident wrong answer.** To decide which way the plate rotates, the first version chose the direction with the smallest scatter in the residual. A wrong direction produces a constant 180° offset with very little scatter, so it won. It now uses the median size of the residual.

**4. A leaky test.** The new tests started a simulator thread and never closed it, which broke an unrelated mount test in the full run. Fixed by closing it.

## Numbers from recorded data

Fitted on the five clean dynamic runs (offset −63.5 counts, field size 300.5 counts, direction sense +1):

- armed residual: standard deviation 3.6°, 99.5th percentile 15.7°
- on runs it wasn't fitted to, clean noise about 3°
- injected into recorded data: a gyro freeze flagged in **0.5 s**, a +10 °/s drift in **1.1 to 1.5 s**, a +5 °/s drift in **1.1 to 2.6 s**

Those times come from attacks injected into *recorded* runs. Live attack trials wait for science-fair review approval.

With only five runs, the statistical alarm (CUSUM) can't be tuned; that needs 20 or more. Until then the check uses a plain cutoff and says so in the log, with a warning that about 0.5% of samples will be isolated false alarms.

## The first live runs (November 20)

First time on the real plate, with the host now starting the motor itself (`--spin 30 --motor-port COM5`).

**The offset changes every session.** The baseline file says the magnetometer offset is −63.5 counts. A fresh calibration at the start of each live run found +24, −13.0, −11.8 and later −19.0, with the field size staying near 330. The offset depends on where the plate stopped, so the check now **calibrates itself from the first part of every run** and reports the values it found.

**A start-up transient.** In a simulated start the heading's direction was guessed before the first slope was known, which produced errors as large as 183° in the first window. History is now only recorded once the direction is known. The remaining noise at the peaks of the sine is about 20°, so the test threshold was set to 25° on purpose.

**Training on the spin-up.** The anomaly detector learns what "clean" looks like during a 300-packet training window, and the window began while the motor was still ramping up. The training mean residual was 1.24° against about 0.2° once the plate had settled, so the first seconds after training raised alerts on a clean run. The host now waits for the plate to settle before training starts.

**A residual that wanders.** Even on a clean run, the detector's own residual crept up from 0.4° to 4° in about 100 seconds, and then showed two single-packet jumps of +66.8° and +49.2° with perfectly normal timestamps. The prediction integrates the gyro and is never pulled back toward the reported attitude, so small errors accumulate like a random walk, and the alarm that watches for sustained rise fires eventually on any clean run. To tell whether the jumps come from the Mega or from the laptop, a per-packet log (`--raw-log`) now records both attitudes, the gyro, and how far each moved, and prints a warning that says which side jumped.

## What this stage taught

- **A check that depends on the thing it is checking can be switched off by the attack.** Arm it from the commanded state, not from the reported one.
- **Fit on one set of data, test on another.** The 3° figure only means something because it was measured on runs the fit never saw.
- **State what the check can't do.** It is blind at rest, a consistent spoof of both sensors defeats it, and it relies on one axis and a derived sign.

## What's next

The hardware itself had two quiet failures waiting that night, and both showed up as numbers that were slightly wrong instead of as errors. First, the software needed a way to say *what kind* of failure it was looking at.
