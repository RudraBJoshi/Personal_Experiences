# It Works — Smooth Rotation From 30°/s to 450°/s

**Part 9 of a build log for GSDSEF 2027**

![The FlatSat rig fully wired: NEMA 17 stepper motor, breadboard, and Arduino sensor loop](./Assets/IMG_5669.jpeg)
*The full rig, mid-debug — motor up top, breadboard and Arduino down where the sensor and driver wiring come together.*

## The moment

Two wires, swapped. `SPIN 30` typed into the serial console for what felt like the hundredth time that day. And this time — clean, smooth, genuine rotation. No vibration, no stall, no oscillating half-turn back and forth. Just a stepper motor doing exactly what a stepper motor is supposed to do.

<video src="./Assets/IMG_5667.MOV" controls></video>

*The actual moment — `SPIN 30` and, finally, smooth rotation with no stall or oscillation.*

## What the fix actually validated

Pushing the speed up afterward wasn't just curiosity — it was a real stress test of everything that had been debugged up to that point:

- **30°/s** — the actual target rate for the FlatSat experiments, running clean
- **Up through 450°/s** — the firmware's configured safety ceiling, reached with no stalling at all

That range mattering is worth spelling out: real satellites in stable, nominal attitude-hold rarely move anywhere near this fast — 30°/s is already a physically generous rate for what this testbed is meant to represent. Confirming smooth operation *well* above that target wasn't about needing the extra speed; it was about confirming there was genuine torque margin left over, meaning the actual operating point (30°/s) sits nowhere near the edge of what the motor and driver can reliably sustain.

![Breadboard wiring feeding the Arduino sensor loop, driver control lines routed in from the top](./Assets/IMG_5670.jpeg)
*The breadboard side of the setup — this is what was staring back during every speed test from 30°/s up through the 450°/s ceiling.*

## One remaining oddity, filed as a known limitation rather than a bug

After stopping from a high commanded speed, the motor occasionally reversed a few degrees before settling, rather than stopping cleanly in place. That behavior traces to something inherent in open-loop stepper control rather than a wiring or firmware defect: AccelStepper tracks *commanded* position internally, but if the motor briefly lost synchronization at any point during a near-limit run, the internal position counter and the physical shaft position can drift apart by a few steps. When a stop command tells the motor to return to "where the library thinks it currently is," a small correction gets issued — occasionally in the reverse direction.

For actual experiments running at 30°/s, well inside the motor's margin, this kind of step loss essentially doesn't happen. Worth a line in the write-up as a known characteristic of open-loop stepper systems (versus closed-loop systems with an encoder, which don't have this issue) — but not something that needed fixing for the actual science being done here.

## The tally, for the record

By the time the motor was reliably spinning, the debugging trail included: a breadboard current limit discovered by smell, a reverse-polarity incident, a VDD/GND/MS1 confusion, an Arduino stuck cycling through DFU mode, an acceleration-ramp bug in the stepper firmware, a multimeter that turned out to be unreliable at exactly the wrong moment, and — the actual root cause the entire time — two motor wires from two different coils, physically adjacent in their connector but electrically unrelated.

![Hand-wiring the A4988 driver board, tracing which of the motor's four bare wires actually belonged together](./Assets/IMG_5671.jpeg)
*The A4988 driver, mid-rewire — this is the board where the real root cause turned out to be two wires from different coils sitting right next to each other in the connector.*

None of it was wasted. Each fix was necessary even if none of them individually was sufficient, and the actual resolution came from doing what should probably have been the very first step: putting a multimeter directly on the motor's four bare wires and measuring, rather than trusting any assumption about which ones belonged together.

## What's next

With sensor hardware wired, firmware flashed and calibrated, and the motor now spinning reliably and controllably from Python, the remaining work shifts from *"does the hardware work"* to *"does the detection pipeline hold up against real sensor noise and a real spinning platform"* — running the actual 30-trial experiment suite per attack mode, generating the ROC curves the original proposal promised, and finding out whether four months of physics engine and anomaly detector work, built entirely against a simulator, actually holds up against the real thing.

That's the next chapter.

---
*[Back to Part 1: Project Kickoff](./01-project-kickoff.md)*