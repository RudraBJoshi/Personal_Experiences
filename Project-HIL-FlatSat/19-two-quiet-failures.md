# Two Quiet Failures — A Motor Controller With a Corrupt Flash, and a Gyro Zeroed While the Plate Was Moving

**Part 19 of a build log for GSDSEF 2027**

## The evening of November 20

By the evening the software could tell a dead link from a broken wire. Then two things went wrong that it had no code for. In both, the hardware looked healthy from the outside and returned plausible numbers. They are written up together because they ended up testing the same idea: the tools only help if each one can say *how* it knows something.

## Failure 1: a motor controller that connects and says nothing

The new battery was in, and a run stopped with:

```
[DC-301] Motor controller is not answering: COM5 opened but the Nano never answered STATUS ... boot banner was NOT seen.
```

The Arduino IDE connected to the same port without trouble. Windows listed COM5. Python opened it. And then silence.

**A probe, not a guess.** A short script, `probe_motor.py` (now option `m` in TERMINUS), opens the port several ways and prints exactly what comes back. Run once, it showed:

| Way of opening the port | Result |
|---|---|
| default settings | clean: the Nano printed its start-up banner and answered `STATUS` |
| DTR on, RTS off | a garbled reply: `STATUS 0.0` followed by junk bytes |
| DTR off, RTS off | no reply at all |

The last row has a known explanation: the Nano ESP32's firmware begins with `while (!Serial)`, which waits for the computer to assert the DTR line, so with DTR off it cannot talk. The software now keeps the default settings, which is what the table says works.

**The theory that was wrong.** The probe's first open worked and the later ones did not, which suggested that the Nano answers only on the *first* connection after being plugged in. That was the working theory for a few minutes, and the probe was rewritten to open the port three times in a row to test it.

It wasn't the cause. Reflashing the Nano's sketch made the problem disappear, because the flash had been **corrupt**. A board in that state behaves inconsistently, which fits what the probe saw. The code was fine on that point, and the "only the first connection works" pattern was not a rule about USB.

**What stayed.** The failed theory still left useful changes in the connection code:

- the open is retried up to three times when Windows reports the link as down (but not when the port is busy, since retrying can't help that)
- it waits up to 8 seconds for the Nano's "Ready" line instead of sleeping a fixed 2 seconds
- it sends `STATUS` up to three times and accepts only a complete, valid reply, so a garbled reply is retried instead of trusted
- when it gives up, the DC-301 message says whether the banner was seen

## Failure 2: a gyro that read 8.6 °/s on a plate turning at 30

With the Nano fixed and a new 9 V battery in (the old one was dropping voltage), the first full run connected cleanly: both ports open, 0% corrupt packets, 14.8 Hz. The jumps in the detector's residual from earlier were gone; it stayed between 0 and 1.5° across 1,242 packets.

But the gyro said the plate was turning at **8.6 °/s**. The motor was commanded to 30.

**Which one was lying?** The magnetometer is independent of the gyro. Its Y axis traces a sine, and the sine's period tells the rotation rate without any help from the gyro:

- magnetometer crossings every **12.0 seconds** (360° ÷ 12.0 s = **30.0 °/s**)
- the FFT of the same signal peaks at 29.8 °/s
- the gyro: **8.6 °/s**

The plate was turning at 30. An earlier run the same day had the gyro averaging 30.3 °/s against a magnetometer rate of 30.3. So the gyro had changed.

**A constant offset, not a scale error.** An earlier, short log from the same evening was recorded with the plate stationary. The magnetometer barely moved (Y within a few counts). The gyro read **21.4 °/s on the sensor's X axis, steady to 0.04 °/s**. The reported attitude was rotating on a plate that wasn't turning.

30 − 21.4 = 8.6. The gyro wasn't scaled wrong. Its zero point was off by 21.4 °/s.

**Why.** The Mega's firmware zeroes the gyro at power-up and assumes the plate is perfectly still. The battery swap powered the Mega up. If the plate was turning or being handled at that moment, that motion was absorbed into the zero point, and every later reading came out low by the same amount. This is the working explanation. It matches every number, but what the plate was doing at power-up wasn't recorded.

**Who noticed.** Not the main detector. The gyro and the reported attitude are both integrated from the same gyro, so they were wrong *together* and the residual between them stayed tiny. The only alarm that fired was the mag-vs-gyro check from Part 17: a steady mismatch of about 62°, continuing until the run ended. The check built to catch a spoofed gyro caught a broken one.

## The fix, and a guard for next time

The repair is physical: stop the motor, leave the plate untouched, power-cycle the Mega, wait a few seconds, and check the gyro bias (TERMINUS option `a`).

**Confirmed.** After the power-cycle, a stationary-plate bias check read about 0.04 °/s on the spin axis, and the new guard (below) measured **0.19 °/s** (limit 3) and let the run start. Over a 97-second run on the spinning plate the gyro averaged **29.97 °/s** (scatter 1.5 °/s). The magnetometer, which is independent, crossed zero every **12.01 seconds**, which is also **29.97 °/s**. The mag-vs-gyro check raised no alarms (median residual 3.1°, largest 16.9°), where on the broken run it had sat at about 62°.

The guard is software. Before every live run the host now stops the motor, discards the first 2.5 seconds of packets, then measures 40 packets on the stopped plate. A steady reading above 3 °/s with very little scatter stops the run with a new code, **HW-301** (gyro zero point is wrong), and the message includes what a spin would show up as: "a 30 dps spin would show up as about 8.6 dps". If the readings are large but noisy, someone is moving the plate, so the check says so and skips instead of crying wolf.

## What these two failures taught

- **Two independent sensors are worth more than one good one.** The gyro, the reported attitude and the detector all agreed with each other and all were wrong. The magnetometer was the only witness who had no stake in the answer.
- **Measure against the physical world.** A rotation rate is a number you can check with a clock and a sine wave.
- **A wrong theory isn't wasted if it improves the tools.** The "first connection only" idea was incorrect, and the retries, the banner wait and the strict reply check are still better than what was there.
- **Write the failure into the software.** HW-301 exists because an evening was spent finding out. Next time, it takes about five seconds.

## What's next

1. Confirm the gyro after the power-cycle, then run a full clean session on the fresh battery.
2. Re-anchor the detector's predicted attitude so its residual stops wandering, and train it from recorded clean runs instead of a 20-second window.
3. Record 20 to 30 clean baseline runs (about 35 minutes) so the magnetometer check gets a tuned alarm threshold.
4. Get the science-fair review paperwork through before any live attack trials.