"""tune_baseline.py - fit mag virtual-Z, mag-vs-gyro CUSUM and accel Y/Z bias from dynamic runs.

    python tune_baseline.py data/characterization_*/dynamic_run*.csv --out baseline.json
"""
import argparse, glob, json, sys
from core import baseline


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", help="dynamic run CSVs (globs ok)")
    ap.add_argument("--out", default="baseline.json")
    ap.add_argument("--far", type=float, default=0.05, help="false-alarm probability per run")
    ap.add_argument("--autocal", type=float, default=15.0,
                    help="seconds of steady spin used to refit offset/amplitude per run (must match main.py "
                         "--mag-autocal); 0 = use the pooled fit")
    a = ap.parse_args(argv)
    paths = sorted({p for g in a.files for p in (glob.glob(g) or [g])})
    runs = [baseline.load_run(p) for p in paths]
    res = baseline.tune(runs, a.far, autocal_s=a.autocal)
    res["sources"] = paths
    json.dump(res, open(a.out, "w"), indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "sources"}, indent=1))
    for w in res["warnings"]:
        print("WARNING:", w, file=sys.stderr)
    return res


if __name__ == "__main__":
    main()
