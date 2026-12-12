"""plot_characterization.py - graphs + summary table for a characterize.py data folder.

    python plot_characterization.py data/characterization_<time> [--frame sensor|body|both]

Needs matplotlib (pip install matplotlib). Writes PNGs and summary.csv into the same folder:
  <test>_<frame>.png  : gyro (deg/s) and magnetometer (counts), X / Y / Z columns, 5 runs overlaid
  summary.csv         : per run  - static: mean/std per axis; dynamic: steady-state mean/std;
                                  easing: seconds from the STOP command until the plate is at rest
Time axis: static = seconds from start; dynamic = seconds from the SPIN command; easing = seconds
from the STOP command (0 = command sent), so the five runs line up.
"""
import argparse, csv, glob, os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e"]
REST_DPS = 2.0     # "at rest" threshold for the easing time, deg/s


def load(path):
    with open(path) as f:
        r = csv.reader(f); head = next(r); rows = list(r)
    col = {h: i for i, h in enumerate(head)}
    ph = np.array([x[col["phase"]] for x in rows])
    def c(name): return np.array([float(x[col[name]]) for x in rows])
    return head, ph, c


def align_time(test, ph, t):
    if test == "dynamic":
        i = np.where(ph == "ramp")[0]
    elif test == "easing":
        i = np.where(ph == "stopping")[0]
    else:
        return t - t[0]
    return t - t[i[0]] if len(i) else t - t[0]


def easing_time(ph, t, gz):
    """seconds from the first 'stopping' sample until |body gyro z| first stays under REST_DPS."""
    i = np.where(ph == "stopping")[0]
    if not len(i):
        return None
    t0 = t[i[0]]
    for k in range(i[0], len(t)):
        if np.all(np.abs(gz[k:min(k + 3, len(gz))]) < REST_DPS):
            return round(float(t[k] - t0), 3)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--frame", default="both", choices=["sensor", "body", "both"])
    a = ap.parse_args()
    frames = ["sensor", "body"] if a.frame == "both" else [a.frame]
    summary = []
    for test in ("static", "dynamic", "easing"):
        files = sorted(glob.glob(os.path.join(a.folder, f"{test}_run*.csv")))
        if not files:
            continue
        data = [load(f) for f in files]
        for frame in frames:
            g = ["gyro_%s_dps", "body_gyro_%s_dps"][frame == "body"]
            m = ["mag_%s", "body_mag_%s"][frame == "body"]
            fig, axs = plt.subplots(2, 3, figsize=(15, 7), sharex=True)
            for k, (head, ph, c) in enumerate(data):
                t = align_time(test, ph, c("t_s"))
                for j, ax_ in enumerate("xyz"):
                    axs[0, j].plot(t, c(g % ax_), color=COLORS[k % 5], lw=1.0, label=f"run {k + 1}")
                    axs[1, j].plot(t, c(m % ax_), color=COLORS[k % 5], lw=1.0)
            for j, ax_ in enumerate("xyz"):
                axs[0, j].set_title(f"gyro {ax_.upper()} ({frame} frame)")
                axs[1, j].set_title(f"magnetometer {ax_.upper()} ({frame} frame)")
                axs[0, j].set_ylabel("deg/s"); axs[1, j].set_ylabel("counts")
                axs[1, j].set_xlabel({"static": "time since start (s)", "dynamic": "time since SPIN command (s)",
                                      "easing": "time since STOP command (s)"}[test])
                for r in (0, 1):
                    axs[r, j].grid(alpha=0.3)
                    axs[r, j].ticklabel_format(useOffset=False, style="plain", axis="y")
                lo, hi = axs[0, j].get_ylim()          # keep a flat gyro trace readable: at least 1 deg/s tall
                if hi - lo < 1.0:
                    mid = (hi + lo) / 2
                    axs[0, j].set_ylim(mid - 0.5, mid + 0.5)
            if test == "easing":
                for r in (0, 1):
                    for j in range(3):
                        axs[r, j].set_xlim(-3, 8)
            axs[0, 0].legend(loc="best", fontsize=8)
            fig.suptitle(f"{test} test, {len(data)} runs overlaid  [{os.path.basename(a.folder.rstrip('/\\\\'))}]")
            fig.tight_layout()
            out = os.path.join(a.folder, f"{test}_{frame}.png")
            fig.savefig(out, dpi=130); plt.close(fig)
            print("wrote", out)
        for k, (head, ph, c) in enumerate(data):
            run = k + 1
            t = c("t_s")
            if test == "static":
                m_ = ph == "static"
                for ax_ in "xyz":
                    for nm, key in (("gyro", f"gyro_{ax_}_dps"), ("mag", f"mag_{ax_}")):
                        v = c(key)[m_]
                        summary += [(test, run, f"{nm}_{ax_}_mean", v.mean()), (test, run, f"{nm}_{ax_}_std", v.std())]
            elif test == "dynamic":
                m_ = ph == "steady"
                for ax_ in "xyz":
                    for nm, key in (("gyro", f"gyro_{ax_}_dps"), ("mag", f"mag_{ax_}")):
                        v = c(key)[m_]
                        summary += [(test, run, f"steady_{nm}_{ax_}_mean", v.mean()), (test, run, f"steady_{nm}_{ax_}_std", v.std())]
            else:
                et = easing_time(ph, t, c("body_gyro_z_dps"))
                summary.append((test, run, "stop_to_rest_s", et if et is not None else float("nan")))
                m_ = ph == "steady"
                if m_.any():
                    summary.append((test, run, "top_speed_body_gz_dps", c("body_gyro_z_dps")[m_].mean()))
    with open(os.path.join(a.folder, "summary.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["test", "run", "metric", "value"])
        for r in summary:
            w.writerow([r[0], r[1], r[2], f"{r[3]:.4f}"])
    print("wrote", os.path.join(a.folder, "summary.csv"))
    for r in summary:
        if r[2] in ("stop_to_rest_s", "top_speed_body_gz_dps"):
            print(f"  {r[0]} run {r[1]}: {r[2]} = {r[3]:.3f}")


if __name__ == "__main__":
    main()
