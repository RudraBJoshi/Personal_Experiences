"""core/gyrorest.py - is the gyro's zero point sane while the plate is standing still?

Found 2026-11-20: after a battery swap the Mega's gyro read a constant +21.4 dps on a STOPPED plate (the
firmware zeroes the gyro at power-up and assumes the plate is still; it was not). Every reading afterwards is
off by that amount - a 30 dps spin showed up as 8.6 dps - and the reported attitude rotates on a plate that
is not turning. The detector's own gyro-vs-attitude residual cannot see it (both are wrong the same way); only
the magnetometer cross-check disagreed.

Found 2026-12-22: a much smaller bad zero (1.2-1.5 dps) slipped past the original 3 dps limit after two battery
swaps and spoiled the mag-vs-gyro check for 27 trials. The limit is now DEFAULT_LIMIT_DPS (0.5 dps).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence, Tuple

OK, OFFSET, MOVING, TOO_FEW = "ok", "offset", "moving", "too_few"

# Largest stopped-plate bias (deg/s) that still counts as a good zero point. A healthy zero reads 0.07-0.19 dps.
# On 2026-12-22 two battery swaps left the zero off by 1.24 and 1.46 dps; the old limit of 3 dps passed both, and
# 27 of 80 trials ran with a constant gyro offset (only the mag-vs-gyro check noticed). 0.5 sits between the two.
DEFAULT_LIMIT_DPS = 0.5


@dataclass
class RestResult:
    verdict: str
    bias_dps: float            # length of the mean gyro vector, deg/s
    noise_dps: float           # total scatter around that mean, deg/s
    mean_dps: Tuple[float, float, float]
    n: int

    @property
    def dominant_axis(self) -> str:
        return "xyz"[max(range(3), key=lambda i: abs(self.mean_dps[i]))]


def judge(samples_rad_s: Sequence[Sequence[float]], limit_dps: float = DEFAULT_LIMIT_DPS, noise_dps: float = 1.0,
          min_samples: int = 10) -> RestResult:
    """samples: gyro vectors (rad/s) taken while the plate should be stopped.
    OFFSET  = a large, steady rotation rate on a stopped plate (a bad zero point).
    MOVING  = big and noisy: somebody is turning the plate, no verdict possible."""
    n = len(samples_rad_s)
    if n < min_samples:
        return RestResult(TOO_FEW, 0.0, 0.0, (0.0, 0.0, 0.0), n)
    deg = [[math.degrees(v) for v in s] for s in samples_rad_s]
    mean = [sum(row[i] for row in deg) / n for i in range(3)]
    var = sum(sum((row[i] - mean[i]) ** 2 for i in range(3)) for row in deg) / n
    bias = math.sqrt(sum(m * m for m in mean))
    noise = math.sqrt(var)
    if bias <= limit_dps:
        verdict = OK
    elif noise < noise_dps:
        verdict = OFFSET
    else:
        verdict = MOVING
    return RestResult(verdict, bias, noise, (mean[0], mean[1], mean[2]), n)
