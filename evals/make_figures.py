# plot figure_data.py results

import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt   # noqa: E402
import numpy as np                # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cases                                              # noqa: E402
import gl_set                                             # noqa: E402
import run_plan                                           # noqa: E402
from figure_data import cancel_db, curve, db, err_db, median_seed, metrics, nmsd_db, typical_seed   # noqa: E402

RUNS = gl_set.RUNS
OUT = gl_set.FIGS
W_FULL = 7.0

plt.rcParams.update({
    "font.family": "Arial", "font.size": 8.5, "axes.titlesize": 9, "axes.labelsize": 8.5,
    "legend.fontsize": 7.5, "xtick.labelsize": 7.5, "ytick.labelsize": 7.5,
    "axes.linewidth": 0.7, "axes.grid": True, "grid.color": "#dddddd", "grid.linewidth": 0.5,
    "axes.spines.top": False, "axes.spines.right": False, "legend.frameon": False,
    "savefig.facecolor": "white", "figure.facecolor": "white",
    "pdf.fonttype": 42, "mathtext.default": "regular",
})
MUC = plt.cm.tab10(np.arange(8))                          # one colour per mu_sel, used in every figure
WC = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728"]         # w0 .. w3
GREY = "#777777"


def mu_tex(m):
    return rf"$2^{{{m - 12}}}$"


NUM = [0]


def save(name, fig):
    """Saves the next figure: the numbers follow the order of the calls (the order of the report)."""
    NUM[0] += 1
    num = NUM[0]
    fname = f"fig{num:02d}_{name}"
    fig.savefig(os.path.join(OUT, fname + ".pdf"))
    plt.close(fig)
    print(f"  figure {num}: {fname}")


def run1(stage, case, seed=None):
    """One run of the case: `seed`, or the typical run of the case (median_seed)."""
    seed = median_seed(stage, case) if seed is None else seed
    with open(os.path.join(RUNS, stage, f"{case}_s{seed}.json")) as fh:
        return json.load(fh)


def xs(c):
    return np.arange(len(c["med"])) * c["stride"]


def arr(v):
    return np.array([np.nan if x is None else x for x in v], float)


def band(ax, c, color, label=None, lw=1.4, ls="-", fill=True):
    x = xs(c)
    if fill:
        ax.fill_between(x, arr(c["p10"]), arr(c["p90"]), color=color, alpha=0.18, lw=0)
    ax.plot(x, arr(c["med"]), color=color, lw=lw, ls=ls, label=label)


def levels(ax, ys, ylim, step=10):
    """Dashed lines at the threshold levels, with no text: each level is a tick of the axis."""
    for y in ys:
        ax.axhline(y, color="black", lw=0.7, ls=(0, (4, 3)))
    lo, hi = ylim
    ticks = {v for v in range(int(np.ceil(lo / step)) * step, int(hi) + 1, step)
             if all(abs(v - y) >= 0.6 * step for y in ys)} | set(ys)
    ax.set_ylim(lo, hi)
    ax.set_yticks(sorted(ticks))


MU_FAST, MU_SLOW = "#e600e6", "#8c564b"                  # step-size lines: fast mu magenta, slow mu brown
MU_LS = (0, (4, 2))


def mu_marks(ax, mu, fast):
    """A dashed vertical line at each change of the step size, in the colour of
    the new value (mu_marks_legend). mu: mu_sel at each sample; fast: the fast mu_sel."""
    mu = np.asarray(mu)
    for k in range(1, len(mu)):
        if mu[k] != mu[k - 1]:
            ax.axvline(k, color=MU_FAST if mu[k] == fast else MU_SLOW, lw=1.3, ls=MU_LS, zorder=4)


def mu_marks_legend(fast, slow, note=""):
    from matplotlib.lines import Line2D
    return [Line2D([], [], color=MU_FAST, lw=1.3, ls=MU_LS, label=r"$\mu$ changes to " + mu_tex(fast) + note),
            Line2D([], [], color=MU_SLOW, lw=1.3, ls=MU_LS, label=r"$\mu$ changes to " + mu_tex(slow) + note)]


def ref_line(ax, c, label="A"):
    """The reference case, red dashed, labelled at its right end."""
    band(ax, c, "#d62728", ls="--", fill=False, lw=1.0)
    x, y = xs(c)[-1], arr(c["med"])[-1]
    ax.annotate(label, (x, y), xytext=(-3, 3), textcoords="offset points", ha="right", va="bottom",
                fontsize=7.5, color="#d62728", fontweight="bold")


