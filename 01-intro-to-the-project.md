# Intro to the Project: HIL FlatSat

Satellite systems rely on ground-station telemetry to monitor attitude, yet conventional intrusion detection methods struggle to catch attacks that mimic plausible sensor readings rather than producing obviously anomalous values. A spoofed telemetry stream that drifts slowly and stays within normal sensor bounds can slip right past a fixed-threshold detector — and by the time the drift is large enough to trip an alarm, the attacker has already had the run of the system.

This project develops and evaluates a **Hardware-in-the-Loop (HIL) testbed** — a spinning FlatSat platform equipped with a real IMU and magnetometer — to test whether a **physics-based digital twin** can detect spoofed attitude telemetry that conventional threshold detectors miss.

## The core idea

A ground station running in parallel computes a real-time prediction of expected attitude using:

- **Euler's rotational equations of motion**
- **Quaternion kinematics**
- An **Extended Kalman Filter (EKF)** fusing gyroscope and magnetometer data

The **residual** — the angular difference between what the physics model predicts and what the satellite reports — is the core detection signal. If reported telemetry stops matching the physics of how the satellite should actually be moving, the residual grows, even if the spoofed values look individually plausible.

That residual is evaluated with two detectors:

1. A **CUSUM (cumulative sum)** statistical detector, tuned to catch slow, sustained drift
2. A secondary **Isolation Forest** machine learning classifier

Both are compared against a **naive fixed-threshold baseline** to see how much the physics-model approach actually buys over the conventional method.

## Attack modes under test

Three telemetry spoofing strategies were implemented:

- **Static freeze** — repeating stale data
- **Smooth drift** — gradually rotating reported attitude away from truth
- **Replay** — looping a recorded window of past telemetry

Across 30 randomized trials per attack mode, detection latency, false-positive rate, and ROC curves are being generated to quantify the performance gap between the physics-based approach and threshold detection.

## What I expect

Smooth drift is the interesting case — it's specifically designed to stay within plausible sensor bounds at any single instant, which is exactly what a fixed-threshold detector is blind to. My hypothesis is that physics-model residual analysis will catch this kind of attack faster and more reliably than threshold detection, precisely because it's checking *consistency with physical motion* rather than just checking bounds.

*(Results section to come once real experiment data is in.)*

This is the first post in a series documenting the build — testbed design, EKF implementation, attack injection, and the eventual results.
