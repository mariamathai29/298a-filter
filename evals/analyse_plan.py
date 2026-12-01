import json
import math
import os
import sys
from glob import glob

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cases                    # noqa: E402
import gl_set                   # noqa: E402

HOLD, SS, WIN = 200, 1000, 64
TS_MARGIN, TS_FALL_DB, TS_DROP_DB = 2.0, 3.0, 10.0   # convergence: within 3 dB (x2) of a final level that no
                                                      # longer falls and is 10 dB below the peak


def db(x):
    return 10 * np.log10(np.maximum(x, 1e-15))


def smooth(x):
    pad = np.pad(np.asarray(x, float), (WIN // 2, WIN - 1 - WIN // 2), mode="edge")
    return np.convolve(pad, np.ones(WIN) / WIN, mode="valid")


def settle(ok):
    """First index from which `ok` holds for HOLD samples, else None."""
    run = 0
    for i, v in enumerate(ok):
        run = run + 1 if v else 0
        if run >= HOLD:
            return i - HOLD + 1
    return None


def convergence(x):
    # determining convergence
    t = x[-SS:]
    if db(t[:SS // 2].mean()) - db(t[SS // 2:].mean()) > TS_FALL_DB:
        return None
    if db(t.mean()) > db(smooth(x).max()) - TS_DROP_DB:
        return None
    return settle(smooth(x) <= TS_MARGIN * t.mean())


def case_name(name):
    return name.rsplit("_s", 1)[0]


def sysid_metrics(d):
    job = d["job"]
    h = np.array(job["h"][:4], float)
    w = np.array(d["weights"], float) / 4096
    e = np.array([f[1] for f in d["frames"]], float) / 128
    nm = np.sum((w - h) ** 2, axis=1) / np.sum(h ** 2)
    snm = smooth(nm)
    return {"t20": settle(snm < 0.01), "t35": settle(snm < 10 ** -3.5),
            "nmsd_db": float(db(nm[-SS:].mean())),
            "nmsd_best_db": float(db(snm.min())),
            "ts": convergence(nm),
            "err_db": float(db(np.mean(e[-SS:] ** 2))),
            "excess_db": float(db(np.mean(e[-SS:] ** 2)) - db(cases.sysid_floor(job)))}


def s3_metrics(d):
    job = d["job"]
    ch, change = job["change"], "h2" in job
    w = np.array(d["weights"], float) / 4096
    e = np.array([f[1] for f in d["frames"]], float) / 128
    k = np.arange(len(w))[:, None]
    h = np.where(k < ch, np.array(job["h"][:4], float), np.array(job.get("h2", job["h"])[:4], float))
    nm = np.sum((w - h) ** 2, axis=1) / np.sum(h ** 2, axis=1)
    after = smooth(nm)[ch:]
    return {"pre_db": float(db(nm[ch - SS:ch].mean())),
            "relearn20": settle(after < 0.01) if change else None,
            "relearn35": settle(after < 10 ** -3.5) if change else None,
            "ts_after": convergence(nm[ch:]) if change else None,
            "nmsd_db": float(db(nm[-SS:].mean())),
            "err_db": float(db(np.mean(e[-SS:] ** 2))),
            "excess_db": float(db(np.mean(e[-SS:] ** 2)) - db(cases.sysid_floor(job)))}


def ic_metrics(d):
    n = d["job"]["n"]
    s = np.array(cases.ic_signal(d["job"]))
    r = np.array([p[1] for p in d["pairs"]], float) / 128
    e = np.array([f[1] for f in d["frames"]], float) / 128
    intf, res = r - s, e - s
    ratio = smooth(res ** 2) / smooth(intf ** 2)
    k = np.arange(n - SS, n)
    ph = np.exp(-2j * math.pi * cases.SIG_FREQ * k)
    E, S = np.sum(e[-SS:] * ph), np.sum(s[-SS:] * ph)
    return {"t10": settle(ratio < 0.1), "t20": settle(ratio < 0.01),
            "cancel_db": float(db(np.mean(intf[-SS:] ** 2)) - db(np.mean(res[-SS:] ** 2))),
            "cancel_best_db": float(-db(ratio.min())),
            "snr_out_db": float(db(np.mean(s[-SS:] ** 2)) - db(np.mean(res[-SS:] ** 2))),
            "sig_gain_db": float(20 * np.log10(abs(E) / abs(S))),
            "sig_phase_deg": float(np.degrees(np.angle(E / S)))}


def i2_metrics(d):
    job = d["job"]
    n, fz, ch = job["n"], job["freeze"], job["change"]
    s = np.array(cases.ic_signal(job))
    r = np.array([p[1] for p in d["pairs"]], float) / 128
    e = np.array([f[1] for f in d["frames"]], float) / 128
    intf, res = r - s, e - s
    ratio = smooth(res ** 2) / smooth(intf ** 2)

    def cancel(a, b):
        return float(db(np.mean(intf[a:b] ** 2)) - db(np.mean(res[a:b] ** 2)))
    change = job["path_change"]
    raises = d.get("raises", [])
    after = ratio[ch:fz]
    m = {"pre_db": cancel(ch - SS, ch),
         "relearn10": settle(after < 0.1) if change else None,
         "relearn20": settle(after < 0.01) if change else None,
         "adapt_db": cancel(fz - SS, fz), "frozen_db": cancel(fz, n)}
    if "control" in job:
        later = [t for t in raises if t >= ch]
        m["detect"] = later[0] - ch if change and later else None
        back = [t for t in d.get("lowers", []) if later and t > later[0]]
        m["lower"] = back[0] - ch if change and back else None
        m["false_raises"] = len([t for t in raises if t < ch or not change])
        m["fast_after"] = int(sum(1 for k, mu in enumerate(d["mu"])
                                  if k >= job["control"]["from"] and mu == job["control"]["fast"]))
    return m


def summarise(values):
    got = [v for v in values if v is not None]
    out = {"n": len(values), "reached": len(got)}
    if got:
        p10, p50, p90 = np.percentile(got, [10, 50, 90])
        out.update(median=float(p50), p10=float(p10), p90=float(p90), mean=float(np.mean(got)))
    return out


def main(stage):
    folder = os.path.join(gl_set.RUNS, stage)
    runs = []
    for path in sorted(glob(os.path.join(folder, "*.json"))):
        if os.path.basename(path) == "metrics.json":
            continue
        with open(path) as fh:
            d = json.load(fh)
        if d["job"]["app"] == "sysid":
            m = s3_metrics(d) if "change" in d["job"] else sysid_metrics(d)
        else:
            m = i2_metrics(d) if "freeze" in d["job"] else ic_metrics(d)
        runs.append({"name": d["job"]["name"], "case": case_name(d["job"]["name"]),
                     "seed": d["job"]["seed"], "mu": d["job"]["mu"], "wall_s": d["wall_s"], **m})
    cases = {}
    for c in sorted({r["case"] for r in runs}):
        rr = [r for r in runs if r["case"] == c]
        keys = [k for k in dict.fromkeys(k for r in rr for k in r)
                if k not in ("name", "case", "seed", "mu", "wall_s")]
        cases[c] = {"mu": rr[0]["mu"], "seeds": len(rr), **{k: summarise([r.get(k) for r in rr]) for k in keys}}
    with open(os.path.join(folder, "metrics.json"), "w") as fh:
        json.dump({"stage": stage, "runs": runs, "cases": cases}, fh, indent=1)

    def f(s, k):
        v = s.get(k)
        if v is None:
            return f"{'-':>22s}"
        if "median" not in v:
            return f"{'never':>22s}"
        miss = "" if v["reached"] == v["n"] else f" [{v['reached']}/{v['n']}]"
        return f"{v['median']:8.1f} ({v['p10']:7.1f}–{v['p90']:7.1f}){miss}"
    keys = list(dict.fromkeys(k for s in cases.values() for k in s if k not in ("mu", "seeds")))
    print(f"{stage}: {len(runs)} runs, {len(cases)} cases. median (10th–90th percentile)")
    print(f"{'case':12s} {'seeds':>5s}  " + "  ".join(f"{k:>22s}" for k in keys))
    for c, s in cases.items():
        print(f"{c:12s} {s['seeds']:5d}  " + "  ".join(f(s, k) for k in keys))


if __name__ == "__main__":
    main(sys.argv[1])