def pmin_line(ax, p_db):
    """Dotted line at the minimum error power P_min (dBFS), in the legend."""
    ax.axhline(p_db, color="black", lw=1.0, ls=":", label=r"$P_{min}$")


def floor_db(job):
    return float(db(cases.sysid_floor(job)))


def events(ax, evs):
    """A dotted vertical line at each event, with its name to the left of the line."""
    for x, label in evs:
        ax.axvline(x, color="black", lw=0.7, ls=":")
        ax.annotate(label, (x, 1.0), xycoords=("data", "axes fraction"), xytext=(-1.5, -2),
                    textcoords="offset points", ha="right", va="top", rotation=90, fontsize=6.5,
                    bbox=dict(boxstyle="square,pad=0.05", fc="white", ec="none", alpha=0.75))


def weights_panel(ax, d, h, n_max=None, title=None, step=1):
    w = np.array(d["weights"], float) / 4096
    n = len(w) if n_max is None else n_max
    x = np.arange(n)
    for k in range(4):
        ax.plot(x[::step], w[:n:step, k], color=WC[k], lw=0.8, label=f"$w_{k}$")
        hk = np.array(h(k), float)[:n] if callable(h) else np.full(n, h[k])
        ax.plot(x, hk, color=WC[k], lw=1.0, ls=(0, (5, 3)))
    ax.set_xlim(0, n)
    ax.set_xlabel("sample n")
    ax.set_ylabel("weight value")
    if title:
        ax.set_title(f"{title}, seed {d['job']['seed']}")


def wlegend(fig, top, extra=()):
    """One legend above all panels: the four weights, the dashed true values, and `extra` handles."""
    from matplotlib.lines import Line2D
    hs = [Line2D([], [], color=WC[k], lw=1.2, label=f"$w_{k}[n]$") for k in range(4)]
    hs.append(Line2D([], [], color="black", lw=1.0, ls=(0, (5, 3)), label="true value (dashed, same colour)"))
    hs += list(extra)
    fig.legend(handles=hs, ncol=5 if len(hs) <= 5 else 4, loc="upper center", bbox_to_anchor=(0.5, 1.0))
    fig.tight_layout(rect=(0, 0, 1, top))


# ---------------------------------------------------------------- strip and trade-off charts
def trade_panel(ax, pts, tkey, ykey, xlim, ylim, xlabel, ylabel):
    """pts: list of (mu_sel, case summary). Runs that never reached the level go
    in a shaded column at the right, as a hollow marker with the count."""
    lo, hi = xlim
    nv = hi * 1.6                                         # markers of the "not reached" column (log axis)
    ax.set_xscale("log")
    ax.axvspan(hi * 1.25, hi * 8, color="#eeeeee", lw=0)
    ax.annotate("not reached", (np.sqrt(hi * 1.25 * hi * 8), ylim[0]), xytext=(0, 3), textcoords="offset points",
                ha="center", va="bottom", fontsize=7)
    labels = []                                           # (x, y, text, never)
    for m, c in pts:
        t, y = c[tkey], c[ykey]
        col = MUC[m]
        never = "median" not in t
        x = nv if never else t["median"]
        ax.errorbar(x, y["median"], xerr=None if never else [[t["median"] - t["p10"]], [t["p90"] - t["median"]]],
                    yerr=[[y["median"] - y["p10"]], [y["p90"] - y["median"]]],
                    fmt="o", ms=5, color=col, mfc="white" if never else col, lw=0.9, capsize=2)
        count = "" if t["reached"] == t["n"] else f"  ({t['reached']}/{t['n']})"
        labels.append([x, y["median"], mu_tex(m) + count, never])
    gap = (ylim[1] - ylim[0]) * 0.055                     # move labels up until none overlap
    placed = []
    for lab in sorted(labels, key=lambda v: v[1]):
        ly = lab[1]
        while any(p[3] == lab[3] and abs(np.log10(p[0] / lab[0])) < 0.3 and abs(p[1] - ly) < gap for p in placed):
            ly += gap
        placed.append([lab[0], ly, lab[2], lab[3]])
        ax.annotate(lab[2], (lab[0], ly), xytext=(7, 0), textcoords="offset points", fontsize=7, va="center")
    ax.set_xlim(lo, hi * 8)
    ax.set_ylim(*ylim)
    ticks = [t for t in (30, 50, 100, 200, 500, 1000, 2000, 5000) if lo <= t <= hi]
    ax.set_xticks(ticks)
    ax.set_xticklabels([f"{t:,}" for t in ticks])
    ax.minorticks_off()
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)


