# The Mentor's Data Set — Three Tests, Five Runs Each, and the Runs That Got Thrown Out

**Part 16 of a build log for GSDSEF 2027**

## What was asked for

After calibration, the mentor wanted a data set that describes the sensor's behaviour without any attack involved: three tests, five runs each, with each sensor's three axes plotted against time.

1. **Static** — the plate sits still for 60 seconds.
2. **Dynamic** — the plate turns at a constant 30 °/s.
3. **Easing** — the plate runs at speed for about 10 seconds, then stops.

## The tooling

Two scripts do the work. `characterize.py` drives the motor, records telemetry for each test, and saves one CSV per run plus a `meta.json` describing the settings. `plot_characterization.py` turns a folder of runs into six PNG charts and a `summary.csv`. The accelerometer is logged too, from the less frequent accelerometer packets, with a column recording how old each value is.

Both were tested end to end on a simulated plate before they were run on the real one.

The same week, the motor driver's wiring moved onto an A4988/DRV8825 expansion board (November 14). The characterization on November 18 doubled as the check that the motor still behaved after that migration: the dynamic runs averaged 1.001 to 1.009 of the commanded speed.

## The results

**Static (plate still, 60 s):**

- gyro X bias about −0.11 °/s; Y and Z biases under 0.02 °/s
- noise 0.04 to 0.047 °/s per axis
- linear drift at most 0.017 °/min
- packet rate 14.82 Hz, longest gap between packets 71 ms

**Dynamic (steady 30 °/s, 60 s):**

- steady mean 30.02 to 30.27 °/s, which is 1.001 to 1.009 of the command
- scatter 1.2 to 1.6 °/s (standard deviation)
- 95% of the speed reached in 0.3 to 0.5 s
- a ripple near 6.5 Hz of about 1 °/s

**Easing (stop from speed):**

- below half speed in 0.2 to 0.3 s, through zero after 0.3 to 0.4 s
- the lowest reading is −18.4 to −23.6 °/s at about 0.6 s, so the plate swings back the other way after the stop
- settled to within 1.5 °/s after 0.87 to 1.14 s

## The runs that were thrown out

Not every run was usable. Static runs 1 to 3 of the first recording and dynamic runs 1 and 2 were excluded. Run 3 of the static test had about twice the noise of its neighbours, which pointed at a loose connector. Those runs were re-recorded in later sessions, and the clean set was assembled from the good runs of both recordings. The excluded runs stay out of every number above, and the clean sets are listed by folder name in the project notebook so anyone can check.

Leaving bad runs out is only honest if the reason is written down, so the reason is recorded next to the data.

## Three limits, stated plainly

**The packet rate.** The radio link runs at 9600 baud, which is 960 bytes per second. A 46-byte attitude packet means a ceiling of about 21 packets per second, and the measured rate is 14.8 Hz. The mentor and the student decided to accept 14.8 Hz as a limitation and not change the baud rate or the firmware. It also sets the Nyquist frequency at 7.4 Hz: anything faster than that in the sensor noise aliases down into the data.

**The ripple.** The 6.5 Hz ripple in the dynamic runs sits just under the Nyquist frequency. Its cause is not confirmed. One possibility is aliased vibration from the stepper. It is filed as an open item.

**The rebound.** After a stop, the plate swings back about 20 °/s in reverse for about a second. This behaviour predates the calibration work and doesn't affect it. It is accepted as a known characteristic, and it is taken into account when setting detector thresholds. The earlier idea of lowering the Nano's deceleration was dropped.

One more consequence of the Nano's fixed ramp of 800 steps/s² (90 °/s²): easing from 30 °/s takes only about 0.33 s, which is about 5 packets at 15 Hz. The easing test sees a short event.

## What this stage taught

- **Characterize before you attack.** Every detection threshold later in the project has to be measured against these clean numbers.
- **Write down why runs were excluded.** A cleaned data set with no stated reason is just a data set that agrees with the author.
- **Name the limits.** The packet rate, the ripple and the rebound are each one sentence in the write-up, and none of them is a surprise to a judge.

## What's next

The numbers describe a clean sensor. The next step is to build software that notices when the sensor stops being clean, and that cross-checks one sensor against another instead of against itself.
