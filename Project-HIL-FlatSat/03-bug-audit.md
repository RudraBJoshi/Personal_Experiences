# Building the Software Pipeline Before Any Hardware Existed

**Part 2 of a build log for GSDSEF 2027**

## Starting with the dependency graph, not the hardware

May was AP season, so the actual build didn't start until June — but that gap turned out to be useful, because it forced the question: *what's the true first dependency here?*

The answer wasn't the physics engine, or the attack injector, or even the serial bridge. It was the **packet schema** — the exact binary layout of the telemetry data. Every other piece of software (parser, physics engine, attack injector, Flask backend, even the Arduino firmware) is just a consumer of that schema. Get it wrong, and everything downstream needs rework.

## The packet format

A 46-byte binary layout, little-endian, matching what the Arduino would eventually send:

```
[0:4]   magic      : uint32  = 0xDEADBEEF   (sync word)
[4:8]   timestamp  : uint32  (ms since boot)
[8:24]  quaternion : float32 × 4  (w, x, y, z)
[24:36] gyro       : float32 × 3  (rad/s)
[36:42] mag        : int16  × 3   (raw counts)
[42:46] crc        : uint32  (CRC-32 over bytes [0:42])
```

The magic word matters more than it looks — it's what lets a parser resynchronize on a byte stream after any kind of corruption or misalignment, which is exactly what happens on a real serial connection.

## The simulator: fake hardware that's honest about being fake

Since the actual IMU wouldn't arrive for weeks, the next piece was a software simulator that emits the *exact* byte stream a real Arduino would — same packet format, same rate, same CRC. Four motion profiles: idle, constant spin, tumble, and discrete stepped rotation.

The trick was making the simulator's output indistinguishable, at the byte level, from real hardware. That meant when hardware eventually showed up, swapping it in was a one-line change — `SerialBridge.from_simulator(...)` becomes `SerialBridge.from_port(...)`, and nothing downstream needs to know the difference.

## The serial bridge

This is the layer that turns raw bytes — from either a real port or the simulator — into clean `TelemetryPacket` objects. The interesting engineering problem here isn't the happy path, it's the *unhappy* path: what happens when a byte gets dropped, or corrupted, or the stream loses sync?

The bridge scans for the magic word to resynchronize, tracks corrupted-packet counts, tracks dropped-byte counts, and detects dropouts (gaps larger than expected between packets). All of this matters later, because a detection system that can't tell the difference between "the attacker spoofed this" and "the serial link glitched" isn't actually measuring what it claims to measure.

## Attack injector

Sitting between the parser and the physics engine, this module intercepts packets and — depending on mode — either passes them through untouched or replaces them with something misleading:

- **Freeze**: latch onto the first packet seen and repeat it forever, while letting the timestamp keep advancing (an attacker who freezes the clock too is trivially caught; a smarter one doesn't)
- **Drift**: accumulate a small rotation offset every timestep, slowly rotating the reported attitude away from the truth, while zeroing the gyro so the *reported* motion looks consistent with the *reported* attitude — internally consistent, but wrong
- **Replay**: record a window of real packets, then loop them once the recording buffer fills

## Physics engine: the actual digital twin

This is the heart of the whole project. It propagates expected attitude using:

- **Euler's rotational equations**: `I·ω̇ = −ω × (I·ω) + τ`
- **Quaternion kinematics**: `q̇ = J(q)·ω`, where `J(q)` is a 4×3 Jacobian mapping angular velocity into quaternion rate
- **Exact integration**: rather than numerically integrating with RK4 (which introduces small errors even when done correctly), the engine uses the closed-form matrix exponential solution for constant angular velocity over one timestep — exact, and cheaper to compute

At every incoming packet, the engine predicts what the attitude *should* be, compares it to what was *reported*, and the angular distance between those two quaternions becomes the residual — the core detection signal for everything downstream.

## EKF, detector, and the Flask dashboard

An Extended Kalman Filter fuses gyroscope (prediction step) and magnetometer (update step) into a smoothed attitude estimate, reducing sensor noise before it ever reaches the physics engine.

Detection runs two parallel checks: a **CUSUM** statistic (`Sₙ = max(0, Sₙ₋₁ + residual − k)`, alerting when it crosses a tuned threshold) and a secondary **Isolation Forest** classifier trained on clean residual data. An alert fires if either one trips.

All of this streams live to a Flask-SocketIO dashboard — quaternion readout, CUSUM bar, attack-mode selector, red alert banner — built and tested entirely against the simulator, weeks before any hardware existed.

## What this bought

By the time actual parts started arriving, roughly four months of planned software work was already done — tested, with a 23-test suite passing, running entirely on simulated data. The delay in parts arriving barely mattered, because there was nothing left for the software timeline to wait on.

---
*Next: [A Rigorous Bug Audit — 15 Bugs, All Fixed](./03-bug-audit.md)*
