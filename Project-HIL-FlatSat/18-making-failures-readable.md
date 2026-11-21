# Making Failures Readable — Error Codes, a Control Screen, and a Logo

**Part 18 of a build log for GSDSEF 2027**

## A failure that explained nothing

On November 20 a run stopped at launch with this line:

```
could not open port 'COM4': PermissionError(13, 'A device attached to the system is not functioning.', None, 31)
```

It looks like a software bug or a permissions problem. It was neither. COM4 is the *outgoing* Bluetooth port for the plate's HC-05 radio (COM3 is the incoming one). Windows only brings the Bluetooth link up when something opens the port, and the first open after the plate has been off often fails with exactly this error. A direct test from Python then opened the port without trouble.

Finding that out took a PowerShell listing of the ports and a hand-written test. The lesson wasn't "remember this error". It was that the software should have told the person.

## Three sets of codes

The system now sorts every failure into one of three groups, each with its own code prefix and process exit code:

| Set | Prefix | Exit code | Meaning |
|---|---|---|---|
| Disconnected | DC | 30 | a link or device can't be reached |
| Hardware | HW | 10 | reachable, but not behaving |
| Software | SW | 20 | our code, files or arguments |

A failure produces one coded line and a second line saying what to do. For the Bluetooth case it reads `[DC-102] Bluetooth link is down` followed by a fix: check the 9 V battery, check the radio's LED, power-cycle the plate, wait ten seconds, try again.

Some codes and where they come from:

- **DC-201**: no valid packet for 5 seconds mid-run. A watchdog counts the time since the last good packet and restarts its timer after the program finishes handling each one, so a slow program never trips it by itself.
- **DC-301**: the motor controller opened but doesn't answer.
- **HW-101**: the motor was commanded but the gyro shows almost no rotation. It watches the *raw* gyro (before any simulated attack is applied), so a spoofed gyro can't hide a stopped plate. This is the case that cost time earlier when a motor wire had come loose.
- **HW-201**: more than 5% of packets fail their checksum, which usually means a loose connector or a weak battery.
- **SW-xxx**: missing baseline file, a bad flag combination, training with no data, and a catch-all that prints the traceback first.

The log colours the tags too, so a coded line stands out in a scrolling terminal. The full table lives in the project's `error_codes.md`.

## One screen to run it all

By now the project had a dozen scripts, each with its own arguments. A master screen, **TERMINUS**, runs them from a numbered menu:

- live monitoring, with and without each simulated attack
- the characterization and baseline recording
- diagnostics: gyro bias, spin truth, magnetometer axis test, raw IMU
- settings (ports, spin rate, baud) saved between sessions
- a port list showing what Windows actually sees

Before any hardware run it checks that the ports it will use exist, and when a run ends it names the category: "DISCONNECTED error (DC-xxx, see the line above)". The attack options ask for confirmation, because live attack trials wait for science-fair review approval.

Later additions came from use: an `e` key that lists the error codes, an `m` option that probes the motor controller's port, and an `r` key that stops TERMINUS and restarts it from the newest files (after checking that the new files compile, so a typo can't leave the screen dead).

## The logo

TERMINUS also got a logo. The idea was an ASCII picture of the Earth with a satellite circling it, coloured so that it reads at a glance.

The first coloured version had random-looking islands, which wasn't the Earth. The dead space under the satellite in the original art was supposed to be Africa. So the continents are now derived from the art itself: the sparse region of the picture becomes the land mask, a smoothing step joins fragments, and each land character is coloured with a gradient from brown to green. The characters themselves carry the colour, with no background highlight. It adapts to the terminal width and has a plain mode that prints the original art unchanged.

<!-- photo: TERMINUS logo in the terminal -->

## What this stage taught

- **Spend the effort where the person is blocked.** The error code system wasn't about elegance. It was about not needing a PowerShell session to learn that a Bluetooth link was down.
- **Classify by what the person should do.** "Disconnected", "hardware" and "software" are three different next steps.
- **Make the tool diagnose itself.** Every diagnostic script that was written by hand during a failure ended up as a menu entry afterwards.

## What's next

Two failures got through all of this on the same evening, and neither raised an error.
