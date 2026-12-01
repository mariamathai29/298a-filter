import json
import os
import sys
from glob import glob

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cases                    # noqa: E402
import gl_set                   # noqa: E402
from analyse_plan import db, smooth   # noqa: E402

RUNS = gl_set.RUNS
STRIDE = {4000: 10, 8000: 20, 12000: 30}


def smooth_split(x, at):
    # split across path changes
    edges = [0] + [a for a in at if 0 < a < len(x)] + [len(x)]
    return np.concatenate([smooth(x[a:b]) for a, b in zip(edges, edges[1:])])


def load(stage, case):
    # load each type of run
    for path in sorted(glob(os.path.join(RUNS, stage, f"{case}_s*.json"))):
        if path.rsplit("_s", 1)[0].endswith(case):
            with open(path) as fh:
                yield json.load(fh)


def plant(d):
    # identify plant taps
    job = d["job"]
    h = np.tile(np.array(job["h"][:4], float), (len(d["weights"]), 1))
    if "h2" in job:
        h[job["change"]:] = job["h2"][:4]
    return h


def changes(d):
    return [d["job"]["change"]] if "h2" in d["job"] else []


def nmsd_db(d):
    h = plant(d)
    w = np.array(d["weights"], float) / 4096
    return db(smooth_split(np.sum((w - h) ** 2, axis=1) / np.sum(h ** 2, axis=1), changes(d)))


def err_db(d):
    """Error power e[n]^2 in dBFS (smoothed)."""
    e = np.array([f[1] for f in d["frames"]], float) / 128
    return db(smooth_split(e ** 2, changes(d)))


def cancel_db(d):
    job = d["job"]
    s = np.array(cases.ic_signal(job))
    r = np.array([p[1] for p in d["pairs"]], float) / 128
    e = np.array([f[1] for f in d["frames"]], float) / 128
    at = [job["change"]] if job.get("path_change") else []
    if "freeze" in job:
        at.append(job["freeze"])
    at = sorted(at)
    return db(smooth_split((r - s) ** 2, at)) - db(smooth_split((e - s) ** 2, at))


def r1(a):
    return [None if v is None or not np.isfinite(v) else round(float(v), 1) for v in a]

### IDENTIFY MEDIAN SEEDS for plots

def curve(stage, case, fn):
    """Median and 10-90 % band over the seeds, every STRIDE samples."""
    ys, n = [], None
    for d in load(stage, case):
        y = fn(d)
        ys.append(y)
        n = len(y)
    st = STRIDE[n]
    a = np.array(ys)[:, ::st]
    p10, p50, p90 = np.percentile(a, [10, 50, 90], axis=0)
    return {"stride": st, "n": n, "seeds": len(ys), "med": r1(p50), "p10": r1(p10), "p90": r1(p90)}


def metrics(stage):
    with open(os.path.join(RUNS, stage, "metrics.json")) as fh:
        return json.load(fh)


# The typical run of a case (median_seed): the main result, then the tie-break
TYPICAL = {"sysid": ("nmsd_db", "t20"),            # final NMSD; time to -20 dB
           "ic": ("cancel_db", "t20"),             # settled cancellation; time to 20 dB
           "s3": ("nmsd_db", "relearn20"),         # final NMSD; time to -20 dB after the plant change
           "i2": ("adapt_db", "relearn20")}        # settled after the change; time to 20 dB after it


def _dist(r, k, c, rel=False):
    """Distance of run r to the median of metric k over its case c (rel: as a
    fraction of the median). 0 if no run of the case has a value (no
    information); 1e6 if this run has none but others have."""
    if "median" not in c[k]:
        return 0.0
    if r.get(k) is None:
        return 1e6
    d = abs(r[k] - c[k]["median"])
    return d / abs(c[k]["median"]) if rel and c[k]["median"] else d


def typical_seed(pairs):
    """The seed of the typical run of one or more cases, given as (stage, case)
    pairs: one seed for all panels of a figure. It is the seed with the
    smallest sum, over the cases, of the distances to the median of the main
    result (to 0.01 dB); of those, the smallest sum of the distances to the
    median time, each as a fraction of that median (TYPICAL). For one case,
    this is the run nearest the median of the main result, then of the time."""
    score = {}
    for stage, case in pairs:
        m = metrics(stage)
        c = m["cases"][case]
        key, tie = TYPICAL[stage if stage in ("i2", "s3") else "sysid" if stage.startswith("s") else "ic"]
        for r in m["runs"]:
            if r["case"] == case:
                a, b = score.get(r["seed"], (0.0, 0.0))
                score[r["seed"]] = (a + _dist(r, key, c), b + _dist(r, tie, c, rel=True))
    return min(score, key=lambda s: (round(score[s][0], 2), score[s][1], s))


def median_seed(stage, case):
    """The seed of the typical run of one case (typical_seed)."""
    return typical_seed([(stage, case)])
