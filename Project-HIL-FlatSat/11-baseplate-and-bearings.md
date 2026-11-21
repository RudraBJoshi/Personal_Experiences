# Building the Platform — An Acrylic Plate, a Pair of Bearings, and a Shaft That Finally Carries Something

**Part 11 of a build log for GSDSEF 2027**

## The plan changes (again)

The original baseplate was supposed to be aluminum. The sizing work had already been done: a 10" × 8" plate, big enough for the Arduino Mega and a 15000 mAh power bank with room to spare. Then the practical problem showed up. Aluminum sheet in that size was awkward to source at a sane shipping price, while a 10" × 8" sheet of acrylic was easy to get.

So the plate became **acrylic, 10" × 8", about 0.22" thick** (sold as "1/4 inch" — real cast acrylic is usually a little under nominal).

The swap had one pleasant side effect. Aluminum is non-magnetic, so it was never a serious problem for the magnetometer, but it is a conductor, which means spinning past a magnet field induces small eddy currents in it. Acrylic is an insulator. That whole category of worry is simply gone.

<!-- photo: bare acrylic plate -->

## Why 0.22" is enough

Thin acrylic is flexible, and a plate that flexes will wobble. The rough numbers: stiffness scales with the cube of thickness, and acrylic's modulus is roughly 4% of aluminum's. At 1/8", the plate would have been far too floppy. At about 0.22" the estimated tip deflection under the load of the electronics is about 0.006 inch, which is nothing at 30 degrees per second. The plate weighs roughly 0.34 kg by estimate (a figure still worth confirming on a kitchen scale).

## Drilling by hand

No CNC for this part. The process was simple and low-tech:

1. Set the Arduino Mega on the plate where it should live.
2. Mark each mounting hole through the board.
3. Drill the marks with a hand drill.

The motor mounting holes got the same treatment: mark, then drill. One more hole went in for the bracket that carries the IMU (more on that in the next part).

Acrylic is happy to be drilled slowly with light pressure, and unhappy about being hurried or over-tightened, which is worth remembering with every screw that goes into it.

<!-- photo: plate with the three sets of holes -->

## Bearings and the shaft

The original design called for a lazy susan bearing, a 4-inch square one, with the motor underneath. In practice, a **pair of small bearings worked better**, and the lazy susan never went into the build.

The arrangement:

- One bearing sits on top of the plate, one underneath. **The plate is sandwiched between the two bearings.**
- The motor shaft goes through the whole stack and into collars, which were tightened down onto it. That is what physically bolts the plate to the motor.
- A small nut on the end of the shaft is tightened to hold the bearing stack in place.

This does two jobs at once. The bearings carry the weight and the sideways loads of the plate, so the motor shaft only has to deliver torque. And the collars make the drive connection rigid, with no slop between the motor turning and the plate turning, which matters a lot for a project whose whole point is comparing the measured rotation against a physics model.

A rigid coupling like this puts any misalignment straight onto the motor's own bearings, so the check worth doing after tightening is simple: turn the plate by hand through a full rotation and feel for any drag or tick. The finished assembly does run: the plate turns under motor power at 30 degrees per second.

<!-- photo: bearing sandwich on the shaft, with the retaining nut -->

## What this stage taught

- **Easy to source beats ideal on paper.** The aluminum plate was a better material on paper, but the acrylic one was available, cheaper to ship, and good enough once the thickness was checked.
- **Mark through the real part.** Setting the Arduino on the plate and marking its holes in place is more accurate than measuring from a datasheet.
- **A rigid shaft connection needs a hand-turn test.** It costs ten seconds and catches the misalignment that would otherwise strain the motor.

Next up: the bracket that holds the IMU away from the motor, and the electronics.
