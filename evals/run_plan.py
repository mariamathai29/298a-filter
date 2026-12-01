# run each test category with the config

import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gl_set                                             # noqa: E402
from cases import H1, H2, LONG_PATH, LONG_PLANT           # noqa: E402  the plants and paths
RUNS = gl_set.RUNS
N = 4000

# The schedules chosen from s1_sched / i1_sched: (from sample, mu_sel)
SYSID_SCHED = [[0, 6], [250, 2]]
IC_SCHED = [[0, 5], [500, 3]]

I1_LONG_N, I1_LONG_MU = 8000, (0, 1, 2)
I2_N, I2_CHANGE, I2_FREEZE = 12000, 4000, 11000
I2_CONTROL = {"block": 50, "from": 1500, "base_blocks": 8, "fast": 5}
I2_CASES = {
    "sched":  None,
    "r3_l15": {"raise_db": 3.0, "lower_db": 1.5, "lower_blocks": 2},
    "r3_l05": {"raise_db": 3.0, "lower_db": 0.5, "lower_blocks": 4},
    "r6_l15": {"raise_db": 6.0, "lower_db": 1.5, "lower_blocks": 2},
    "r6_l05": {"raise_db": 6.0, "lower_db": 0.5, "lower_blocks": 4},
}

S2_CASES = {
    "delay":    {"h": [0.0, 0.0, 0.9, 0.0]},
    "echo":     {"h": [0.6, 0.0, 0.0, 0.3]},
    "long":     {"h": LONG_PLANT[:4], "h_full": LONG_PLANT},
    "coloured": {"h": H1, "colour": 0.9},
    "noise02":  {"h": H1, "noise": 0.02},
    "noise06":  {"h": H1, "noise": 0.06},
    "sine":     {"h": H1, "input": "sine"},
    "multitone": {"h": H1, "input": "multitone"},
    "chirp":    {"h": H1, "input": "chirp"},
}
S3_N, S3_CHANGE = 8000, 4000
S3_CASES = {
    "change": {"h2": H2},
    "nochg":  {},
}
I3_CASES = {
    "hum":      {"interf": "hum"},
    "long":     {"path": LONG_PATH},
    "isr_p10":  {"sig_amp": 0.25 / 10 ** 0.5},
    "isr_m10":  {"v_sigma": 0.3 / 10 ** 0.5},
}


def seeds(n):
    return gl_set.seeds(n)


def stage_jobs(stage, n_seeds, fast=None, slow=None, switches=()):
    if stage in ("s1_sched", "i1_sched"):
        if fast is None or slow is None or not switches:
            sys.exit(f"{stage} needs --fast, --slow and --switch")
        app = {"s1_sched": {"app": "sysid", "h": H1, "colour": 0.0},
               "i1_sched": {"app": "ic", "path_change": False}}[stage]
        return [{"name": f"{stage[:2]}_f{fast}s{slow}at{t}_s{s}", "seed": s, "n": N,
                 "mu": [[0, fast], [t, slow]], **app}
                for t in switches for s in seeds(n_seeds)]
    if stage == "s2":
        return [{"name": f"s2_{c}_s{s}", "app": "sysid", "seed": s, "n": N,
                 "mu": SYSID_SCHED, "colour": 0.0, **v}
                for c, v in S2_CASES.items() for s in seeds(n_seeds)]
    if stage == "s3":
        return [{"name": f"s3_{c}_s{s}", "app": "sysid", "seed": s, "n": S3_N, "mu": SYSID_SCHED,
                 "h": H1, "colour": 0.0, "change": S3_CHANGE, **v}
                for c, v in S3_CASES.items() for s in seeds(n_seeds)]
    if stage == "i3":
        return [{"name": f"i3_{c}_s{s}", "app": "ic", "seed": s, "n": N,
                 "mu": IC_SCHED, "path_change": False, **v}
                for c, v in I3_CASES.items() for s in seeds(n_seeds)]
    if stage == "i2":
        jobs = []
        for c, rule in I2_CASES.items():
            for change in (True, False):
                for s in seeds(n_seeds):
                    j = {"name": f"i2_{c}{'' if change else '_nochg'}_s{s}", "app": "ic", "seed": s,
                         "n": I2_N, "mu": IC_SCHED, "path_change": change, "change": I2_CHANGE,
                         "freeze": I2_FREEZE}
                    if rule:
                        j["control"] = {**I2_CONTROL, **rule}
                    jobs.append(j)
        return jobs
    if stage == "s1_const":
        return [{"name": f"s1_mu{m}_s{s}", "app": "sysid", "seed": s, "n": N,
                 "mu": [[0, m]], "h": H1, "colour": 0.0}
                for m in range(8) for s in seeds(n_seeds)]
    if stage == "i1_const":
        return [{"name": f"i1_mu{m}_s{s}", "app": "ic", "seed": s, "n": N,
                 "mu": [[0, m]], "path_change": False}
                for m in range(8) for s in seeds(n_seeds)]
    if stage == "i1_long":
        return [{"name": f"i1long_mu{m}_s{s}", "app": "ic", "seed": s, "n": I1_LONG_N,
                 "mu": [[0, m]], "path_change": False}
                for m in I1_LONG_MU for s in seeds(n_seeds)]
    sys.exit(f"unknown stage {stage}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--seeds", type=int, default=50)
    ap.add_argument("--fast", type=int, help="schedule stages: mu_sel before the switch")
    ap.add_argument("--slow", type=int, help="schedule stages: mu_sel after the switch")
    ap.add_argument("--switch", default="", help="schedule stages: switch samples, e.g. 500,1000,1500")
    a = ap.parse_args()

    out = os.path.abspath(os.path.join(RUNS, a.stage))
    logs = os.path.join(out, "logs")
    os.makedirs(logs, exist_ok=True)
    jobs = stage_jobs(a.stage, a.seeds, a.fast, a.slow, [int(x) for x in a.switch.split(",") if x])
    todo = [j for j in jobs if not os.path.exists(os.path.join(out, j["name"] + ".json"))]
    print(f"{a.stage}: {len(jobs)} jobs, {len(jobs) - len(todo)} already done, {len(todo)} to run", flush=True)
    if not todo:
        return

    procs = []
    t0 = time.time()
    for w in range(min(a.workers, len(todo))):
        chunk = todo[w::a.workers]
        jobs_file = os.path.join(logs, f"jobs_w{w}.json")
        with open(jobs_file, "w") as fh:
            json.dump(chunk, fh)
        cmd = ["make", f"JOBS={jobs_file}", f"OUT_DIR={out}",
               f"SIM_BUILD=sim_build/{a.stage}_w{w}",
               f"COCOTB_RESULTS_FILE={os.path.join(logs, f'results_w{w}.xml')}"]
        log = open(os.path.join(logs, f"w{w}.log"), "w")
        procs.append((w, len(chunk), subprocess.Popen(cmd, cwd=HERE, stdout=log, stderr=subprocess.STDOUT), log))

    failed = 0
    for w, n, p, log in procs:
        rc = p.wait()
        log.close()
        failed += rc != 0
        print(f"  worker {w}: {n} jobs, make exit {rc}", flush=True)
    done = sum(os.path.exists(os.path.join(out, j["name"] + ".json")) for j in jobs)
    print(f"{a.stage}: {done}/{len(jobs)} jobs have output, {failed} workers failed, "
          f"{time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
