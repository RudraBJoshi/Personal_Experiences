# The Radio Saga — Chasing Voltage Ghosts to Find a Baud Rate

**Part 10 of a build log for GSDSEF 2027**

## The setup that should have been simple

Wiring the HC-05 itself was quick: VCC to 5V, GND to GND, TXD/RXD to a spare hardware UART on the Mega (Serial1, keeping USB free for debugging). Pairing over Bluetooth from Windows took a few tries and a full Bluetooth-stack restart, but eventually succeeded. Two COM ports showed up — one labeled "Incoming," one "Outgoing" — and from there it should have just been a matter of opening a terminal and watching data flow.

Instead, that's where the real debugging began.

## Garbage in, garbage out

The first real test — a simple echo, typing into a serial terminal and watching it come back — produced text like `Hel█l█o █Wo█rl█d█`. Readable enough to know *something* was working, corrupted enough to know it wasn't right.

The obvious first suspect, and a genuinely reasonable one: **voltage level mismatch**. The Mega's TX pin outputs a full 5V logic swing, while the HC-05's RXD input is a 3.3V part. Feed 5V into a 3.3V input long enough and, depending on the specific module, you risk either flaky communication or actual damage to the chip. This is a well-documented, real concern with HC-05 modules in general — plenty of tutorials and teardown analyses confirm it.

So the debugging effort pointed there next.

## A whole afternoon on diode topology

Without any resistors on hand, the instinct was to solve the voltage problem with parts already in the kit — a handful of 1N4148 signal diodes.

The first proposal: put a single diode in series, oriented so its forward voltage drop shaved 5V down toward something closer to 3.3V. Sound in principle — a forward-biased silicon diode drops roughly 0.6-0.7V, so a couple in series gets into the right neighborhood.

Then came a more elaborate counter-proposal: orient the diode the *other* way — cathode toward the Mega — reasoning that the HC-05's RXD pin had an internal pull-up resistor that would passively hold the line high, letting the diode act as a one-way "check valve" that only needed to pull the line low, not shift it. This is a real, valid circuit technique in general. The problem was the load-bearing assumption underneath it: does this specific pin actually have an internal pull-up?

It didn't. A search turned up the manufacturer's own documentation stating plainly that the HC-05's RXD pin has no internal pull-up at all, and that a real circuit relying on this line needs one supplied externally if the driving side doesn't provide it. The whole cathode-toward-Mega theory rested on a feature that doesn't exist on this chip.

The next idea — a clamping diode shunting excess voltage off to the HC-05's own 3.3V rail rather than sitting in the main signal path — was cleaner in concept, until someone (correctly) pointed out that without a current-limiting resistor anywhere in that clamp path, a forward-biased diode presents very little resistance, and the Mega's pin driver could end up dumping more current into that 3.3V rail than either the pin driver or the HC-05's own regulator was rated to handle. A real risk, correctly caught before it got wired up.

By the end of this stretch, a genuine search for "is there a trusted diode-only method for this" turned up a clear, consistent answer across every credible source: no. Every serious writeup on interfacing a 5V microcontroller with an HC-05 recommends the same thing — a simple two-resistor voltage divider, or a proper bidirectional level-shifter IC. Diodes, in any of the topologies tried, don't appear anywhere in the standard playbook for this specific problem.

## The test that should have settled it sooner

Deciding not to spend more money on resistors, the fallback was to test empirically rather than theoretically: wire the HC-05's TXD and RXD together directly, bypassing the Mega entirely, and confirm the radio itself worked in a pure self-loop. It did — clean, no garbage at all. Good news, and a useful data point: the module itself was healthy.

Then, switching from SoftwareSerial (bit-banged, software-timed) to the Mega's actual hardware Serial1 — reasoning that SoftwareSerial's known timing imprecision at higher baud rates might be a contributing factor — produced a *different* kind of corruption than before: characters doubling up, rather than random noise. Different symptom, still broken.

At this point the going theory was some combination of voltage marginality and residual timing sensitivity, with the actual fix still out of reach without a resistor kit.

## The test that actually mattered

The turning point came from isolating one variable that had been quietly inconsistent the whole time: **baud rate**. An earlier test at 9600 baud (the HC-05's textbook factory default) had actually produced *worse* garbage than 19200 — a result that got explained away as evidence the module must have been reconfigured to 19200 by whoever set it up before, and that assumption stuck for the rest of the session.

It was wrong. Once the firmware and the terminal were both explicitly set to 9600 — genuinely matched this time, on hardware Serial1 rather than SoftwareSerial — "Hello World" came back perfectly clean. No garbage, no duplication, no missing characters.

The earlier "9600 is worse" result had been run through SoftwareSerial, which has its own independent timing reliability problems at any baud rate under load. That test was quietly comparing two different variables at once — a baud mismatch *and* a software-timing issue — and the conclusion drawn from it (that 19200 must be correct) was backwards. Once isolated on hardware Serial1, the actual correct rate was obvious and had been available the entire time.

## No diodes needed after all

Every piece of the diode investigation — the series drop, the pull-up-dependent check valve, the clamp circuit, the current-limiting concern that correctly killed the clamp idea — turned out to be solving a problem that was never actually there. Direct-wire, no resistors, no diodes, 9600 baud, hardware Serial1: completely clean.

## Validating the real pipeline

With the link confirmed, the next step was closing the loop on the actual telemetry format — not just plain text, but the real 46-byte binary `TelemetryPacket` struct, CRC-32 and all, streamed from the Mega's firmware straight into the Python `SerialBridge` used throughout the rest of the project.

One more real fix was needed before this worked cleanly: the original firmware had been configured to send packets at 100Hz, a rate carried over from earlier USB-based testing. At 9600 baud, with a 46-byte packet, the actual serial link can carry at most about 20 packets per second — 100Hz would have meant trying to push nearly five times more data than the channel could physically hold, which would have looked exactly like a fresh mystery corruption bug if it hadn't been caught with a quick bandwidth calculation first. Dropping the rate to 15Hz brought it safely under that ceiling, with the physics engine needing zero changes to accommodate it, since it already computes its own timestep dynamically from each packet's timestamp rather than assuming a fixed rate.

The result: twenty real packets, received cleanly, zero corrupted, CRC valid on every one, timestamps advancing exactly as expected, measured rate landing right around the target. The only unremarkable part of the output was the sensor data itself — placeholder zeros, since the GY-87 isn't soldered into a stable connection yet and its initialization is expected to fail until it is.

## What actually mattered

The honest lesson here isn't "voltage mismatches aren't real" — they are, and the sources consulted along the way were genuinely correct about HC-05 modules in general. The lesson is narrower and more useful: when two things that are supposed to match (a transmitter's configured rate and a receiver's expected rate) haven't been verified to actually match, that mismatch will produce symptoms that look exactly like more exotic, more interesting-sounding problems — voltage marginality, timing jitter, electrical noise — and it's very easy to spend real effort solving those instead, because they're more intellectually satisfying to reason about than "did you check the baud rate."

The fix, once found, cost nothing and needed no additional parts. The radio and the stepper motor are now both fully validated. Two circuits down, an IMU solder joint and a baseplate away from the whole FlatSat coming together.

---
*Previous: [It Works — Smooth Rotation From 30°/s to 450°/s](./09-it-works.md)*
