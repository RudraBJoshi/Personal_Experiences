# First Step

Before touching hardware, the first step was pinning down exactly what has to be true for the rest of the project to work: the physics model has to be accurate enough that its residual is a meaningful signal, not just noise.

## Defining the detection problem precisely

The core question — can a physics-based digital twin catch spoofed telemetry that a threshold detector misses — only makes sense once "spoofed" and "detected" are defined precisely:

- **Ground truth attitude**: what the FlatSat is actually doing, measured independently of the telemetry path an attacker could intercept.
- **Reported attitude**: what comes down the telemetry link, which is where static freeze, smooth drift, and replay attacks get injected.
- **Residual**: the angular difference between the EKF's predicted attitude and the reported attitude, at each timestep.
- **Detection**: CUSUM or Isolation Forest flagging that residual as anomalous, scored against latency and false-positive rate.

Getting this framing right up front matters because it's what makes the 30-trials-per-attack-mode comparison meaningful later — same ground truth, same injected attack, same evaluation window, only the detector changes.

## Planning the testbed

The FlatSat needs to physically spin so the IMU and magnetometer produce real, correlated attitude data — not simulated sensor output. Early planning covered:

- **Sensor selection**: [IMU / magnetometer part numbers — to be finalized]
- **Rotation mechanism**: a NEMA stepper motor to spin the sensor package in a controlled, repeatable way so ground-truth attitude is known
- **Telemetry path**: how sensor data gets from the FlatSat to the ground-station process, and where in that path the spoofing attacks get injected

## Standing up the physics model first

Rather than waiting on hardware to arrive, the Euler's-equations + quaternion kinematics + EKF pipeline is being built and validated against simulated sensor data first. This lets the detection logic (CUSUM, Isolation Forest, threshold baseline) get implemented and sanity-checked before the real IMU and magnetometer are in the loop — so when hardware does come online, it's a swap of the data source, not a rewrite of the pipeline.

Next step: wire up the NEMA stepper motor so the FlatSat can actually spin — that's what turns this from a physics simulation into a real hardware-in-the-loop testbed with known ground-truth motion.
