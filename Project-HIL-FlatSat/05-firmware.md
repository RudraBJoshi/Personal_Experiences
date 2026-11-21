# The Jacobian, the ½ Factor, and Getting the Math Actually Right

**Part 4 of a build log for GSDSEF 2027**

## Why this deserves its own post

Anyone can copy a quaternion kinematics formula off Wikipedia. The point of a science fair project — as opposed to a script that happens to run — is being able to defend every equation under questioning. So before trusting the physics engine with real experimental data, it got a genuinely adversarial math review: verify every claimed identity numerically, check every sign convention, and specifically hunt for the kind of error that's *plausible-sounding* rather than obviously wrong.

## The claim under test

The kinematic Jacobian `J(q)` maps angular velocity into quaternion rate:

```
q̇ = ½ · J(q) · ω

J(q) = [ −qx  −qy  −qz ]
       [  qw  −qz   qy ]
       [  qz   qw  −qx ]
       [ −qy   qx   qw ]
```

with claimed properties `JᵀJ = I₃` and `JJᵀ = I₄ − qqᵀ`.

## The bug: a factor of ½ counted twice

Here's the subtlety. The implementation defines `jacobian(q)` as returning `½ · Ξ(q)` — the ½ is baked directly into the matrix, so the code computes `q̇ = J(q)·ω` with no separate ½ anywhere else. That's a perfectly valid convention.

But the verification function (`jacobian_check`) was still asserting `JᵀJ = I₃` and `JJᵀ = I₄ − qqᵀ` — identities that only hold for the *pure* Ξ matrix, without the ½ folded in. Once the ½ is inside `J`, transposing and multiplying picks up a factor of ½ from *each* of the two matrices in the product:

```
JᵀJ = (½Ξ)ᵀ(½Ξ) = ¼·ΞᵀΞ = ¼·I₃      ← not I₃
JJᵀ = (½Ξ)(½Ξ)ᵀ = ¼·ΞΞᵀ = ¼·(I₄−qqᵀ)  ← not I₄−qqᵀ
```

Verified numerically against a random unit quaternion: the code's own `JᵀJ` came out to a clean `0.25 × I₃`, not `I₃`. The claimed identity in the verification function was simply wrong for the convention the code actually used.

## An even more interesting bug: the wrong reason for the ½

The docstring stated the ½ factor "comes from the double-cover property of quaternions (a 2π rotation in SO(3) = π in S³)." That's a real and true fact about quaternions — but it's not where this particular ½ comes from, and conflating the two is a common and subtle mistake.

The actual origin is much more mundane: it falls out of straightforward differentiation. For a rotation by angle θ about a fixed axis n̂, the quaternion parametrization is:

```
q = [cos(θ/2), sin(θ/2)·n̂]
```

Differentiate `cos(θ/2)` with respect to time and the chain rule hands you a factor of ½ directly, with no topology involved at all:

```
dqw/dt = −½·θ̇·sin(θ/2)
```

Verified this numerically too — computed `q̇` two independent ways (via the Hamilton product formula, and via direct differentiation of the axis-angle parametrization for a pure Z-axis rotation) and confirmed they agree to machine precision. The double-cover property is real, but it's a *topological* fact (`q` and `−q` represent the same rotation) — it doesn't generate a factor anywhere in a differential equation. Two true facts, easy to accidentally merge into one false explanation.

## The integrator: technically inconsistent, practically fine

The original RK4 implementation renormalized the quaternion at *every* intermediate sub-step (k2, k3, k4), not just at the final result. That's a subtle correctness issue: renormalizing mid-step means each `state_derivative()` evaluation happens at a point that's been projected back onto the unit sphere, which technically means you're no longer solving the same differential equation you started with — the projection at every step slightly perturbs the trajectory RK4 is supposed to be following.

For a FlatSat spinning at 30°/s with a 10ms timestep, this makes essentially zero practical difference — the perturbation is far smaller than RK4's own truncation error at that timestep. But it's still worth being correct about, and worth noting for anyone asking hard questions at the fair: renormalize the final result only, evaluate all intermediate slopes in raw ℝ⁴ without projection, and you get the mathematically consistent version of RK4 at no extra cost.

There's also a cleaner option than RK4 altogether: for constant angular velocity over one timestep (a good approximation at 100Hz for a slowly spinning plate), the exact closed-form solution is:

```
q(t+dt) = q(t) ⊗ [cos(|ω|·dt/2), sin(|ω|·dt/2)·ω̂]
```

This is exact (not just 4th-order accurate), cheaper to compute, and — being a rotation composed via quaternion multiplication — automatically stays on the unit sphere with no renormalization needed at all. Verified it against RK4 for the FlatSat's actual operating speed: both landed within floating-point noise of the analytical answer, but the exact solution gets there with a fraction of the arithmetic.

## What actually shipped

- Fixed the verification identities to correctly assert `¼I₃` and `¼(I₄−qqᵀ)` for this convention
- Corrected the docstring's explanation of the ½ factor to point at the actual differentiation, not the unrelated topological fact
- Removed the mid-step renormalization from RK4, keeping it mathematically faithful to what RK4 is supposed to solve
- Added the exact matrix-exponential integrator as the default, since the FlatSat's actual physics (slow, near-constant angular velocity between samples) is exactly the case where it's both correct and cheap

None of this changed what the detector actually catches — the physics was producing reasonable numbers throughout. But there's a real difference between code that happens to work and code you can defend line by line when a judge asks "why ½?" — and now there's a documented, numerically-verified answer to that question sitting in the comments.

---
*Next: [Firmware — Getting an Arduino and a Real IMU Talking](./05-firmware.md)*
