# FlatSat HIL Digital Twin — Project Kickoff

**Part 1 of a build log for GSDSEF 2027**

## The idea

Satellites depend entirely on the telemetry they radio down to ground stations. If an attacker can spoof that telemetry convincingly enough, a ground station has no way of knowing the satellite is lying to it — unless something is independently checking whether the reported attitude is *physically plausible*.

That's the core idea behind this project: build a **Hardware-in-the-Loop (HIL) testbed** — a small spinning satellite mockup (a "FlatSat") that streams real sensor data to a ground station, where a physics-based digital twin continuously predicts what the telemetry *should* look like. When the real data and the predicted data diverge by more than noise can explain, that's an intrusion.

## Research question

> Can a physics-based digital twin, using real-time attitude propagation and residual analysis, detect spoofed satellite telemetry more effectively than conventional threshold-based intrusion detection — and how does detection performance vary across different spoofing strategies?

## The plan

The FlatSat itself is a 20×15cm aluminum plate carrying:
- An Arduino Mega 2560 as the main sensor-loop MCU
- A GY-87 module (MPU-6050 IMU + HMC5883L magnetometer) for real attitude data
- An HC-05 Bluetooth radio so the whole thing can spin freely, wireless
- A 15000mAh power bank, because you can't run a USB cable to something that's rotating

Below it, a stationary base holds a NEMA 17 stepper motor and A4988 driver, spinning the plate at a controlled, repeatable rate — closer to real orbital attitude rates than it might sound, since most satellites in stable pointing mode barely move at all.

On the ground station side, a Python pipeline reads the incoming telemetry, runs it through a physics engine (Euler's equations + quaternion kinematics), fuses it with an Extended Kalman Filter, and feeds the residual into two anomaly detectors — a CUSUM statistical test and an Isolation Forest classifier — to catch spoofed data.

Three attack modes get tested against this pipeline: **static freeze** (replaying stale data), **smooth drift** (slowly rotating the reported attitude away from truth), and **replay** (looping a recorded window of old telemetry).

## Timeline

Parts hadn't arrived yet, hardware assembly hadn't started, but the software architecture was already clear enough to build the whole pipeline against a simulator first — sensor hardware would just be a drop-in replacement for a fake data source later. That decision ended up mattering a lot, which the next post gets into.

---
*Next: [Building the Software Pipeline Before Any Hardware Existed](./02-software-pipeline.md)*