def strip_panel(ax, rows, key, xlim, xlabel, log=False, color="#1f77b4"):
    """rows: list of (label, metrics.json runs for that case, case summary)."""
    lo, hi = xlim
    if log:
        ax.set_xscale("log")
        nv_lo, nv_hi = hi * 1.25, hi * 2.9
    else:
        nv_lo, nv_hi = hi + (hi - lo) * 0.04, hi + (hi - lo) * 0.2
    nv = nv_lo * 1.2 if log else nv_lo + (nv_hi - nv_lo) * 0.2   # marker; its count is written to the right
    any_never = False
    rng = np.random.default_rng(0)
    for i, (label, runs, summ) in enumerate(rows):
        vals = [r.get(key) for r in runs]
        got = np.array([v for v in vals if v is not None], float)
        y = len(rows) - 1 - i
        ax.scatter(np.clip(got, lo, hi), y + rng.uniform(-0.25, 0.25, len(got)), s=7, color=color, alpha=0.55, lw=0)
        if "median" in summ[key]:
            ax.plot([summ[key]["median"]] * 2, [y - 0.38, y + 0.38], color="black", lw=1.8)
        never = len(vals) - len(got)
        if never:
            any_never = True
            ax.scatter([nv], [y], s=28, facecolor="white", edgecolor=color, lw=1.2, zorder=3)
            ax.annotate(f"{never}/{len(vals)}", (nv, y), xytext=(6, 0), textcoords="offset points",
                        ha="left", va="center", fontsize=7)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([r[0] for r in rows][::-1])
    ax.set_ylim(-0.6, len(rows) - 0.4)
    ax.grid(axis="y", visible=False)
    if any_never:
        ax.axvspan(nv_lo, nv_hi, color="#eeeeee", lw=0)
        ax.annotate("not reached", (np.sqrt(nv_lo * nv_hi) if log else (nv_lo + nv_hi) / 2, len(rows) - 0.4),
                    xytext=(0, 2), textcoords="offset points", ha="center", va="bottom", fontsize=7)
        ax.set_xlim(lo, nv_hi)
    else:
        ax.set_xlim(lo, hi)
    if log:
        ticks = [t for t in (50, 100, 200, 500, 1000, 2000, 5000) if lo <= t <= hi]
        ax.set_xticks(ticks)
        ax.set_xticklabels([f"{t:,}" for t in ticks])
        ax.minorticks_off()
    ax.set_xlabel(xlabel)


def case_runs(m, case):
    return sorted([r for r in m["runs"] if r["case"] == case], key=lambda r: r["seed"])


