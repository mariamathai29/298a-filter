"""
fetal_top.py - cocotb driver for fetal_ecg_demo.py: whole chip through the SPI
pins only, with the weights frozen part-way through the run.

Same pin-level flow as study_top.py (tt_um_filter_top through tb.v and DutTB),
plus one control change: adapt_en is on for samples 0 .. freeze_at-1 and off from
sample freeze_at on, with mu_sel fixed for the whole run.

To make the freeze land on an exact sample, the driver sends sample freeze_at-1,
waits for its output frame (so that step has finished), sets adapt_en = 0, waits
for the 2-flop control synchronizer and only then sends sample freeze_at.  The
core latches adapt_en once per step, so every step from freeze_at on runs with
adaptation off; the Python model reproduces this bit for bit.

Launched by `fetal_ecg_demo.py`; by hand, from test/:

    FETAL_RUNS=results/fetal_ecg/cache/_runlist.json \
        make SUITE=top COCOTB_TEST_MODULES=fetal_top COCOTB_RESULTS_FILE=results_fetal_top.xml

Run list (JSON file path, or the JSON text itself):

    {"cache_dir": "...", "total_steps": N,
     "runs": [{"file": "xxx.npz", "mu": 0..7, "freeze_at": int | null,
               "u": [...], "r": [...], "config": {...}}, ...]}

The helpers are local copies of the study_top.py ones, so this module never
imports a second cocotb test into the run.
"""

import json
import os
import time

import cocotb
import numpy as np
from cocotb.triggers import ClockCycles

from dut_tb import DutTB

SEQ_GAP = 4            # SCLK periods with CS high per sample (24 clk/sample, as study_top.py)
RESET_CLK = 10         # clocks in reset / after reset (DutTB.reset)
CTL_SYNC_CLK = 5       # control synchronizer settle time (test.py)
PROGRESS_EVERY = 1000  # steps between progress lines


def load_runlist():
    text = os.environ["FETAL_RUNS"]
    if text.lstrip().startswith("{"):
        return json.loads(text)
    with open(text) as f:
        return json.load(f)


class Progress:
    def __init__(self, total):
        self.total, self.done, self.t0 = total, 0, time.time()

    def tick(self, label):
        self.done += 1
        if self.done % PROGRESS_EVERY == 0:
            rate = self.done / max(time.time() - self.t0, 1e-9)
            eta = (self.total - self.done) / max(rate, 1e-9)
            print(f"[fetal_top] {self.done:,}/{self.total:,} samples  "
                  f"{rate:,.0f} samples/s  ETA {eta / 60:.1f} min  ({label})", flush=True)


def save_run(cache_dir, run, data):
    # temp name + rename so an interrupted run never leaves a half file
    path = os.path.join(cache_dir, run["file"])
    tmp = path[:-4] + ".tmp.npz"
    np.savez(tmp, config=np.array(json.dumps(run["config"])), **data)
    os.replace(tmp, path)


async def fresh_reset(tb, first):
    if first:
        await tb.reset()
    else:
        tb.dut.rst_n.value = 0
        await ClockCycles(tb.dut.clk, RESET_CLK)
        tb.dut.rst_n.value = 1
        await ClockCycles(tb.dut.clk, RESET_CLK)
    tb.frames.clear()
    tb.bad_frames = 0
    tb.sent = 0


async def run_freeze(tb, run, prog):
    u, r, mu = run["u"], run["r"], run["mu"]
    n = len(u)
    freeze_at = run.get("freeze_at")
    tb.gap = SEQ_GAP
    tb.set_ctl(1, mu)
    await ClockCycles(tb.dut.clk, CTL_SYNC_CLK)
    for i in range(n):
        if i == freeze_at:
            await tb.drain(i)                     # step i-1 has finished and been sent
            tb.set_ctl(0, mu)                     # freeze: weights hold from step i on
            await ClockCycles(tb.dut.clk, CTL_SYNC_CLK)
            print(f"[fetal_top] adapt_en = 0 before sample {i:,} (weights frozen)", flush=True)
        await tb.send(u[i], r[i])
        prog.tick(run["file"])
    await tb.drain(n)
    if len(tb.frames) != n or tb.bad_frames:
        raise AssertionError(f"{run['file']}: {len(tb.frames)} frames for {n} samples, "
                             f"{tb.bad_frames} cut short (expected none at 24 clk/sample)")
    f = np.array(tb.frames, dtype=np.int16).reshape(-1, 3)
    return dict(u=np.array(u, np.int16), r=np.array(r, np.int16),
                y=f[:, 0], e=f[:, 1], w_mon=f[:, 2],
                sat_flag=tb.sat(), ovf_flag=tb.ovf(), bad_frames=tb.bad_frames)


@cocotb.test()
async def fetal_top(dut):
    plan = load_runlist()
    tb = DutTB(dut)
    prog = Progress(plan["total_steps"])
    for k, run in enumerate(plan["runs"]):
        await fresh_reset(tb, k == 0)
        data = await run_freeze(tb, run, prog)
        save_run(plan["cache_dir"], run, data)
        print(f"[fetal_top] run {k + 1}/{len(plan['runs'])} saved {run['file']}", flush=True)
