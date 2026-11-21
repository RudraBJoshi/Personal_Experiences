# The Stepper Motor Saga, Part One — When "It's Just Wiring" Isn't

**Part 7 of a build log for GSDSEF 2027**

## The part that was supposed to be easy

Everything about the FlatSat's sensor side — GY-87, HC-05, power bank — turned out to be relatively contained: known pinouts, a well-trodden library ecosystem, tutorials for the exact chips involved. The stepper motor, on paper, looked like the *simpler* half of the hardware: two control wires (STEP, DIR), an enable pin, some microstepping jumpers. It became, by a wide margin, the longest debugging chapter of the entire project.

## First surprise: the breadboard itself

Standard breadboards have internal contacts rated for roughly **1A**. The A4988 driver pushes up to 2A through the motor coils and through VMOT. That's not a "might be a problem eventually" limit — it's a real fire risk, and it announced itself the way you'd expect: a burning smell, caught early enough that nothing was actually damaged, but a clear signal the breadboard's traces couldn't carry the current being asked of them.

The fix was routing the high-current connections — VMOT, motor ground, and all four coil wires — around the breadboard entirely. A few approaches got tried in sequence:

- Ferrule-crimped wire ends with a short trace run (workable for very short runs, marginal for sustained load)
- Bending the A4988's high-current pins upward, out of the breadboard, and connecting female jumpers directly to the bare bent pins (better, but Dupont-style plastic housings turned out to have the *same* 1A-ish rating problem — a second, smaller version of the same mistake)
- **WAGO 221 lever connectors**, rated up to 32A, used for the 12V supply and its associated smoothing capacitor — genuinely solved the current-capacity problem with no soldering required

The general lesson: anything carrying real current (not just logic-level microamps) needs a path that was actually designed to carry it. Breadboards and small connector housings are built for signal wiring, not power delivery, and it's easy to not notice the distinction until something gets hot.

## Second surprise: reverse polarity

At some point in the wiring, 12V(+) ended up landed on what should have been the ground pin — the reverse of the intended connection. Reverse-polarizing a driver chip, even briefly, is exactly the kind of mistake that risks permanently damaging it, and this particular A4988 did end up needing to be swapped for a fresh one from the 5-pack it came in.

Worth noting for anyone doing this for the first time: a hot chip, on its own, isn't automatically a crisis — heatsinks are *supposed* to run hotter than the chip underneath them, since that's literally their job (pulling heat away from the silicon and dissipating it somewhere safer). What matters is whether the *chip itself* is dangerously hot, not the heatsink. But reversed polarity is a different category of problem entirely, and swapping to a known-good chip rather than trying to diagnose a chip that's already seen reverse voltage was the right call.

## Third surprise: VDD is not the same as GND

The A4988 has two logic-side pins that are easy to conflate if you're going quickly: **VDD** (which powers the driver's internal logic circuitry) and **GND**. It's tempting to assume "logic power" means just tying things to ground, but VDD genuinely needs its own connection to 3.3V — separately from the microstepping configuration pins (MS1/MS2/MS3), which *also* need 3.3V but for an entirely different reason (they're read once to configure step resolution, not to power anything).

Two pins, same voltage requirement, completely different jobs — and skipping either one leaves the driver either unpowered or misconfigured, in ways that don't always fail obviously.

## Fourth surprise: Arduino IDE's DFU mode

Unrelated to any of the electrical issues, the Arduino Nano ESP32 kept getting stuck in **DFU (device firmware update) mode** after uploads or power cycles — showing up as an unusable port, refusing to open in Serial Monitor, with an error about not being able to connect to the DFU port. The fix each time was a **double-tap of the physical reset button**, which exits DFU mode and boots the board into its normal sketch. Purely a board-behavior quirk, unrelated to wiring, but it happened often enough during testing that it became a reflexive first troubleshooting step any time the board seemed unresponsive.

## Where things stood

By the end of this stretch: fresh A4988, correct VDD/GND/MS wiring, WAGO connectors for the high-current path, and a Nano that would actually stay connected. The motor could finally be powered up and commanded — which is where the *next* set of surprises started.

---
*Next: [The Stepper Motor Saga, Part Two — Vibration Is Not the Same As Broken](./08-stepper-saga-part2.md)*