# ======================================================================== sysid
def sysid_figures():
    H1 = cases.H1
    m1, ms, m2 = metrics("s1_const"), metrics("s1_sched"), metrics("s2")
    c1 = {mu: curve("s1_const", f"s1_mu{mu}", nmsd_db) for mu in range(8)}

    fig, ax = plt.subplots(figsize=(W_FULL, 3.2))
    for mu in range(8):
        band(ax, c1[mu], MUC[mu], label=r"$\mu$ = " + mu_tex(mu), fill=False, lw=1.3)
    levels(ax, [-20, -35], (-55, 5))
    ax.set(xlim=(0, 4000), xlabel="sample n", ylabel="NMSD (dB)")
    ax.legend(ncol=4, loc="upper right", bbox_to_anchor=(1, 0.93))
    fig.tight_layout()
    save("s1_nmsd_all_mu", fig)

    fig, axs = plt.subplots(2, 4, figsize=(W_FULL, 3.9), sharex=True, sharey=True)
    for mu, ax in zip(range(8), axs.flat):
        band(ax, c1[mu], MUC[mu])
        levels(ax, [-20, -35], (-55, 5), step=20)
        ax.set_title(r"$\mu$ = " + mu_tex(mu) + f"  (mu_sel {mu})")
        ax.set(xlim=(0, 4000))
        ax.set_xticks([0, 2000, 4000])
    for ax in axs[1]:
        ax.set_xlabel("sample n")
    for ax in axs[:, 0]:
        ax.set_ylabel("NMSD (dB)")
    fig.tight_layout()
    save("s1_nmsd_band_per_mu", fig)

    fig, ax = plt.subplots(figsize=(W_FULL, 3.2))
    for mu in range(8):
        band(ax, curve("s1_const", f"s1_mu{mu}", err_db), MUC[mu], label=r"$\mu$ = " + mu_tex(mu), fill=False, lw=1.3)
    pmin_line(ax, floor_db({"h": H1}))
    ax.set(xlim=(0, 4000), ylim=(-50, -10), xlabel="sample n", ylabel="error power (dBFS)")
    ax.legend(ncol=5, loc="upper right")
    fig.tight_layout()
    save("s1_error_all_mu", fig)

    fig, axs = plt.subplots(2, 2, figsize=(W_FULL, 5.9))
    pts = [(mu, m1["cases"][f"s1_mu{mu}"]) for mu in range(8)]
    trade_panel(axs[0, 0], pts, "t20", "nmsd_db", (40, 5000), (-48, -12), r"$T_{20}$ (samples, log scale)", "final NMSD (dB)")
    axs[0, 0].set_title(r"(a) time to $-$20 dB")
    trade_panel(axs[0, 1], pts, "t35", "nmsd_db", (40, 5000), (-48, -12), r"$T_{35}$ (samples, log scale)", "final NMSD (dB)")
    axs[0, 1].set_title(r"(b) time to $-$35 dB")
    trade_panel(axs[1, 0], pts, "ts", "nmsd_db", (40, 5000), (-48, -12), r"$T_{s}$ (samples, log scale)", "final NMSD (dB)")
    axs[1, 0].set_title("(c) settling time")
    axs[1, 1].axis("off")
    fig.tight_layout()
    save("s1_tradeoff", fig)

    fig, axs = plt.subplots(1, 2, figsize=(W_FULL, 2.8), sharey=True)
    seed = typical_seed([("s1_const", "s1_mu6"), ("s1_const", "s1_mu2")])   # one seed for both panels
    for ax, mu, tag in ((axs[0], 6, "(a)"), (axs[1], 2, "(b)")):
        weights_panel(ax, run1("s1_const", f"s1_mu{mu}", seed), H1, n_max=2000, title=f"{tag} constant " + r"$\mu$ = " + mu_tex(mu))
    axs[1].set_ylabel("")
    wlegend(fig, 0.9)
    save("s1_weights_fast_slow", fig)

    fig, ax = plt.subplots(figsize=(W_FULL, 3.0))
    band(ax, c1[6], GREY, label=r"constant $2^{-6}$", ls="--", fill=False, lw=1.1)
    band(ax, c1[2], "black", label=r"constant $2^{-10}$", ls="--", fill=False, lw=1.1)
    for col, t in zip(("#1f77b4", "#ff7f0e", "#2ca02c"), (250, 500, 1000)):
        band(ax, curve("s1_sched", f"s1_f6s2at{t}", nmsd_db), col, label=r"$2^{-6} \rightarrow 2^{-10}$" + f" at n = {t:,}", fill=t == 250)
    levels(ax, [-20, -35], (-50, 5))
    ax.set(xlim=(0, 1500), xlabel="sample n", ylabel="NMSD (dB)")
    ax.legend(loc="upper right", bbox_to_anchor=(1, 0.93))
    fig.tight_layout()
    save("s1_schedule_nmsd", fig)

    fig, ax = plt.subplots(figsize=(W_FULL, 3.0))
    band(ax, curve("s1_const", "s1_mu6", err_db), GREY, label=r"constant $2^{-6}$", ls="--", fill=False, lw=1.1)
    band(ax, curve("s1_const", "s1_mu2", err_db), "black", label=r"constant $2^{-10}$", ls="--", fill=False, lw=1.1)
    for col, t in zip(("#1f77b4", "#ff7f0e", "#2ca02c"), (250, 500, 1000)):
        band(ax, curve("s1_sched", f"s1_f6s2at{t}", err_db), col, label=r"$2^{-6} \rightarrow 2^{-10}$" + f" at n = {t:,}", fill=t == 250)
    pmin_line(ax, floor_db({"h": H1}))
    ax.set(xlim=(0, 1500), ylim=(-50, -10), xlabel="sample n", ylabel="error power (dBFS)")
    ax.legend(loc="upper right")
    fig.tight_layout()
    save("s1_schedule_error", fig)

    fig, ax = plt.subplots(figsize=(W_FULL, 2.8))
    d = run1("s1_sched", "s1_f6s2at250")
    weights_panel(ax, d, H1, n_max=1500)
    mu_marks(ax, d["mu"][:1500], fast=6)
    wlegend(fig, 0.87, mu_marks_legend(6, 2)[1:])   # a schedule has only the change to slow
    save("s1_schedule_weights", fig)

    s2 = [("ref", "A  reference"), ("delay", "B  single tap"), ("echo", "C  two taps"), ("coloured", "D  correlated input"),
          ("long", "E  16-tap plant"), ("noise02", r"F  noise $\sigma$ = 0.02"), ("noise06", r"G  noise $\sigma$ = 0.06"),
          ("sine", "H  sine input"), ("multitone", "I  three-tone input"), ("chirp", "J  chirp input")]
    ref_c = curve("s1_sched", "s1_f6s2at250", nmsd_db)
    fig, axs = plt.subplots(5, 2, figsize=(W_FULL, 9.2), sharex=True, sharey=True)
    for (k, label), ax in zip(s2, axs.flat):
        band(ax, ref_c if k == "ref" else curve("s2", f"s2_{k}", nmsd_db), "#1f77b4", label=label)
        if k != "ref":
            ref_line(ax, ref_c)
        levels(ax, [-20, -35], (-55, 10))
        ax.set_title(label)
        ax.set(xlim=(0, 4000))
    for ax in axs[:, 0]:
        ax.set_ylabel("NMSD (dB)")
    for ax in axs[-1]:
        ax.set_xlabel("sample n")
    fig.tight_layout()
    save("s2_nmsd_per_case", fig)

    ref_e = curve("s1_sched", "s1_f6s2at250", err_db)
    fig, axs = plt.subplots(5, 2, figsize=(W_FULL, 9.2), sharex=True, sharey=True)
    for (k, label), ax in zip(s2, axs.flat):
        job = {"h": H1} if k == "ref" else {"h": H1, **run_plan.S2_CASES[k]}
        band(ax, ref_e if k == "ref" else curve("s2", f"s2_{k}", err_db), "#1f77b4", label=label)
        if k != "ref":
            ref_line(ax, ref_e)
        pmin_line(ax, floor_db(job))
        ax.set_title(label)
        ax.set(xlim=(0, 4000), ylim=(-50, -5))
    for ax in axs[:, 0]:
        ax.set_ylabel("error power (dBFS)")
    for ax in axs[-1]:
        ax.set_xlabel("sample n")
    fig.tight_layout()
    save("s2_error_per_case", fig)

    fig, axs = plt.subplots(5, 2, figsize=(W_FULL, 9.2), sharex=True)
    pairs = [("s1_sched", "s1_f6s2at250") if k == "ref" else ("s2", f"s2_{k}") for k, _ in s2]
    seed = typical_seed(pairs)                            # one seed for all panels
    for (k, label), ax, pair in zip(s2, axs.flat, pairs):
        d = run1(*pair, seed)
        weights_panel(ax, d, d["job"]["h"][:4], step=2, title=label)
        ax.set_xlabel("")
    for ax in axs[-1]:
        ax.set_xlabel("sample n")
    wlegend(fig, 0.96)
    save("s2_weights_per_case", fig)

    rows = []
    for k, label in s2:
        if k == "ref":
            rows.append((label, case_runs(ms, "s1_f6s2at250"), ms["cases"]["s1_f6s2at250"]))
        else:
            rows.append((label, case_runs(m2, f"s2_{k}"), m2["cases"][f"s2_{k}"]))
    fig, axs = plt.subplots(4, 1, figsize=(W_FULL, 11.0))
    strip_panel(axs[0], rows, "t20", (50, 2000), r"(a) $T_{20}$ (samples, log scale)", log=True)
    strip_panel(axs[1], rows, "t35", (200, 5000), r"(b) $T_{35}$ (samples, log scale)", log=True)
    strip_panel(axs[2], rows, "ts", (200, 5000), r"(c) settling time $T_{s}$ (samples, log scale)", log=True)
    strip_panel(axs[3], rows, "nmsd_db", (-48, 5), "(d) final NMSD (dB)", color="#2ca02c")
    fig.tight_layout()
    save("s2_strips", fig)

    # S3: the plant changes from H1 to H2 at S3_CHANGE
    H2, ch, n3 = cases.H2, run_plan.S3_CHANGE, run_plan.S3_N
    ev = [(ch, r"plant $H_1 \rightarrow H_2$")]
    fig, axs = plt.subplots(2, 1, figsize=(W_FULL, 5.6), sharex=True)
    for ax, fn, tag in ((axs[0], nmsd_db, "(a) NMSD"), (axs[1], err_db, "(b) error power")):
        band(ax, curve("s3", "s3_change", fn), "#1f77b4", label="plant change at n = " + f"{ch:,}")
        ref_line(ax, curve("s3", "s3_nochg", fn), label="no change")
        events(ax, ev)
        ax.set_title(tag)
    levels(axs[0], [-20, -35], (-55, 15))
    axs[0].set_ylabel("NMSD (dB)")
    pmin_line(axs[1], floor_db({"h": H1}))
    axs[1].set(xlim=(0, n3), ylim=(-50, -5), xlabel="sample n", ylabel="error power (dBFS)")
    axs[1].legend(loc="upper right")
    fig.tight_layout()
    save("s3_nmsd_error", fig)

    fig, ax = plt.subplots(figsize=(W_FULL, 2.8))
    d = run1("s3", "s3_change")
    weights_panel(ax, d, lambda j: [H1[j]] * ch + [H2[j]] * (n3 - ch), step=2, title="typical run")
    events(ax, ev)
    mu_marks(ax, d["mu"], fast=6)
    wlegend(fig, 0.87, mu_marks_legend(6, 2)[1:])
    save("s3_weights", fig)


