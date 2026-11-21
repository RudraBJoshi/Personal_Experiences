# A Rigorous Bug Audit — 15 Bugs, All Fixed

**Part 3 of a build log for GSDSEF 2027**

## Why audit code that's already passing tests?

Passing tests only prove the things you thought to test. Silent failures — a counter that never increments, a `reset()` that forgets to clear one field — don't fail loudly. They just quietly produce wrong numbers, which is worse than a crash, because a crash gets noticed.

So before trusting any of this pipeline for actual science-fair-grade experiments, every file got read end-to-end, line by line, looking specifically for the kind of bug that *wouldn't* show up in a normal test run.

## What turned up

**Stale documentation.** The packet docstring still said "40 bytes" from an earlier draft of the schema — harmless on its own, but the kind of thing that causes real confusion later if anyone (including future-me) trusts the comment over the code.

**Silent statistics.** `SerialBridge`'s corrupt-packet counter and discarded-byte counter were both wired up in the dataclass but never actually incremented anywhere in the streaming loop. The bridge could be silently eating corrupted packets for an entire experiment run and the stats would report a perfectly clean 0% corruption rate the whole time.

**Incomplete resets.** Both the EKF and the anomaly detector had `reset()` methods that didn't fully reset. The EKF's `reset()` cleared the quaternion state but left `_mag_ref` (the reference magnetic field vector) untouched — meaning a "fresh" EKF for a new experiment trial would silently carry over calibration from the *previous* trial. The anomaly detector's `reset()` cleared the CUSUM statistic but left the accumulated alert history sitting there, which would corrupt any per-trial metric that assumed a clean slate.

**A metric that measured the wrong thing.** `false_positive_rate` was actually computing *total alert rate* (triggered ÷ total), not false-positive rate (false alarms ÷ true negatives). Those numbers coincide only when there are zero true attacks in the window — which is exactly the condition under which nobody would have noticed the bug, since it was only ever exercised during clean-data testing.

**Off-by-one timing bugs in the attack injector.** The drift attack's very first packet passes through completely unmodified (there's no "previous timestamp" yet to compute an offset from) — but the stats code was still incrementing `packets_spoofed` for that packet. Small, but it meant per-mode packet accounting was wrong from packet one, every single trial.

**A classic falsy-zero bug.** `if not self.stats.attack_start_ts:` looks reasonable until you remember that `0` is falsy in Python. If an attack started at exactly `t=0ms` (which happens constantly in a simulated environment), the check kept re-triggering as "not yet recorded" on every subsequent packet, continuously overwriting the actual attack start time until the timestamp finally ticked past zero. Fixed with an explicit sentinel flag instead of relying on truthiness.

**Wrong onset timing in the experiment harness.** This one was quietly serious. The 30-trial harness was supposed to inject each attack at a *randomized* onset between 1000–3000ms into the test phase — but the onset calculation used the raw random offset as an *absolute* timestamp, without accounting for the fact that the simulator's clock had already advanced through 300 training packets before the test phase even began. The randomization was essentially meaningless; attacks were triggering on the very first test packet almost every time, regardless of the intended onset delay.

**Latency computed against the wrong reference.** Detection latency was calculated as `first_alert_timestamp − onset_offset_ms`, but `onset_offset_ms` was the *relative* random offset, not the actual absolute time the attack began. Every latency number in every experiment would have been wrong by roughly the length of the training phase — off by seconds, not milliseconds, which for a system reporting latencies in tens or hundreds of milliseconds is a massive systematic error.

**Training on the wrong distribution.** The main pipeline's `_train()` method hardcoded `motion="spin_z"` for generating clean training data, regardless of what motion profile the live pipeline was actually configured to use. If the pipeline were ever run with a different profile, the anomaly detector would be tuned against a distribution that didn't match what it would actually see in production.

**A flag that lied about training success.** `_trained` was set to `True` unconditionally after the training block ran — even in the (admittedly unlikely) case where the training loop produced zero residuals, which would leave the detector completely untrained while the rest of the system proceeded as if everything were fine.

## The theme

Almost none of these are exotic bugs. They're the boring, structural kind: a reset that doesn't reset everything, a counter that's declared but never touched, a timestamp comparison that assumes zero is never a valid value. Every one of them would have quietly corrupted real experimental results — wrong false-positive rates, wrong latency numbers, cross-contaminated state between trials — without ever throwing an error or failing a test.

23 tests, all still green after every fix. But the tests were never going to catch these on their own; they only caught them once someone went looking specifically for what a test *wouldn't* catch.

---
*Next: [The Jacobian, the ½ Factor, and Getting the Math Actually Right](./04-jacobian-review.md)*
