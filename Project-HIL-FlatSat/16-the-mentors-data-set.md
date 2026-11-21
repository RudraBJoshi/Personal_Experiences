# The Magnetometer That Lied — Chasing a Dead Axis, and Working Around It

**Part 15 of a build log for GSDSEF 2027**

## The symptom

A magnetometer on a plate spinning about a vertical axis should trace a circle: as the plate turns, the two horizontal axes swing in a sine and a cosine of equal size. At a horizontal field of about 24 µT, that is roughly 260 counts on each axis.

The data from a 4.89-turn run showed something different. On this mount the spin axis is the sensor's X axis, so the two horizontal axes are Y and Z. Y swung about **270 counts** at the spin frequency (0.085 Hz, as expected for 30 °/s). The other axis moved about **14 counts**, roughly 19 times too weak.

## The first theory was wrong

With the motor off and the plate turned by hand, the chip had worked fine, with sensor Y swinging 579 and sensor Z 469 counts peak to peak. With the motor on, one axis died. That pattern points at the motor, so the first explanation was magnetic interference from the stepper's coils.

It sounded right, and it was wrong. It is recorded in the notebook as the explanation "at the time", and a later entry marks it as corrected.

## A test that fooled itself

To separate the cases, `mag_ab_test.py` turned the plate by hand and then with the motor and compared the two horizontal axes. Its first verdict was "OK, ratio 1.28".

That verdict came from spikes. The test measured each axis by its raw peak-to-peak range, and one noisy spike makes a dead, jittery axis look as if it has a large swing. The test now measures a sine amplitude from the standard deviation, which a spike barely moves, and a regression test covers the case.

With the fixed test, the verdict flipped:

| Condition | Ratio | Verdict |
|---|---|---|
| Plate turned by hand | 5.93 | weak axis |
| Plate turned by the motor | 5.52 | weak axis |

The same weak axis appeared with the motor off. It was not the motor.

## Taking the flight firmware out of the picture

Hand-turning had already ruled out the motor. To rule out the firmware, a separate standalone sketch talked to the HMC5883L directly and ran the chip's own self-test, which applies a known internal field and checks the response. The expected reading is 243 to 575 counts.

| Axis | Self-test | Result |
|---|---|---|
| X | 443 | pass |
| Y | 435 | pass |
| Z | 168 | **fail** |

On a still plate the noise was about ±1 count on X and Y and about ±30 on Z. A fit of Z against rotation gave an amplitude of 2.6 to 6 counts, against about 300 for Y.

The conclusion was a **faulty Z channel in the chip itself**. It shows the same behaviour by hand, with the motor, and outside the flight firmware. The earlier "interference" explanation was wrong. (After the self-test, the Mega's flight firmware had to be reflashed, because the self-test sketch had replaced it.)

No replacement board was available.

## Why software can't just correct it

The obvious fix for a distorted circle is to stretch the weak axis back into shape. That multiplies the noise by the same factor, about 19 times here, and with an axis that doesn't respond at all there is no ellipse to fit in the first place. An offset or gain correction repairs a shifted or scaled signal, and this signal is missing.

## The workaround: a "virtual Z"

The remaining axis, Y, still carries half of the information. Once its offset is removed, the horizontal field has a fixed size H, so

Z² + Y² = H²

gives the size of Z from Y alone. The sign has to come from somewhere else, and it comes from the rotation direction: whether Y is rising or falling, together with the known spin sense, says which side of the circle the plate is on.

How well does it work, measured against the gyro angle while the plate turns?

- Virtual Z: **16° RMS** error (median **6.5°**)
- The dead Z used as-is: **57° RMS**

At rest it cannot work. The same Y reading fits two headings, a mirror ambiguity, and the error there is 107° RMS. The result is honest about what it is: a heading rebuilt from one working axis, not a working magnetometer. It is also ill-conditioned near the peaks of the sine, where a small change in Y is a large change in angle.

## What this stage taught

- **A plausible explanation is not a diagnosis.** "The motor interferes" fit the symptom and was wrong. Three tests (by hand, by motor, standalone) were needed to separate the possibilities.
- **Check that the test can fail.** The ratio test passed a dead axis until its method was changed.
- **Say what a workaround is.** The virtual Z carries no information beyond Y, and anything that relies on it should say so.

## What's next

The detector so far only compares the gyro with an attitude that is itself built from the gyro. A second, independent sensor is exactly what that needs, and one working magnetometer axis is enough to build a cross-check.