# =========================================================================== ic
def waveforms(d, name, lim=0.85):
    """r, e and s at the start of an ic run and after convergence (schedule 2^-7 -> 2^-9 at 500)."""
    s = np.array(cases.ic_signal(d["job"]))
    r = np.array([p[1] for p in d["pairs"]], float) / 128
    e = np.array([f[1] for f in d["frames"]], float) / 128
    fig, axs = plt.subplots(2, 1, figsize=(W_FULL, 4.4), sharey=True)
    for ax, k0, tag in ((axs[0], 0, r"(a) samples 0 to 230: start of the run ($\mu$ = $2^{-7}$)"),
                        (axs[1], 3700, r"(b) samples 3,700 to 3,930: after convergence ($\mu$ = $2^{-9}$)")):
        k = np.arange(k0, k0 + 231)
        ax.plot(k, r[k], color="#aaaaaa", lw=0.9, label="r[n]: sensor input (signal + interference)")
        ax.plot(k, e[k], color="#1f77b4", lw=1.1, label="e[n]: chip output")
        ax.plot(k, s[k], color="black", lw=1.1, ls="--", label="s[n]: wanted signal")
        ax.set(xlim=(k0, k0 + 230), ylim=(-lim, lim), ylabel="amplitude (full scale = 1)", title=tag)
    axs[1].set_xlabel("sample n")
    axs[0].legend(ncol=3, loc="lower left", fontsize=7)
    fig.tight_layout()
    save(name, fig)


