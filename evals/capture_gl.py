import json
import os
import time

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

import cases
import filter_golden
from dut_tb import DutTB

filter_golden.N_TAPS = 4
OUT_DIR = os.environ["OUT_DIR"]
with open(os.environ["JOBS"]) as fh:
    JOB_LIST = json.load(fh)


class BlockControl:
    def __init__(self, c):
        self.c = c
        self.raised = False                      # step size increased?
        self.quiet = 0                           # num low error blocks
        self.history = []                        # error power of recent normal blocks (linear)
        self.raises, self.lowers = [], []

    def mu_sel(self, start, scheduled, prev_e):
        c = self.c
        if start < c["from"] or not prev_e:
            return scheduled
        p = sum((x / 128) ** 2 for x in prev_e) / len(prev_e)       # power of prior error block
        recent = self.history[-c["base_blocks"]:]
        base = sum(recent) / len(recent) if recent else None        # average error power in prev blocks
        if not self.raised:                                         # step size increase control conditions
            if len(self.history) >= c["base_blocks"] and p > base * 10 ** (c["raise_db"] / 10):
                self.raised, self.quiet = True, 0
                self.raises.append(start)
            else:
                self.history.append(p)
        else:                                                       # step size decrease control conditions
            self.quiet = self.quiet + 1 if p < base * 10 ** (c["lower_db"] / 10) else 0
            if self.quiet >= c["lower_blocks"]:
                self.raised = False
                self.lowers.append(start)
        return c["fast"] if self.raised else scheduled


class ChipWeights:
    # reading 14b weights directly from netlist FF
    def __init__(self, dut):
        top = dut.user_project
        h = {x._name: x for x in top if x._name.startswith(("u_core.w", "u_core.go"))}
        self.bits = [[h[f"u_core.w0_mul[{b}]" if k == 0 else f"u_core.w[{k}][{b}]"] for b in range(14)]
                     for k in range(4)]
        self.go, self.clk = h["u_core.go"], dut.clk
        self.before = []                         # weights before each step
        self.task = cocotb.start_soon(self._watch())

    def read(self):
        out = []
        for bits in self.bits:
            v = sum(int(x.value) << b for b, x in enumerate(bits))
            out.append(v - (1 << 14) if v >= 1 << 13 else v)
        return out

    async def _watch(self):
        while True:
            await RisingEdge(self.go)
            await FallingEdge(self.clk)
            self.before.append(self.read())


def segments(job, n):
    # divide run into groups of constant controls
    starts = {s for s, _ in job["mu"]}
    if "freeze" in job:
        starts.add(job["freeze"])
    if "control" in job:
        starts.update(range(0, n, job["control"]["block"]))
    starts = sorted(s for s in starts if s < n)
    return list(zip(starts, starts[1:] + [n]))


async def run_job(dut, job):
    pairs = cases.pairs(job)
    n = len(pairs)
    tb = DutTB(dut)
    await tb.reset()
    chip_w = ChipWeights(dut)
    f = filter_golden.AdaptiveFilter()
    ctl = BlockControl(job["control"]) if "control" in job else None
    frames, weights, mus, ens = [], [], [], []
    t0 = time.monotonic()
    cur = None
    for start, end in segments(job, n):
        frozen = start >= job.get("freeze", n)
        m = [mm for s, mm in job["mu"] if s <= start][-1]     # extract LR controls
        if ctl is not None and not frozen:
            m = ctl.mu_sel(start, m, [fr[1] for fr in frames[-job["control"]["block"]:]])
        en = 0 if frozen else 1
        if (en, m) != cur:                                    # apply configs to sw model and hardware
            await tb.drain(tb.sent)
            tb.set_ctl(en, m)
            f.adapt_en, f.mu_q = bool(en), 1 << m
            await ClockCycles(dut.clk, 5)
            cur = (en, m)
        exp = []
        for k in range(start, end):
            w = f.w[k % 4] >> 6                  # frame k carries weight k mod 4
            y, e = f.step(*pairs[k])
            exp.append((y, e, w))
            weights.append(list(f.w))
            mus.append(m)
            ens.append(en)
        n0 = len(tb.frames)
        for u, r in pairs[start:end]:
            await tb.send(u, r)
        await tb.drain(n0 + end - start)
        got = tb.frames[n0:]
        assert tb.bad_frames == 0, f"{job['name']}: {tb.bad_frames} frames cut short"
        assert got == exp, f"{job['name']}: chip frames differ from the golden model"
        frames += got
    chip_w.task.cancel()
    after = chip_w.before[1:] + [chip_w.read()]  # the weights after each step
    assert len(after) == n, f"{job['name']}: {len(chip_w.before)} steps seen for {n} samples"
    bad = next((k for k in range(n) if after[k] != weights[k]), None)
    assert bad is None, (f"{job['name']}: chip weights differ from the golden model after sample "
                         f"{bad}: {after[bad]} vs {weights[bad]}")
    weights = after
    wall = time.monotonic() - t0
    out = {"job": job, "pairs": pairs, "frames": frames, "weights": weights, "mu": mus, "wall_s": wall}
    if "freeze" in job:
        out["adapt_en"] = ens
    if ctl is not None:
        out["raises"], out["lowers"] = ctl.raises, ctl.lowers
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, f"{job['name']}.json"), "w") as fh:
        json.dump(out, fh)
    dut._log.info(f"{job['name']}: {n} samples in {wall:.1f} s ({n / wall:.0f} samples/s), bit-exact")


def _make(job):
    async def test(dut):
        await run_job(dut, job)
    test.__name__ = test.__qualname__ = f"job_{job['name']}"
    return cocotb.test()(test)


for _job in JOB_LIST:
    globals()[f"job_{_job['name']}"] = _make(_job)
