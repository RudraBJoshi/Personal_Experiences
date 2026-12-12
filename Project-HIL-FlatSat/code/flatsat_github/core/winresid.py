"""core/winresid.py - windowed attitude residual.

Why this exists
---------------
PhysicsEngine integrates the gyro on the host and never pulls the prediction back toward the reported
attitude.  The Mega builds its quaternion from every internal gyro sample, while the host sees ONE gyro
sample per packet, so each step differs by a small random amount (about 0.14 deg on the clean 2026-11-20
run).  Those errors add up like a random walk: the plain residual climbed from 0 to about 1.9 deg over two
minutes on a perfectly clean run, so a detector trained on the first 20 s alarmed constantly afterwards.

The windowed residual compares how far the two attitudes TURNED over the last `window` packets instead of
comparing their absolute values.  Both turns are taken in the BODY frame, conj(q_old) (x) q_now:

    d_pred = conj(q_pred(k-W))  (x)  q_pred(k)        rotation the host predicts over the window
    d_rep  = conj(q_rep(k-W))   (x)  q_rep(k)         rotation the sensor reports over the window
    residual_W = angle between d_pred and d_rep

so a clean run gives a stationary residual (it can only collect about W steps of noise), while a frozen
or spoofed attitude still opens a gap that grows by about (rate x dt) per packet.

The frame matters.  The first version used q_now (x) conj(q_old), which is the same rotation seen from the
WORLD frame; the plate spins about its z axis, so any accumulated x/y offset between the two attitudes was
rotated by the window's own turn (about 20 deg) instead of cancelling, and the residual still wandered
(first live run with it: 501 false alerts in 1,889 packets, window means 0.24 to 0.68 deg).  In the body
frame the same run stays at 0.19 to 0.23 deg.  Both versions are identical when the only error is about
the spin axis, which is why a z-only synthetic test cannot tell them apart (see tests).

Until `window` packets have arrived the window starts at the first packet, so it behaves like the plain
residual measured from the start of the run.  window = 0 keeps that behaviour forever (an unbounded
residual that only differs from the old one by the first step's error).

It depends only on the PhysicsResult fields predicted_q / reported_q / initialized.
"""
from collections import deque

import numpy as np

from core.physics import quat_conjugate, quat_mult, quat_normalize, quat_angular_distance_deg

DEFAULT_WINDOW = 10          # packets (~0.67 s at 15 Hz)


class WindowedResidual:
    def __init__(self, window: int = DEFAULT_WINDOW):
        if int(window) < 0:
            raise ValueError(f"window must be >= 0, got {window!r}")
        self.window = int(window)
        self._buf: deque = deque(maxlen=(self.window + 1) if self.window else None)
        self._anchor = None            # window == 0: the first (pred, rep) pair, kept forever

    def update(self, result) -> float:
        """Feed one PhysicsResult; returns the windowed residual in degrees."""
        if not result.initialized:
            return 0.0
        pred = np.asarray(result.predicted_q, dtype=float)
        rep = np.asarray(result.reported_q, dtype=float)
        if self.window == 0:
            if self._anchor is None:
                self._anchor = (pred.copy(), rep.copy())
            old_p, old_r = self._anchor
        else:
            self._buf.append((pred.copy(), rep.copy()))
            old_p, old_r = self._buf[0]
        d_pred = quat_normalize(quat_mult(quat_conjugate(old_p), pred))
        d_rep = quat_normalize(quat_mult(quat_conjugate(old_r), rep))
        return float(quat_angular_distance_deg(d_pred, d_rep))

    def reset(self):
        self._buf.clear()
        self._anchor = None
