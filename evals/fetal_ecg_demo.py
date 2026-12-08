#!/usr/bin/env python3
"""
fetal_ecg_demo.py - fetal ECG demo: the chip cancels the mother's heartbeat from
an abdominal ECG, leaving the fetal heartbeat (Widrow et al. 1975, Figs. 14-15).
Run from test/:

    python fetal_ecg_demo.py                    # synthetic signals, offline (about 2 min)
    python fetal_ecg_demo.py --real             # PhysioNet ADFECGDB record (needs wfdb)
    python fetal_ecg_demo.py --backend golden   # Python model only, no simulator

    [--record r10] [--lead Abdomen_1] [--start 40]
    [--adapt-s 20] [--frozen-s 20] [--mu 0..7] [--outdir results/fetal_ecg]
    [--data-dir ~/.cache/fetal_ecg_demo] [--resim]

Chip inputs (500 Hz, Q1.7): u = a reference that contains only the mother's
heartbeat, r = the abdominal lead (mother + fetus).  The chip's error output
e = r - y is the abdominal signal with the mother's beat removed.

  synthetic: u = the mother's chest lead; r = u through a fixed 4-tap path plus
             the fetal ECG and noise.  True fetal waveform and beats are known.
  --real:    Abdominal and Direct Fetal ECG Database (ADFECGDB).  It has no chest
             lead, so u is built in Python: the mother's beats are found in r, her
             average abdominal beat is taken over the adaptation window only, and
             that template is placed at each of her beats.  Fetal beats are scored
             against the database's reference fetal R peaks (from a scalp electrode,
             checked by cardiologists).  A chest-lead reference (Non-Invasive Fetal
             ECG Database) was tried first; across all 55 of its records the chip
             removed a median of 4.5 dB of the mother's beat and found the fetal
             beats with a median F1 of 0.34, against 8.5 dB and 0.99 here.

Each run: the weights start at 0 after reset and adapt for --adapt-s seconds,
then adapt_en goes low and the frozen weights filter the last --frozen-s
seconds, which are the only part that is scored.  mu is fixed for the run; it is
picked by running the Python model at all 8 mu_sel values and keeping the smallest
one whose frozen-window score is within MU_TOL of the best (synthetic: fetal SNR
within 0.5 dB; real: fetal-beat F1 within 0.02), i.e. the slowest adaptation that
is still about as accurate, so the learning is visible in the outputs.

The chip run goes through the SPI pins only (fetal_top.py, `make SUITE=top`), is
checked bit for bit against the Python model, and is cached in <outdir>/cache/.

Outputs in <outdir>/:  <tag>_monitor.gif (scrolling patient monitor; its bottom row
is the true fetal ECG for synthetic data, the fetal scalp electrode for --real),
<tag>_heartbeat_fetal.wav (a beep per beat found in the chip output e),
<tag>_heartbeat_abdomen.wav (same detector on the raw abdominal input r, i.e.
without the chip), <tag>_summary.png, plus a BPM printout.

Synthetic data is generated here (fixed seeds).  --real downloads one record of
https://physionet.org/content/adfecgdb/ (ODC-BY 1.0; Jezewski et al. 2012) into
--data-dir on first use; it needs `pip install wfdb` (pulls in scipy and pandas).
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt                      # noqa: E402
from matplotlib.animation import FuncAnimation, PillowWriter   # noqa: E402

import filter_golden                                 # noqa: E402

filter_golden.N_TAPS = 4

# ============================ constants ============================
HERE = Path(__file__).resolve().parent
FS = 500                       # chip sample rate for the demo, Hz
Q_SIG = 128                    # Q1.7: 1.0 FS = 128
SEED_BASE = 20260              # same seed root as filter_study.py
HEADROOM = 0.9                 # |u|, |r| must stay below 0.9 FS

# synthetic signals
PATH_H = (0.55, 0.30, -0.10, -0.05)   # chest -> abdomen path for the mother's beat, 4 taps, fixed
MOTHER_BPM, FETAL_BPM = 80.0, 140.0
MOTHER_PEAK = 0.75             # R peak of the chest lead u, FS
FETAL_PEAK = 0.12              # R peak of the fetal ECG in r, FS (about 0.2x the mother's)
U_NOISE, R_NOISE = 0.004, 0.006       # electrode noise RMS, FS
# ECGSYN-style beat: (wave, amplitude, centre s, width s) relative to the R peak.
# P and T timings stretch with sqrt(RR / RR0).
MOTHER_WAVES = (("P", 0.12, -0.20, 0.025), ("Q", -0.10, -0.028, 0.008), ("R", 1.00, 0.0, 0.009),
                ("S", -0.25, 0.026, 0.009), ("T", 0.28, 0.26, 0.045))
FETAL_WAVES = (("P", 0.08, -0.11, 0.014), ("Q", -0.08, -0.016, 0.005), ("R", 1.00, 0.0, 0.006),
               ("S", -0.25, 0.016, 0.005), ("T", 0.15, 0.15, 0.025))

# real data
ADFECGDB = "adfecgdb"          # PhysioNet project name
REAL_PEAK = 0.85               # max |u|, |r| of the clip after scaling, FS
HP_HZ, MAINS_HZ = 0.7, 50.0    # baseline-drift high-pass; mains notch (recorded in Poland)
TPL_PRE_S, TPL_POST_S = 0.25, 0.45    # template span around the mother's R peak (post <= 0.7 RR)
DIRECT_CH = "Direct_1"         # fetal scalp-electrode ECG, shown in the GIF as the reference
FHR_RANGE = (110, 160)         # normal fetal heart rate, BPM

# beat detector (Pan-Tompkins style, numpy only)
DETECT = {   # band Hz, integration window s, refractory s, threshold fraction of local max
    "mother": dict(band=(5.0, 20.0), win=0.10, refr=0.30, frac=0.35),
    "fetal": dict(band=(10.0, 40.0), win=0.04, refr=0.25, frac=0.35),
}
THR_WIN_S = 3.0                # window of the moving max the threshold follows
QRS_HALF_S = 0.05              # mother QRS window for the energy-reduction metric
MATCH_TOL_S = 0.05             # detected beat within 50 ms of a reference beat = hit
EDGE_S = 0.5                   # beats this close to a window edge are not scored
MU_TOL = dict(snr=0.5, f1=0.02)   # mu pick: smallest mu_sel within this of the best score
                                  # (fetal SNR in dB for synthetic, fetal-beat F1 for real)

# outputs
WAV_RATE, BEEP_HZ, BEEP_S = 8000, 1000.0, 0.06
GIF_FPS, GIF_SPEED, GIF_WIN_S = 10, 2.0, 4.0   # 10 frames/s, constant 2x real time, 4 s window
HR_WIN_S = 5.0                 # monitor readout: median RR of the last 5 s
DPI = 140
MAKE_ARGS = ["SUITE=top", "COCOTB_TEST_MODULES=fetal_top"]


# ============================ small helpers ============================
def quant(x):
    return np.clip(np.rint(np.asarray(x) * Q_SIG), -128, 127).astype(np.int64)


def fir(x, h):
    return np.convolve(x, h)[:len(x)]


def db(num, den):
    return 10 * np.log10((num + 1e-12) / (den + 1e-12))


def mu_label(mu):
    return f"2^{mu - 12}"


def scale_q(x, peak=REAL_PEAK):
    # real-valued signal -> Q1.7 ints with max |x| = peak FS
    return quant(np.asarray(x, float) * peak / np.abs(x).max())


# ============================ synthetic ECG ============================
def beat_times(dur, bpm, rng, rsa_frac, rsa_hz, jitter):
    # beat times (s) and RR intervals; breathing-rate sinus arrhythmia + small random HRV
    rr0 = 60.0 / bpm
    ph = rng.uniform(0, 2 * np.pi)
    t = -rng.uniform(0, rr0)
    beats, rrs = [], []
    while t < dur + rr0:
        rr = rr0 * (1 + rsa_frac * np.sin(2 * np.pi * rsa_hz * t + ph) + jitter * rng.standard_normal())
        beats.append(t)
        rrs.append(rr)
        t += rr
    return np.array(beats), np.array(rrs)


def ecg_wave(n, beats, rrs, waves, rr0):
    # sum of Gaussians per beat; R peak height is about 1
    t = np.arange(n) / FS
    x = np.zeros(n)
    for tb, rr in zip(beats, rrs):
        lo, hi = max(0, int((tb - 0.6) * FS)), min(n, int((tb + 0.6) * FS) + 1)
        if lo >= hi:
            continue
        tt = t[lo:hi] - tb
        s = np.sqrt(rr / rr0)
        for name, a, c, w in waves:
            k = s if name in "PT" else 1.0
            x[lo:hi] += a * np.exp(-0.5 * ((tt - c * k) / (w * k)) ** 2)
    return x


def synthetic_inputs(n, seed=0):
    dur = n / FS
    rng = [np.random.default_rng([SEED_BASE, seed, k]) for k in range(4)]
    mb, mrr = beat_times(dur, MOTHER_BPM, rng[0], 0.03, 0.25, 0.01)
    fb, frr = beat_times(dur, FETAL_BPM, rng[1], 0.0, 0.0, 0.015)
    mother = ecg_wave(n, mb, mrr, MOTHER_WAVES, 60 / MOTHER_BPM)
    fetal = FETAL_PEAK * ecg_wave(n, fb, frr, FETAL_WAVES, 60 / FETAL_BPM)
    u = quant(MOTHER_PEAK * mother + U_NOISE * rng[2].standard_normal(n))
    r = quant(fir(u / Q_SIG, PATH_H) + fetal + R_NOISE * rng[3].standard_normal(n))
    keep = lambda b: b[(b >= 0) & (b < dur)]
    truth = dict(fetal=fetal * Q_SIG, mother_beats=keep(mb), fetal_beats=keep(fb), h=list(PATH_H))
    desc = (f"synthetic: mother {MOTHER_BPM:.0f} BPM, fetus {FETAL_BPM:.0f} BPM, "
            f"path h = {list(PATH_H)} (4 taps, fixed)")
    return dict(u=u, r=r, truth=truth, desc=desc, mother_beats=detect_beats(u, "mother"),
                u_label="MATERNAL ECG  chest lead (chip input u)",
                fetal_ref=fetal, fetal_ref_same_scale=True,
                fetal_ref_label="TRUE FETAL ECG  (the generated fetal signal inside r)")


# ============================ real data (PhysioNet ADFECGDB) ============================
def read_edf_numpy(path):
    # Plain EDF/EDF+ reader: (fs, names, physical signals [n, ch]), annotation channel dropped.
    # (wfdb's read_edf fails on some 4-abdominal-lead PhysioNet EDF files.)
    raw = Path(path).read_bytes()
    ns = int(raw[252:256])
    nrec = int(raw[236:244])
    rec_s = float(raw[244:252])
    f = lambda off, width, i: raw[256 + ns * off + width * i:256 + ns * off + width * (i + 1)]
    names = [f(0, 16, i).decode("ascii").strip() for i in range(ns)]
    pmin = np.array([float(f(104, 8, i)) for i in range(ns)])
    pmax = np.array([float(f(112, 8, i)) for i in range(ns)])
    dmin = np.array([float(f(120, 8, i)) for i in range(ns)])
    dmax = np.array([float(f(128, 8, i)) for i in range(ns)])
    spr = [int(f(216, 8, i)) for i in range(ns)]
    data = np.frombuffer(raw, "<i2", count=nrec * sum(spr), offset=256 * (ns + 1)).reshape(nrec, -1)
    keep = [i for i in range(ns) if names[i] != "EDF Annotations"]
    if len({spr[i] for i in keep}) != 1:
        sys.exit(f"{path}: signals have different sample rates")
    cols = np.cumsum([0] + spr)
    gain = (pmax - pmin) / (dmax - dmin)
    sig = np.column_stack([(data[:, cols[i]:cols[i + 1]].ravel() - dmin[i]) * gain[i] + pmin[i]
                           for i in keep])
    return int(round(spr[keep[0]] / rec_s)), [names[i] for i in keep], sig


def template_ref(r, mother_beats, fit_end):
    # Mother-only reference: her average beat in r over samples [0, fit_end), placed at
    # every one of her beats.  The fetal beats are not locked to hers, so they average out.
    rr = np.median(np.diff(mother_beats)) if len(mother_beats) > 2 else 0.8
    pre, post = int(TPL_PRE_S * FS), int(min(TPL_POST_S, 0.7 * rr) * FS)
    idx = [int(round(t * FS)) for t in mother_beats]
    segs = [r[i - pre:i + post] for i in idx if i - pre >= 0 and i + post <= fit_end]
    if len(segs) < 3:
        sys.exit("too few maternal beats in the adaptation window to build the reference")
    tpl = np.mean(segs, axis=0)
    ref = np.zeros(len(r))
    for i in idx:
        lo, hi = max(0, i - pre), min(len(r), i + post)
        ref[lo:hi] += tpl[lo - (i - pre):hi - (i - pre)]
    return ref


def real_inputs(n, fz, args):
    try:
        import wfdb
        from scipy import signal
    except ImportError:
        sys.exit("--real needs the wfdb package: pip install wfdb")
    data_dir = Path(args.data_dir).expanduser() / ADFECGDB
    data_dir.mkdir(parents=True, exist_ok=True)
    edf = data_dir / f"{args.record}.edf"
    for name in (edf.name, edf.name + ".qrs"):
        if not (data_dir / name).exists():
            print(f"[real] downloading {name} from PhysioNet into {data_dir}", flush=True)
            wfdb.dl_files(ADFECGDB, str(data_dir), [name])
    fs0, names, sig = read_edf_numpy(edf)
    if args.lead not in names:
        sys.exit(f"{args.record} has no channel {args.lead!r}; channels: {names}")
    dec = fs0 // FS
    if fs0 != dec * FS:
        sys.exit(f"{args.record}: sample rate {fs0} Hz is not a multiple of {FS} Hz")
    a = int(args.start * fs0)
    b = a + n * dec
    if b > len(sig):
        sys.exit(f"{args.record} is {len(sig) / fs0:.0f} s long; --start {args.start} plus "
                 f"{n / FS:.0f} s does not fit")
    # filter with a margin so the filter edges fall outside the demo clip
    margin = 5 * fs0
    lo, hi = max(0, a - margin), min(len(sig), b + margin)
    k = (a - lo) // dec

    def prep(ch):
        x = sig[lo:hi, names.index(ch)].astype(float)
        x = signal.sosfiltfilt(signal.butter(2, HP_HZ, "highpass", fs=fs0, output="sos"), x)
        x = signal.filtfilt(*signal.iirnotch(MAINS_HZ, 30, fs=fs0), x)
        return signal.resample_poly(x, 1, dec)[k:k + n]

    r = scale_q(prep(args.lead))
    mb = detect_beats(r, "mother")
    u = scale_q(template_ref(r.astype(float), mb, fz))
    ann = wfdb.rdann(str(edf), "qrs")
    fb = ann.sample / ann.fs - args.start
    truth = dict(fetal_beats=fb[(fb >= 0) & (fb < n / FS)])
    desc = (f"PhysioNet ADFECGDB {args.record}, {args.start:g}-{args.start + n / FS:g} s, "
            f"r = {args.lead}, u = mother's beat template")
    out = dict(u=u, r=r, truth=truth, desc=desc, mother_beats=mb,
               u_label="MOTHER'S BEAT TEMPLATE  (chip input u)")
    if DIRECT_CH in names:
        # display only: scalp-electrode fetal ECG, same filtering, normalized (never sent to the chip)
        x = prep(DIRECT_CH)
        out.update(fetal_ref=x / np.percentile(np.abs(x), 99.9), fetal_ref_same_scale=False,
                   fetal_ref_label=f"FETAL SCALP ELECTRODE  {DIRECT_CH} (reference, not a chip signal)")
    return out


# ============================ Python model (golden) ============================
def mon_expected(w_full):
    # monitor lane: output n shows weight n%4 as it was BEFORE step n's update, w >> 6
    prev = np.vstack([np.zeros((1, 4), w_full.dtype), w_full[:-1]])
    i = np.arange(len(w_full))
    return prev[i, i % 4] >> 6


def golden_run(u, r, mu, freeze_at):
    m = filter_golden.AdaptiveFilter(mu_q=1 << mu)
    m.adapt_en = True
    n = len(u)
    y, e, w = np.zeros(n, np.int64), np.zeros(n, np.int64), np.zeros((n, 4), np.int64)
    for i in range(n):
        if i == freeze_at:
            m.adapt_en = False
        y[i], e[i] = m.step(int(u[i]), int(r[i]))
        w[i] = m.w
    return dict(u=u, r=r, y=y, e=e, w_full=w, w_mon=mon_expected(w), sat_flag=int(m.sat_flag))


def weights_from_monitor(w_mon):
    # chip weights (FS units) from the monitor lane: hold the latest Q2.6 reading per tap
    est, cur = np.zeros((len(w_mon), 4)), np.zeros(4)
    for i, v in enumerate(w_mon):
        cur[i % 4] = (int(v) + 0.5) / 64
        est[i] = cur
    return est


# ============================ chip run (SPI pins, fetal_top.py) ============================
def chip_run(u, r, mu, freeze_at, cache, resim):
    key = hashlib.sha1(np.asarray(u, np.int16).tobytes() + np.asarray(r, np.int16).tobytes()
                       + json.dumps([mu, freeze_at]).encode()).hexdigest()[:12]
    path = cache / f"top_{key}.npz"
    if path.exists() and not resim:
        print(f"[top] using cached chip run {path.name} (--resim to simulate again)")
    else:
        plan = cache / "_runlist.json"
        cfg = dict(mu=mu, freeze_at=freeze_at, n=len(u), fs=FS)
        plan.write_text(json.dumps(dict(cache_dir=str(cache), total_steps=len(u), runs=[dict(
            file=path.name, mu=mu, freeze_at=freeze_at, u=[int(v) for v in u],
            r=[int(v) for v in r], config=cfg)])))
        cmd = ["make"] + MAKE_ARGS + [f"COCOTB_RESULTS_FILE={cache / 'results_fetal_top.xml'}"]
        env = dict(os.environ, FETAL_RUNS=str(plan), PWD=str(HERE))   # Makefile uses $(PWD)
        print(f"[top] {' '.join(cmd)}  ({len(u):,} samples, about {len(u) / 250 / 60:.0f} min)",
              flush=True)
        rc = subprocess.run(cmd, cwd=HERE, env=env).returncode
        if rc or not path.exists():
            sys.exit(f"top-level simulation failed (make exit code {rc}); see the output above")
    d = np.load(path)
    return {k: d[k].astype(np.int64) for k in ("u", "r", "y", "e", "w_mon", "sat_flag", "ovf_flag")}


def crosscheck(chip, gold):
    if not (np.array_equal(chip["u"], gold["u"]) and np.array_equal(chip["r"], gold["r"])):
        sys.exit("CROSSCHECK: cached chip inputs differ from these inputs; use --resim")
    bad = (chip["y"] != gold["y"]) | (chip["e"] != gold["e"]) | (chip["w_mon"] != gold["w_mon"])
    idx = np.nonzero(bad)[0]
    if idx.size:
        i = int(idx[0])
        sys.exit(f"CROSSCHECK FAILED at sample {i}: chip y,e,w = {chip['y'][i]},{chip['e'][i]},"
                 f"{chip['w_mon'][i]}; model {gold['y'][i]},{gold['e'][i]},{gold['w_mon'][i]}")
    if int(chip["sat_flag"]) != gold["sat_flag"]:
        sys.exit(f"CROSSCHECK FAILED: sat_flag chip {int(chip['sat_flag'])}, model {gold['sat_flag']}")
    print(f"[crosscheck] chip y, e and monitor weights match the Python model on all "
          f"{len(gold['y']):,} samples")


# ============================ beat detection ============================
def fir_bandpass(x, lo, hi, ntaps=201):
    k = np.arange(ntaps) - (ntaps - 1) / 2
    lp = lambda fc: 2 * fc / FS * np.sinc(2 * fc / FS * k)
    return np.convolve(x, (lp(hi) - lp(lo)) * np.hamming(ntaps), mode="same")


def moving_max(x, w):
    pad = np.pad(x, (w // 2, w - 1 - w // 2), mode="edge")
    return np.lib.stride_tricks.sliding_window_view(pad, w).max(axis=1)


def detect_beats(x, kind):
    # bandpass, derivative, square, moving integration, peak picking with refractory
    p = DETECT[kind]
    x = np.asarray(x, float)
    b = fir_bandpass(x - x.mean(), *p["band"])
    w = max(1, int(p["win"] * FS))
    m = np.convolve(np.gradient(b) ** 2, np.ones(w) / w, mode="same")
    thr = np.maximum(p["frac"] * moving_max(m, int(THR_WIN_S * FS)), 0.05 * np.percentile(m, 99))
    c = np.nonzero((m[1:-1] > m[:-2]) & (m[1:-1] >= m[2:]) & (m[1:-1] > thr[1:-1]))[0] + 1
    dist = int(p["refr"] * FS)
    blocked = np.zeros(len(m), bool)
    keep = []
    for i in c[np.argsort(-m[c])]:
        if not blocked[i]:
            keep.append(i)
            blocked[max(0, i - dist):i + dist + 1] = True
    h = int(0.03 * FS)                                # move each beat to the largest |bandpassed|
    out = [max(0, i - h) + int(np.argmax(np.abs(b[max(0, i - h):i + h + 1]))) for i in sorted(keep)]
    return np.array(out, float) / FS


def bpm(beats, t0, t1):
    b = beats[(beats >= t0) & (beats < t1)]
    return 60.0 / np.median(np.diff(b)) if len(b) >= 3 else float("nan")


def running_hr(beats, t):
    return bpm(beats, t - HR_WIN_S, t + 1e-9)


def beat_match(det, ref, t0, t1):
    # (F1, sensitivity, PPV) of detected vs reference beats in [t0 + EDGE_S, t1 - EDGE_S)
    sel = lambda b: np.asarray(b)[(np.asarray(b) >= t0 + EDGE_S) & (np.asarray(b) < t1 - EDGE_S)]
    det, ref = sel(det), sel(ref)
    i = j = tp = 0
    while i < len(det) and j < len(ref):
        d = det[i] - ref[j]
        if abs(d) <= MATCH_TOL_S:
            tp, i, j = tp + 1, i + 1, j + 1
        elif d < 0:
            i += 1
        else:
            j += 1
    se = tp / len(ref) if len(ref) else 0.0
    ppv = tp / len(det) if len(det) else 0.0
    f1 = 2 * tp / (len(det) + len(ref)) if len(det) + len(ref) else 0.0
    return f1, se, ppv


# ============================ metrics ============================
def qrs_mask(n, mother_beats, a, b):
    mask = np.zeros(n, bool)
    h = int(QRS_HALF_S * FS)
    for t in mother_beats:
        i = int(round(t * FS))
        mask[max(0, i - h):i + h + 1] = True
    mask[:a] = mask[b:] = False
    return mask


def mother_part(x, truth):
    # synthetic: remove the known fetal waveform so only the mother's beat is measured
    return x - truth["fetal"] if "fetal" in truth else x


def mother_reduction(r, e, mother_beats, a, b, truth):
    # energy of the mother's QRS in the chip input r vs the chip output e, in dB
    rm, em = mother_part(r, truth), mother_part(e, truth)
    mask = qrs_mask(len(r), mother_beats, a, b)
    return db(np.sum(rm[mask] ** 2), np.sum(em[mask] ** 2))


def fetal_snr(x, truth, a, b):
    f = truth["fetal"][a:b]
    return db(np.sum(f ** 2), np.sum((x[a:b] - f) ** 2))


def score(e, d, a, b):
    # metrics of one chip output e over the scored (frozen) window [a, b)
    truth = d["truth"]
    e = np.asarray(e, float)
    fb = detect_beats(e, "fetal")
    t0, t1 = a / FS, b / FS
    s = dict(red=mother_reduction(d["r"].astype(float), e, d["mother_beats"], a, b, truth),
             bpm_err=abs(bpm(fb, t0, t1) - bpm(truth["fetal_beats"], t0, t1)),
             f1=beat_match(fb, truth["fetal_beats"], t0, t1)[0])
    if "fetal" in truth:
        s["snr"] = fetal_snr(e, truth, a, b)
    return s


def pick_mu(scores, synthetic):
    # Smallest step size whose frozen-window score is within MU_TOL of the best one:
    # the slowest adaptation that still ends up (nearly) as accurate, so it is visible.
    key = "snr" if synthetic else "f1"
    best = max(s[key] for s in scores.values())
    return min(m for m, s in scores.items() if s[key] >= best - MU_TOL[key] - 1e-9)


# ============================ outputs ============================
def write_beeps(path, beats, dur):
    n = int(dur * WAV_RATE)
    audio = np.zeros(n)
    k = np.arange(int(BEEP_S * WAV_RATE))
    beep = np.sin(2 * np.pi * BEEP_HZ * k / WAV_RATE) * np.hanning(len(k))
    for t in beats:
        i = int(t * WAV_RATE)
        j = min(n, i + len(k))
        audio[i:j] += beep[:j - i]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(WAV_RATE)
        w.writeframes((np.clip(audio, -1, 1) * 0.8 * 32767).astype("<i2").tobytes())


def ylim_of(x):
    v = max(np.percentile(np.abs(x), 99.9) * 1.25, 0.05)
    return -v, v


def write_gif(path, d):
    u, r, e = d["u"] / Q_SIG, d["r"] / Q_SIG, d["e"] / Q_SIG
    n, fz = len(u), d["freeze_at"]
    t = np.arange(n) / FS
    w_est = weights_from_monitor(d["w_mon"])
    true_fb = d["truth"]["fetal_beats"]
    synthetic = "fetal" in d["truth"]
    ref_word = "true" if synthetic else "reference"
    has_ref = d.get("fetal_ref") is not None
    plt.style.use("dark_background")
    nrow = 4 if has_ref else 3
    fig, axes = plt.subplots(nrow, 1, figsize=(8, 1.45 * nrow + 0.4), dpi=80, sharex=False)
    fig.subplots_adjust(left=0.03, right=0.80, top=0.885, bottom=0.03, hspace=0.42)
    pink = "#ff66cc"
    rows = [(u, "#33ff66", d["u_label"], ylim_of(u)),
            (r, "#ffd633", "ABDOMEN  mother + fetus (chip input r)", ylim_of(r)),
            (e, "#33ddff", f"FETAL ECG  chip output e = r - y     \u25bc found in e   \u25b2 {ref_word} beat",
             ylim_of(e[fz:]))]
    if has_ref:
        x = np.asarray(d["fetal_ref"], float)
        rows.append((x, pink, d["fetal_ref_label"],
                     rows[2][3] if d.get("fetal_ref_same_scale") else ylim_of(x)))
    lines = []
    for ax, (x, col, title, lim) in zip(axes, rows):
        ax.set_ylim(*lim)
        ax.set_xticks([])
        ax.set_yticks([])
        for s in ax.spines.values():
            s.set_color("#333333")
        ax.set_title(title, loc="left", fontsize=9, color=col, pad=2)
        lines.append(ax.plot([], [], color=col, lw=1.2)[0])
    ax_e = axes[2]
    marks = ax_e.plot([], [], "v", color="white", ms=5)[0]
    ref_marks = ax_e.plot([], [], "^", color=pink, ms=5)[0]

    def side(k, label, color):
        # readout to the right of row k: small label at the top, big number at the centre
        p = axes[k].get_position()
        fig.text(0.82, p.y1 - 0.01, label, color=color, fontsize=8, va="top")
        return fig.text(0.82, (p.y0 + p.y1) / 2 - 0.01, "", color=color, fontsize=18,
                        weight="bold", va="center")

    hr = side(0, "HR  mother", "#33ff66")
    p = axes[1].get_position()
    wtxt = fig.text(0.82, (p.y0 + p.y1) / 2, "", fontsize=8, color="#bbbbbb", va="center",
                    family="monospace")
    fhr = side(2, "FHR  fetus (from e)", "#33ddff")
    fhr_ref = side(3, f"FHR  {ref_word}", pink) if has_ref else None
    status = fig.text(0.03, 0.968, "", fontsize=11, weight="bold", va="center")
    fig.text(0.03, 0.932, f"{d['desc']}   |   plays at {GIF_SPEED:g}x real time", fontsize=7,
             color="#999999", va="center")
    # One frame every `step` seconds of signal from t = 0 to the end, all with the same
    # duration (1 / GIF_FPS), so the whole GIF plays at one constant speed.  Early frames
    # show an empty window that fills from the right as the data arrives.
    step = GIF_SPEED / GIF_FPS
    times = np.arange(int(round(n / FS / step)) + 1) * step

    def frame(tn):
        i1 = min(n, int(round(tn * FS)))
        i0 = max(0, i1 - int(GIF_WIN_S * FS))
        for ln, (x, _, _, _) in zip(lines, rows):
            ln.set_data(t[i0:i1], x[i0:i1])
            ln.axes.set_xlim(tn - GIF_WIN_S, tn)
        lo, hi = ax_e.get_ylim()
        fb = d["fetal_e"][(d["fetal_e"] >= t[i0]) & (d["fetal_e"] < tn)]
        marks.set_data(fb, np.full(len(fb), hi * 0.85))
        tb = true_fb[(true_fb >= t[i0]) & (true_fb < tn)]
        ref_marks.set_data(tb, np.full(len(tb), lo * 0.85))
        readouts = [(hr, d["mother_beats"]), (fhr, d["fetal_e"])]
        if fhr_ref is not None:
            readouts.append((fhr_ref, true_fb))
        for txt, beats in readouts:
            v = running_hr(beats, tn)
            txt.set_text("--" if np.isnan(v) else f"{v:.0f}")
        frozen = i1 > fz
        status.set_text(f"t = {tn:4.1f} s   " + ("WEIGHTS FROZEN (adapt_en = 0)" if frozen else
                        f"CHIP ADAPTING (mu = {mu_label(d['mu'])})"))
        status.set_color("#33ddff" if frozen else "#ff9933")
        w = w_est[i1 - 1] if i1 > 0 else np.zeros(4)
        wtxt.set_text("chip weights\n" + "\n".join(f"w{k} {w[k]:+.2f}" for k in range(4)))
        return lines

    anim = FuncAnimation(fig, frame, frames=times, blit=False)
    anim.save(str(path), writer=PillowWriter(fps=GIF_FPS))
    plt.close(fig)
    plt.style.use("default")


def write_summary(path, d, scores):
    u, r, e = d["u"], d["r"], d["e"]
    n, fz, truth = len(u), d["freeze_at"], d["truth"]
    synthetic = "fetal" in truth
    key = "snr" if synthetic else "f1"
    t = np.arange(n) / FS
    fig = plt.figure(figsize=(13, 7.5))
    gs = fig.add_gridspec(2, 2)
    mus = sorted(scores)
    a = fig.add_subplot(gs[0, 0])
    a.plot(mus, [scores[m][key] for m in mus], "o-")
    best = max(scores[m][key] for m in mus)
    tol_txt = f"{MU_TOL[key]:g} dB" if synthetic else f"{MU_TOL[key]:g}"
    a.axhline(best - MU_TOL[key], color="0.5", ls=":", label=f"best - {tol_txt} (tolerance)")
    a.plot([d["mu"]], [scores[d["mu"]][key]], "r*", ms=14, label=f"chosen mu_sel {d['mu']}")
    a.set_xticks(mus, [f"{m}\n{mu_label(m)}" for m in mus])
    a.set_xlabel("mu_sel (mu)")
    a.set_ylabel("fetal SNR in e, dB" if synthetic else "fetal beat F1 vs reference beats")
    a.set_title("Python-model mu sweep, scored on the frozen window\n"
                "(chosen: smallest mu_sel within tolerance of the best)", fontsize=10)
    a.grid(alpha=0.3)
    a.legend(fontsize=8)
    a = fig.add_subplot(gs[0, 1])
    t0 = fz / FS + (n - fz) / FS / 2
    s = slice(int(t0 * FS), int((t0 + 3) * FS))
    a.plot(t[s], r[s] / Q_SIG, color="0.6", lw=1, label="abdomen r (chip input)")
    a.plot(t[s], e[s] / Q_SIG, color="C0", lw=1.2, label="chip output e")
    if synthetic:
        a.plot(t[s], truth["fetal"][s] / Q_SIG, "k--", lw=1, label="true fetal ECG")
    top = ylim_of(r[s] / Q_SIG)[1]
    in_s = lambda b: b[(b >= t[s][0]) & (b <= t[s][-1])]
    fb = in_s(d["fetal_e"])
    a.plot(fb, np.full(len(fb), top * 0.8), "v", color="C3", label="fetal beats found in e")
    tb = in_s(truth["fetal_beats"])
    a.plot(tb, np.full(len(tb), top * 0.92), "|", color="k", ms=10, mew=2,
           label="true fetal beats" if synthetic else "reference fetal beats (scalp electrode)")
    a.set_title("3 s of the frozen window")
    a.set_xlabel("time, s")
    a.set_ylabel("FS")
    a.legend(fontsize=8, loc="lower right")
    a.grid(alpha=0.3)
    a = fig.add_subplot(gs[1, :])
    w = weights_from_monitor(d["w_mon"])
    for k in range(4):
        a.plot(t, w[:, k], color=f"C{k}", lw=1, label=f"w{k} (monitor lane, Q2.6)")
        if "h" in truth:
            a.axhline(truth["h"][k], color=f"C{k}", ls="--", lw=0.8)
    a.axvline(fz / FS, color="k", ls=":", label="weights frozen")
    a.set_xlabel("time, s")
    a.set_title("Chip weights" + (" (dashed: true path)" if "h" in truth else ""))
    a.grid(alpha=0.3)
    a.legend(fontsize=8)
    fig.suptitle(f"Fetal ECG demo, {d['desc']}\nadapt {fz / FS:g} s then frozen {(n - fz) / FS:g} s, "
                 f"mu = {mu_label(d['mu'])}, backend {d['backend']}", fontsize=10)
    fig.tight_layout()
    fig.savefig(path, dpi=DPI)
    plt.close(fig)


def print_bpm(d):
    n, fz, truth = len(d["u"]), d["freeze_at"], d["truth"]
    wins = [("adapting", 0, fz / FS), ("frozen (scored)", fz / FS, n / FS)]
    ref_name = "true" if "fetal" in truth else "ref"

    def row(label, beats, true=None):
        cells = []
        for _, a, b in wins:
            c = f"{bpm(beats, a, b):6.1f}"
            if true is not None:
                c += f" ({ref_name} {bpm(true, a, b):5.1f})"
            cells.append(f"{c:<20}")
        print(f"  {label:<34}" + "".join(cells))

    print(f"\nHeart rate, BPM (median RR)       " + "".join(f"{w[0]} {w[1]:g}-{w[2]:g} s".ljust(20)
                                                         for w in wins))
    row("mother (detected)", d["mother_beats"], truth.get("mother_beats"))
    row("fetus, abdomen r (no chip)", d["fetal_r"], truth["fetal_beats"])
    row("fetus, chip output e", d["fetal_e"], truth["fetal_beats"])
    t0, t1 = fz / FS, n / FS
    red = mother_reduction(d["r"].astype(float), d["e"].astype(float), d["mother_beats"], fz, n, truth)
    print(f"\nFrozen window: the chip removes {red:.1f} dB of the mother's QRS energy")
    if "fetal" in truth:
        print(f"Frozen window: fetal SNR {fetal_snr(d['r'].astype(float), truth, fz, n):+.1f} dB in r "
              f"-> {fetal_snr(d['e'].astype(float), truth, fz, n):+.1f} dB in e")
    for label, beats in (("abdomen r (no chip)", d["fetal_r"]), ("chip output e", d["fetal_e"])):
        f1, se, ppv = beat_match(beats, truth["fetal_beats"], t0, t1)
        print(f"Frozen window: fetal beats in {label:<20} F1 {f1:.2f}  (sensitivity {se:.2f}, "
              f"PPV {ppv:.2f}, +/-{MATCH_TOL_S * 1000:.0f} ms)")
    v = bpm(d["fetal_e"], t0, t1)
    ok = FHR_RANGE[0] <= v <= FHR_RANGE[1]
    print(f"Frozen window: fetal heart rate {v:.1f} BPM is {'inside' if ok else 'OUTSIDE'} the "
          f"normal {FHR_RANGE[0]}-{FHR_RANGE[1]} BPM range")


# ============================ main ============================
def parse_args():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--real", action="store_true", help="PhysioNet ADFECGDB data instead of synthetic")
    ap.add_argument("--record", default="r10", help="ADFECGDB record: r01 r04 r07 r08 r10 (--real)")
    ap.add_argument("--lead", default="Abdomen_1", help="abdominal lead used as r (--real)")
    ap.add_argument("--start", type=float, default=40.0, help="clip start in the record, s (--real)")
    ap.add_argument("--adapt-s", type=float, default=20.0, help="seconds of adaptation")
    ap.add_argument("--frozen-s", type=float, default=20.0, help="seconds with weights frozen (scored)")
    ap.add_argument("--mu", type=int, choices=range(8), help="force mu_sel instead of the sweep's pick")
    ap.add_argument("--backend", choices=("top", "golden"), default="top",
                    help="top = whole chip through SPI pins (default); golden = Python model only")
    ap.add_argument("--outdir", default="results/fetal_ecg", help="relative to test/ unless absolute")
    ap.add_argument("--data-dir", default="~/.cache/fetal_ecg_demo", help="PhysioNet download cache")
    ap.add_argument("--resim", action="store_true", help="ignore a cached chip run")
    return ap.parse_args()


def main():
    args = parse_args()
    out = (HERE / args.outdir).resolve()
    cache = out / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    fz = int(round(args.adapt_s * FS))
    n = fz + int(round(args.frozen_s * FS))
    d = real_inputs(n, fz, args) if args.real else synthetic_inputs(n)
    u, r, truth = d["u"], d["r"], d["truth"]
    synthetic = "fetal" in truth
    tag = f"real_{args.record}" if args.real else "synthetic"
    print(f"[inputs] {d['desc']}; {n:,} samples at {FS} Hz, adapt {args.adapt_s:g} s then frozen "
          f"{args.frozen_s:g} s")
    peak = max(np.abs(u).max(), np.abs(r).max()) / Q_SIG
    if peak >= HEADROOM:
        print(f"WARNING: input peak {peak:.2f} FS is above the {HEADROOM} FS headroom")

    print("[sweep] Python model at all 8 mu_sel values (frozen window scored)")
    gold, scores = {}, {}
    for mu in range(8):
        gold[mu] = golden_run(u, r, mu, fz)
        scores[mu] = score(gold[mu]["e"], d, fz, n)
    chosen = args.mu if args.mu is not None else pick_mu(scores, synthetic)
    for mu in range(8):
        s = scores[mu]
        main_txt = f"fetal SNR in e {s['snr']:6.1f} dB" if synthetic else f"fetal beat F1 {s['f1']:.2f}"
        print(f"  mu_sel {mu}  mu {mu_label(mu):>5}   {main_txt}   mother QRS reduction "
              f"{s['red']:5.1f} dB   fetal BPM error {s['bpm_err']:5.1f}"
              f"{'   <- chosen' if mu == chosen else ''}")
    if args.mu is None:
        key = "snr" if synthetic else "f1"
        print(f"  (chosen: smallest mu_sel with {'fetal SNR' if synthetic else 'fetal beat F1'} within "
              f"{MU_TOL[key]:g}{' dB' if synthetic else ''} of the best, so the adaptation is slower "
              f"and visible)")

    if args.backend == "top":
        run = chip_run(u, r, chosen, fz, cache, args.resim)
        crosscheck(run, gold[chosen])
    else:
        run = gold[chosen]
    if int(run["sat_flag"]):
        print("WARNING: the chip's sat_flag is set (a value or weight hit a rail)")

    d.update(e=run["e"], w_mon=run["w_mon"], freeze_at=fz, mu=chosen, backend=args.backend,
             fetal_r=detect_beats(r, "fetal"), fetal_e=detect_beats(run["e"], "fetal"))
    print_bpm(d)

    dur = n / FS
    write_beeps(out / f"{tag}_heartbeat_fetal.wav", d["fetal_e"], dur)
    write_beeps(out / f"{tag}_heartbeat_abdomen.wav", d["fetal_r"], dur)
    write_summary(out / f"{tag}_summary.png", d, scores)
    print(f"\n[out] rendering {tag}_monitor.gif ...", flush=True)
    write_gif(out / f"{tag}_monitor.gif", d)
    for f in ("monitor.gif", "heartbeat_fetal.wav", "heartbeat_abdomen.wav", "summary.png"):
        print(f"[out] {out / f'{tag}_{f}'}")


if __name__ == "__main__":
    main()