def ic_figures():
    P1, P2 = cases.P1, cases.P2
    m1, ms, m3 = metrics("i1_const"), metrics("i1_sched"), metrics("i3")
    c1 = {mu: curve("i1_const", f"i1_mu{mu}", cancel_db) for mu in range(8)}

    fig, ax = plt.subplots(figsize=(W_FULL, 3.2))
    for mu in range(8):
        band(ax, c1[mu], MUC[mu], label=r"$\mu$ = " + mu_tex(mu), fill=False, lw=1.3)
    levels(ax, [10, 20], (-5, 35))
    ax.set(xlim=(0, 4000), xlabel="sample n", ylabel="cancellation C (dB)")
    ax.legend(ncol=4, loc="upper left")
    fig.tight_layout()
    save("i1_cancel_all_mu", fig)

    fig, axs = plt.subplots(2, 4, figsize=(W_FULL, 3.9), sharex=True, sharey=True)
    for mu, ax in zip(range(8), axs.flat):
        band(ax, c1[mu], MUC[mu])
        levels(ax, [10, 20], (-5, 35))
        ax.set_title(r"$\mu$ = " + mu_tex(mu) + f"  (mu_sel {mu})")
        ax.set(xlim=(0, 4000))
        ax.set_xticks([0, 2000, 4000])
    for ax in axs[1]:
        ax.set_xlabel("sample n")
    for ax in axs[:, 0]:
        ax.set_ylabel("C (dB)")
    fig.tight_layout()
    save("i1_cancel_band_per_mu", fig)

    fig, axs = plt.subplots(1, 2, figsize=(W_FULL, 3.1))
    pts = [(mu, m1["cases"][f"i1_mu{mu}"]) for mu in range(8)]
    trade_panel(axs[0], pts, "t10", "cancel_db", (100, 5000), (0, 28), r"$T_{10}$ (samples, log scale)", "settled cancellation (dB)")
    axs[0].set_title("(a) time to 10 dB")
    trade_panel(axs[1], pts, "t20", "cancel_db", (100, 5000), (0, 28), r"$T_{20}$ (samples, log scale)", "settled cancellation (dB)")
    axs[1].set_title("(b) time to 20 dB")
    fig.tight_layout()
    save("i1_tradeoff", fig)

    # I1c: the three slowest step sizes for 8,000 samples
    fig, axs = plt.subplots(1, 3, figsize=(W_FULL, 2.9), sharey=True)
    for ax, mu in zip(axs, run_plan.I1_LONG_MU):
        band(ax, curve("i1_long", f"i1long_mu{mu}", cancel_db), MUC[mu])
        levels(ax, [10, 20], (-5, 35))
        events(ax, [(4000, "end of an I1a run")])
        ax.set(xlim=(0, run_plan.I1_LONG_N), xlabel="sample n")
        ax.set_xticks([0, 2000, 4000, 6000, 8000])
        ax.set_title(r"$\mu$ = " + mu_tex(mu) + f"  (mu_sel {mu})")
    axs[0].set_ylabel("cancellation C (dB)")
    fig.tight_layout()
    save("i1c_slow_mu_8000", fig)

    fig, ax = plt.subplots(figsize=(W_FULL, 3.0))
    band(ax, c1[5], GREY, label=r"constant $2^{-7}$", ls="--", fill=False, lw=1.1)
    band(ax, c1[3], "black", label=r"constant $2^{-9}$", ls="--", fill=False, lw=1.1)
    for col, t in zip(("#1f77b4", "#ff7f0e", "#2ca02c"), (500, 1000, 1500)):
        band(ax, curve("i1_sched", f"i1_f5s3at{t}", cancel_db), col, label=r"$2^{-7} \rightarrow 2^{-9}$" + f" at n = {t:,}", fill=t == 500)
    levels(ax, [10, 20], (-5, 35))
    ax.set(xlim=(0, 4000), xlabel="sample n", ylabel="cancellation C (dB)")
    ax.legend(loc="upper left", ncol=2)
    fig.tight_layout()
    save("i1_schedule_cancel", fig)

    d = run1("i1_sched", "i1_f5s3at500")
    fig, ax = plt.subplots(figsize=(W_FULL, 2.8))
    weights_panel(ax, d, P1)
    mu_marks(ax, d["mu"], fast=5)
    wlegend(fig, 0.87, mu_marks_legend(5, 3)[1:])
    save("i1_schedule_weights", fig)

    waveforms(d, "i1_waveforms")

    # I2: one panel per host rule; the step-size marks are those of the typical run of the rule
    rules = [("sched", "schedule only (no re-raise)"), ("r3_l15", "R = 3 dB; L = 1.5 dB, K = 2"),
             ("r3_l05", "R = 3 dB; L = 0.5 dB, K = 4"), ("r6_l15", "R = 6 dB; L = 1.5 dB, K = 2"),
             ("r6_l05", "R = 6 dB; L = 0.5 dB, K = 4")]
    ev = [(run_plan.I2_CHANGE, r"path $P_1 \rightarrow P_2$"), (run_plan.I2_FREEZE, "adaptation off")]
    from matplotlib.lines import Line2D
    seed = typical_seed([("i2", f"i2_{k}") for k, _ in rules])   # one seed for all panels (and Figure i2_weights)
    fig, axs = plt.subplots(5, 1, figsize=(W_FULL, 9.4), sharex=True, sharey=True)
    for (k, label), ax, tag in zip(rules, axs, "abcde"):
        band(ax, curve("i2", f"i2_{k}", cancel_db), "#1f77b4")
        levels(ax, [20], (-10, 35))
        ax.set(xlim=(0, run_plan.I2_N), ylabel="C (dB)")
        events(ax, ev)
        d = run1("i2", f"i2_{k}", seed)
        mu_marks(ax, d["mu"], fast=5)
        ax.set_title(f"({tag}) {label}; step-size lines: seed {d['job']['seed']}")
    axs[-1].set_xlabel("sample n")
    hs = [Line2D([], [], color="#1f77b4", lw=1.4, label="median of 50 runs (band: 10th to 90th percentile)")]
    hs += mu_marks_legend(5, 3, " (typical run)")
    fig.legend(handles=hs, ncol=3, loc="upper center", bbox_to_anchor=(0.5, 1.0))
    fig.tight_layout(rect=(0, 0, 1, 0.965))
    save("i2_cancel_per_rule", fig)

    fig, axs = plt.subplots(5, 1, figsize=(W_FULL, 9.4), sharex=True, sharey=True)
    for (k, label), ax, tag in zip(rules, axs, "abcde"):
        d = run1("i2", f"i2_{k}", seed)
        weights_panel(ax, d, lambda j: [P1[j]] * run_plan.I2_CHANGE + [P2[j]] * (run_plan.I2_N - run_plan.I2_CHANGE),
                      step=3, title=f"({tag}) {label}")
        events(ax, ev)
        mu_marks(ax, d["mu"], fast=5)
        ax.set_xlabel("")
    axs[-1].set_xlabel("sample n")
    wlegend(fig, 0.955, mu_marks_legend(5, 3))
    save("i2_weights", fig)

    i3 = [("ref", "A  reference"), ("hum", "B  sine interference"), ("long", "C  16-tap path"),
          ("isr_p10", "D  ISR +10 dB"), ("isr_m10", "E  ISR $-$10 dB")]
    ref_c = curve("i1_sched", "i1_f5s3at500", cancel_db)
    fig, axs = plt.subplots(3, 2, figsize=(W_FULL, 5.8), sharex=True, sharey=True)
    for (k, label), ax in zip(i3, axs.flat):
        band(ax, ref_c if k == "ref" else curve("i3", f"i3_{k}", cancel_db), "#1f77b4", label=label)
        if k != "ref":
            ref_line(ax, ref_c)
        levels(ax, [10, 20], (-5, 40))
        ax.set_title(label)
        ax.set(xlim=(0, 4000))
    axs.flat[-1].axis("off")
    for ax in axs[:, 0]:
        ax.set_ylabel("C (dB)")
    for ax in (axs[2, 0], axs[1, 1]):
        ax.set_xlabel("sample n")
        ax.xaxis.set_tick_params(labelbottom=True)
    fig.tight_layout()
    save("i3_cancel_per_case", fig)

    rows = []
    for k, label in i3:
        if k == "ref":
            rows.append((label, case_runs(ms, "i1_f5s3at500"), ms["cases"]["i1_f5s3at500"]))
        else:
            rows.append((label, case_runs(m3, f"i3_{k}"), m3["cases"][f"i3_{k}"]))
    fig, axs = plt.subplots(3, 1, figsize=(W_FULL, 5.4))
    strip_panel(axs[0], rows, "t10", (50, 5000), r"(a) $T_{10}$ (samples, log scale)", log=True)
    strip_panel(axs[1], rows, "cancel_db", (0, 30), "(b) settled cancellation (dB)", color="#2ca02c")
    strip_panel(axs[2], rows, "snr_out_db", (0, 30), "(c) output SNR (dB)", color="#9467bd")
    fig.tight_layout()
    save("i3_strips", fig)

    waveforms(run1("i3", "i3_isr_p10"), "i3_isr_p10_waveforms", lim=0.6)


def main():
    os.makedirs(OUT, exist_ok=True)
    sysid_figures()
    ic_figures()


if __name__ == "__main__":
    main()
