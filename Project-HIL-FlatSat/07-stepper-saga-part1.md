# The Parts Arrive, and So Do the First Surprises

**Part 6 of a build log for GSDSEF 2027**

## The order

Parts landed across a few staggered Amazon deliveries: jumper wires and a breadboard first, the GY-87 sensor module on its own truck, A4988 drivers and capacitors the next day, and the heavier items — an official Arduino Mega, a stronger-than-spec'd NEMA 17, standoffs — arriving overnight. Total spend came in right around $130, comfortably inside budget even with some upgrades over the original bill of materials (an official Mega instead of a clone, a 2A-rated motor instead of the originally-planned 1.7A).

One thing conspicuously not on any Amazon truck: the aluminum baseplate itself. That's a hardware-store trip, not an Amazon order — 1/8" aluminum sheet, cut to size, is the kind of thing you want to see and measure in person anyway.

## Sizing the plate

The original proposal specified a 10×10cm plate. In practice, once you account for an Arduino Mega (10.1 × 5.3cm alone), a GY-87, an HC-05, and a breadboard for connections, that's not enough room — components would be crammed edge to edge with the standoffs having nowhere clean to go.

Landed on 20×15cm instead, at 1/8" (3.175mm) aluminum — more rigid than the originally-proposed 2mm sheet, which matters once the plate is actually spinning and you don't want it flexing and throwing off the IMU readings.

## The layout problem nobody mentions in tutorials

With everything sized, the actual component layout turned into a small optimization problem with two competing constraints:

**EMI separation.** A stepper motor's driver switches current at high frequency to achieve microstepping, and that's exactly the kind of changing magnetic field a magnetometer is built to be sensitive to. The IMU needed to sit as far from the motor as the plate geometry allowed — corner placement, roughly 30cm (about 12 inches) from the drive mechanism below.

**Center of mass.** A spinning plate with all its heavy components (Arduino, battery) clustered in one corner wobbles — and that wobble shows up as spurious motion in the very sensor you're trying to get clean readings from. The fix wasn't moving the IMU toward the center (which would undo the EMI separation) — it was adding a small counterweight to balance the *rest* of the mass distribution against it, keeping the plate's overall center of mass near the motor shaft while letting the IMU stay in its EMI-safe corner.

Two constraints that look like they conflict resolve cleanly once you realize they're solved by different components: the IMU's position handles EMI, the counterweight's position handles balance.

## First stumbling block: mounting the Mega

The Arduino Mega turned out to have mounting holes that don't align cleanly with a standard standoff pattern relative to the plate — only 2 of the 4 corner holes ended up usable, and one screw got stuck partway into the third hole and wouldn't back out or push through.

The fix was almost anticlimactic: 3 standoffs in a triangular pattern is actually *more* stable than 4 on a plate that isn't perfectly flat (no risk of a wobbly fourth point), and the stuck screw just got left in place — it wasn't blocking anything, so there was no reason to fight it further.

## Wireless, twice over

Two separate problems, discovered at slightly different points, both solved the same way — with a radio:

**Problem 1: telemetry.** The Mega needs to stream data continuously while spinning, and there's no way to run a USB cable to something that's rotating. An HC-05 Bluetooth module handles this — pairs with the laptop, shows up as a virtual COM port, and `SerialBridge.from_port()` works completely unchanged, just pointed at a Bluetooth port instead of a physical one.

**Problem 2: power.** Same issue, different wire. A 15000mAh 5V power bank plugged into the Mega's USB port solves it — more than enough capacity that low-current shutoff (a common power bank failure mode with light loads) never became an issue.

**Problem 3, less obvious until it came up: level shifting.** The HC-05's RX pin runs at 3.3V logic, while the Mega's TX output swings a full 5V. Technically this calls for a voltage divider — two resistors dropping 5V down to roughly 3.3V — though in practice, direct connection without the divider is extremely commonly done by hobbyists and tolerated fine by the HC-05 for short-duration projects. (A single resistor doesn't actually solve this — it limits current but doesn't shift voltage level, and a capacitor is the wrong component entirely, since capacitors block steady-state DC and would turn a clean serial signal into noise.)

## The motor side needed its own brain

Here's a wiring realization that seems obvious in hindsight but wasn't at first: the Arduino controlling the stepper motor **can't be the same Arduino that's spinning** — the motor driver and the stepper itself are mounted on the *stationary* base below the plate, not on the rotating plate itself. Trying to wire the Mega directly to the motor driver would mean running wires across a rotating joint, which doesn't work.

The fix was a second, independent microcontroller — an Arduino Nano ESP32 — sitting on the stationary base, wired directly (not wirelessly) to a laptop via USB, since it never moves and doesn't need to be wireless at all. Two separate brains, two separate firmware sketches, one shared serial protocol convention.

---
*Next: [The Stepper Motor Saga, Part One — When "It's Just Wiring" Isn't](./07-stepper-saga-part1.md)*
