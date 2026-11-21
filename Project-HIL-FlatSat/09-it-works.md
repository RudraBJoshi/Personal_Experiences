# The Stepper Motor Saga, Part Two — Vibration Is Not the Same As Broken

**Part 8 of a build log for GSDSEF 2027**

## Power was flowing. The motor still wasn't spinning.

With the wiring fixed and a fresh A4988 in place, the firmware reported everything correctly — `OK SPIN 30.000` came back from the serial console exactly as expected. And the motor did *something*. It just wasn't rotation. It vibrated in place.

This is where the debugging got genuinely interesting, because "vibrates but doesn't turn" has several completely different root causes, and they don't look distinguishable from the outside.

## Ruling things out, one at a time

**Not a firmware bug.** `STATUS` responded correctly at every step, `SPIN` commands were acknowledged, ENABLE was measurably toggling low when spinning was requested (confirmed with a multimeter, after first ruling out that the multimeter itself was giving unreliable readings — it briefly wasn't, adding a whole side-quest of "is this 0V real or is my meter lying to me").

**Not the current-limit potentiometer, at least not primarily.** The A4988's VR1 trim pot sets the maximum coil current, and it's genuinely important to get right — too low and the motor doesn't have enough torque to move; too high and things overheat. Without a reliable multimeter reading available for a while, this got tuned empirically instead: start turned fully down, increase in small increments, testing between each adjustment. That's a legitimate, if less precise, approach when precision measurement tools aren't cooperating.

**Not exactly what it first looked like at high speed, either.** At higher commanded speeds (100+ deg/s), the *original* firmware jumped straight to the target speed with no ramp-up at all — real physical motors can't do that, and the result was a stall that looked superficially similar to the low-speed vibration. That got fixed by switching from AccelStepper's `runSpeed()` (instant speed, no ramping) to `moveTo()` + `run()` (which respects a configured acceleration curve) — a real and necessary fix, but it turned out not to be the root cause of the *low-speed* vibration, which persisted even after the ramp was fixed.

**Not the smoothing capacitor.** At one point, worth checking: could the 100µF capacitor across VMOT/GND somehow be interfering? No — a capacitor of that size physically can't absorb or redirect the sustained current meant for a motor coil; its only job is smoothing microsecond-scale voltage spikes during switching. Confirmed it wasn't damaged (no bulging, no residue, correct polarity), and moved on.

## The actual answer: two wires from two different coils, wired together as if they were one

A NEMA 17 stepper has two independent coils, and the driver needs each coil's two wires connected to the correct matched A+/A- or B+/B- pin pair. Get that pairing wrong — connect one wire from Coil A together with one wire from Coil B, as if they were a matched pair — and the motor's magnetic field sequence becomes internally inconsistent. Instead of being pulled progressively forward, the rotor gets yanked toward one position, then another, in a way that produces exactly the vibration observed: energy going into the motor, current clearly flowing, but no net rotation.

The motor's product datasheet (17HE19-2004S) listed the wire-to-coil mapping as Black+Blue for one coil and Green+Red for the other — which contradicted the naive assumption (Black+Green, Blue+Red) based on how the four wires happened to be *physically adjacent* in the connector housing. Wire order in a connector reflects however the coils happen to route out of the motor casing during manufacturing — it has no obligation to be intuitive, and datasheets exist specifically because this trips people up constantly.

The only way to be certain, rather than trusting either the datasheet or a visual guess, was a multimeter set to resistance mode, testing all six possible pairs among the four wires. Two pairs read a low, consistent resistance (matching the motor's rated ~1.3Ω per phase) — those are the real coil pairs. The other four combinations read open/infinite, confirming no direct path exists between wires on different coils.

That test confirmed the datasheet exactly: Black+Blue, Green+Red — not Black+Green, Blue+Red as the connector's physical wire order had suggested.

## One swap, and it just worked

Since the four wires were on jumper leads rather than locked into a sealed connector, the fix was simply swapping which A4988 pins two of the wires landed on — no soldering, no cutting into housings, just moving two jumper ends. `SPIN 30` afterward produced smooth, genuine rotation for the first time in the entire debugging session.

## The retrospective lesson

Every earlier fix in this saga — the breadboard current issue, the reverse polarity, VDD vs GND, the DFU mode quirk, the acceleration ramp — was a real, necessary fix. None of them were wasted effort. But none of them were *the* fix either. The actual root cause was sitting one level below all of it, in an assumption about wire pairing that looked completely reasonable (adjacent wires in a connector, surely paired together) and was simply wrong for this specific motor.

The tool that actually resolved it wasn't a more careful reading of documentation, or a cleverer firmware change — it was going back to first principles and measuring continuity directly with a multimeter, rather than trusting any external source (a mental model, a visual guess, even the datasheet, until it was independently confirmed) over a direct physical measurement of the actual hardware in hand.

---
*Next: [It Works — Smooth Rotation From 30°/s to 450°/s](./09-it-works.md)*
