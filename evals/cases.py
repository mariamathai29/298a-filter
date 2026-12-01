import math
import os
import random
import sys

sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "test"))
import filter_golden                      # noqa: E402  the reference model in ../test

# SYSID CONFIG
H1 = [0.43, -0.27, 0.16, 0.07]                          # default plant
H2 = [-0.27, 0.43, 0.07, -0.16]                         # post-change plant
LONG_PLANT = [0.355 * 0.75 ** k for k in range(16)]     # 16-tap plant, same power as H1
U_SIGMA = 0.35                                          # input gaussian var
NOISE_SIGMA = 0.004                                     # measurement gaussian var

# INTCAN CONFIG
P1 = [0.5, -0.3, 0.2, 0.1]                              # default plant
P2 = [-0.35, 0.25, 0.15, -0.1]                          # post-change plant
LONG_PATH = [0.413 * 0.75 ** k for k in range(16)]      # 16-tap plant, same power as P1
SIG_AMP, SIG_FREQ = 0.25, 0.013                         # desired sine
V_SIGMA = 0.3                                           # interference var

HUM_FREQ = 0.05
SINE_FREQ = 0.11
MULTI_FREQ = (0.05, 0.13, 0.31)   # three tone
CHIRP_FREQ = (0.01, 0.45)         # start and end of a linear sweep over the run


def tone_input(kind, n, rng):
    # generate various signals with amplitude scaling for power normalization
    k = range(n)
    if kind == "sine":
        ph = rng.uniform(0, 2 * math.pi)
        return [math.sqrt(2) * math.sin(2 * math.pi * SINE_FREQ * i + ph) for i in k]
    if kind == "multitone":
        ph = [rng.uniform(0, 2 * math.pi) for _ in MULTI_FREQ]
        a = math.sqrt(2 / len(MULTI_FREQ))
        return [a * sum(math.sin(2 * math.pi * f * i + p) for f, p in zip(MULTI_FREQ, ph)) for i in k]
    if kind == "chirp":
        f0, f1 = CHIRP_FREQ
        ph = rng.uniform(0, 2 * math.pi)
        return [math.sqrt(2) * math.sin(2 * math.pi * (f0 * i + (f1 - f0) * i * i / (2 * n)) + ph) for i in k]
    raise ValueError(kind)


def q7(v):
    return filter_golden.to_q(max(-0.99, min(0.99, v)), 7, 8)


# System ID test infra
def sysid_pairs(job):
    # run any possible sysid test
    n, colour = job["n"], job.get("colour", 0.0)
    h = job.get("h_full", job["h"])
    noise = job.get("noise", NOISE_SIGMA)
    rng = random.Random(job["seed"])
    g = tone_input(job["input"], n, rng) if "input" in job else [rng.gauss(0, 1) for _ in range(n)]
    if colour:
        x, raw = 0.0, []
        for k in range(n):
            x = colour * x + (1 - colour * colour) ** 0.5 * g[k]
            raw.append(x)
        g = raw
    v = [max(-0.99, min(0.99, U_SIGMA * x)) for x in g]
    pairs = []
    for k in range(n):
        p = job["h2"] if "h2" in job and k >= job["change"] else h
        d = sum(p[j] * v[k - j] for j in range(len(p)) if k >= j) + rng.gauss(0, noise)
        pairs.append((q7(v[k]), q7(d)))
    return pairs


def sysid_floor(job):
    # minimum MSE achievable
    noise = job.get("noise", NOISE_SIGMA)
    h = job.get("h_full", job["h"])
    q = (1 / 128) ** 2 / 12
    return noise ** 2 + U_SIGMA ** 2 * sum(t * t for t in h[4:]) + 2 * q + q * sum(t * t for t in h)

# Interference cancellation test infra

def ic_signal(job):
    # desired signal 
    amp = job.get("sig_amp", SIG_AMP)
    return [amp * math.sin(2 * math.pi * SIG_FREQ * k) for k in range(job["n"])]


def ic_path(job, k): # path change
    if job.get("path_change", False):
        return P1 if k < job["change"] else P2
    return job.get("path", P1)


def ic_pairs(job):
    # run any possible intcan test
    n, sigma = job["n"], job.get("v_sigma", V_SIGMA)
    rng = random.Random(job["seed"])
    if job.get("interf", "noise") == "hum":
        ph = rng.uniform(0, 2 * math.pi)
        v = [sigma * math.sqrt(2) * math.sin(2 * math.pi * HUM_FREQ * k + ph) for k in range(n)]
    else:
        v = [max(-0.99, min(0.99, rng.gauss(0, sigma))) for _ in range(n)]
    s = ic_signal(job)
    out = []
    for k in range(n):
        p = ic_path(job, k)
        out.append((q7(v[k]), q7(s[k] + sum(p[j] * v[k - j] for j in range(len(p)) if k >= j))))
    return out


def pairs(job):
    return sysid_pairs(job) if job["app"] == "sysid" else ic_pairs(job)
