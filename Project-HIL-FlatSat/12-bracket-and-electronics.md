# Bracket, Foam, and a Breadboard That Quit — Mounting the Electronics

**Part 12 of a build log for GSDSEF 2027**

## Getting the IMU away from the motor

A stepper motor is a magnet with coils. The magnetometer on the GY-87 reads magnetic fields, so the IMU needs to sit well away from the motor. The target was at least 6-7 inches. Putting it on a bracket at a corner of the 10" × 8" plate does that: about 5.7 inches sideways from the shaft, plus height, plus the motor body sitting below the plate, which works out to roughly 7 inches of real distance.

Eddy currents stopped being a factor once the plate became acrylic, but the motor's own magnet and coil fields are still there, and distance is the only thing that fixes that.

## The L-shaped bracket

The bracket is polycarbonate, cut from a standard 8" × 10" sheet (about 0.1 inch thick). The process:

1. Measure and mark two pieces: an upright (the "arm") and a foot.
2. Cut both out with a hand drill. The edges came out uneven.
3. The uneven edges turned out to be useful. The upright has a slot and the foot passes through it, and the rough edges made the joint lock together by friction.
4. Fasten the foot to the plate first with **one nylon screw and a nut**, through a hole drilled in the plate.
5. Glue the upright to the foot with **cyanoacrylate (super glue)**.

Epoxy would have filled gaps better, but cyanoacrylate was what got used. The slot and the rough edges gave the glue a decent mechanical lock to work with.

**Verdict at SPIN 30:** the bracket is pretty sturdy. It doesn't shift, and the IMU's mounting angle stays put. The one thing to watch is that a single screw leaves the foot free to twist slightly. If the mounting angle drifts over many runs, a second screw or a drop of glue at the foot's edge will stop it.

<!-- photo: finished bracket on the plate -->

## The IMU and the foam

The GY-87 sits on the upright with its pins pointing up and the jumper wires coming off the top. It sits on a piece of white foam, with a hole punched through the foam, and the board is **screwed onto the arm** through that hole. All the hardware in the build is nylon, so there's nothing ferromagnetic anywhere near the magnetometer.

One worry going in: soft foam under an IMU lets the board move relative to the plate, which would add lag and noise. The bracket itself stays steady at 30 degrees per second, and a gentle fingertip press on the board is the quick check for the foam.

<!-- photo: IMU on the foam, screwed to the arm -->

## The Arduino

The Mega lies on a piece of foam, with holes punched in the foam to line up with the four mounting holes in the plate. Four nylon screws hold it down. The foam resists as the screws go in, which holds the board tightly and keeps it from rocking.

## Battery pack to 9V

The plate originally carried a 15000 mAh power bank, which is heavy and bulky. It was replaced with a **9V battery through the Mega's barrel jack**, which feeds the Mega's onboard regulator (rated for 7-12 V).

The power source sits on the opposite side of the plate from the bracket, which helps balance it. The HC-05 radio is taped to the plate.

Trade-offs worth recording:

- **Battery life:** a 9V alkaline has only a few hundred mAh, so a run is limited to a couple of hours at best, and the voltage sags as it drains. Below about 6.5 V the Mega's 5 V rail can dip and reset the board. A fresh battery per session is the rule.
- **Steel case:** the 9V's steel can adds a small fixed magnetic offset at the compass. It is on the far side of the plate from the IMU, so it should be minor, but the magnetometer readings are worth watching.
- **Mass:** estimated total spinning mass dropped from roughly 0.75 kg to roughly 0.5 kg, which makes the counterweight smaller or unnecessary.

## The breadboard gives up

The breadboard setup that had carried the logic wiring through the whole stepper saga **broke**. The cause was never worked out, and nobody went looking: when a part is that unreliable, replacing it is faster than diagnosing it.

The board did have a history, though. Back in Part 7, it was the first surprise of the stepper saga: its internal contacts are rated for roughly 1 A, the A4988 can push up to 2 A, and the overload announced itself with a burning smell. The high-current wiring (VMOT, motor ground, and the coil wires) was moved off the breadboard after that. Whether that early overload left some of its contacts worn is a reasonable suspicion, but it is only a suspicion.

The replacement is a **Nano breakout board**, wired with **WAGO connectors**. The external 12 V supply for the motor driver is unchanged and still goes through WAGOs as before.

This also very likely explains an earlier puzzle. While debugging the motor, a continuity test found that D4 (the driver's ENABLE line) had no contact while its neighbors, D3 and D5, were fine. The ENABLE wire was moved to D5 as a workaround, and after the breakout board went in, it moved back to D4 and has worked ever since. The most likely cause was a worn contact in the breadboard, though that was never proven.

<!-- photo: Nano on breakout board with WAGOs -->

## What this stage taught

- **Foam is a good mount for the Mega and a risky one for an IMU.** It needs to be checked, not assumed.
- **Rough edges can help a joint.** The uneven cuts locked the slot and foot together.
- **When hardware flakes out, swap it.** A breadboard that made a signal line unreliable cost more time as a mystery than it would have as a replacement.
- **A battery swap changes more than the battery.** Mass, balance, runtime, and magnetic surroundings all moved with it.

Next: before the first live test, a round of software hardening.
