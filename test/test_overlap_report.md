# Filter test suite: overlap and redundancy review

## Scope

This review covers the Python files in `test/` that exercise the Verilog filter:

| File | DUT | How it runs | Oracle |
| --- | --- | --- | --- |
| `test_filter_core.py` (21 tests) | `filter_core.v` alone, internal signals visible | `make` (via `core_tests`, RTL only) | `filter_golden.AdaptiveFilter`, plus a few hand-written expectations |
| `test.py` (8 tests) | `tt_um_filter_top` through the pins (SPI in, SPI out) | `make` (RTL) and `make GATES=yes` (CI `gl_test`) | `filter_golden` via the `Golden` wrapper |
| `filter_study.py` + `study_sim.py` + `study_top.py` | `filter_core` (rtl), top level (top), netlist (netlist) | By hand only, not in CI | `filter_golden` (crosscheck, first seed of each config) |

Helpers read for context: `core_tb.py`, `dut_tb.py`, `filter_golden.py`, `tb.v`, `Makefile`.
`test_spi_unit.py` tests only the SPI blocks, so this review covers it only where it overlaps `test.py`.

Stimulus sizes below are counted in filter steps (one sample in, one frame out), taken from the loop bounds in the code.

## Summary

- **Overlap inside `test_filter_core.py`:** `test_update_random` and `test_monitor_adapting` are the same 3,000-step random loop and differ only in which outputs they check. Other near-duplicates are `test_monitor_snapshot` (covered by `test_monitor_adapting`) and the pair `test_overrun_random` / `test_monitor_dropped_samples`, which use the same schedule generator.
- **Overkill:** `test_mac_single_tap` is about 46 % of the core suite's steps (11,264 of about 24,400). It sweeps all 256 tap values at all 4 ring positions, but only ring position 0 feeds the multiplier. `test_rounding` sweeps 2,048 weights, of which only its 24 "edge" steps land on a rounding boundary. The sweep was written for the older multiplier that ignored `w[3:0]`.
- **Overlap inside `test.py`:** `test_first_samples` is a subset of `test_max_rate`. In `test_saturation_flag`, 450 random samples do a job a directed sequence of about 20 samples could do.
- **Overlap between files:** each `test.py` stream rechecks, bit for bit, the arithmetic that the core suite already checks exhaustively. The two performance tests (`test_interference_cancelling`, `test_system_identification`) make up 77 % of `test.py`'s steps. Because they also assert bit-exact equality with the golden model, their dB and weight thresholds are really properties of the Python model on fixed inputs. `test.py` is the module CI runs at gate level, so this cost is paid twice.
- **Other factors:** several comments are stale since commit `e4e8cd8` ("fix dropped weight bits"). Most assertions share a single oracle (`filter_golden`). Three tests stack extra clocks and monitors on every reset. There are real gaps: `mu_sel` is not latched per step, the saturated-`y` error-sign special cases are never tested with adaptation on, and only one SCLK frequency and phase is used at the top level.

## 1. Inventory

### 1.1 `test_filter_core.py`

| Test | What it checks | Steps | Unique coverage |
| --- | --- | ---: | --- |
| `test_reset` | State, rings and flags zero after reset; idle 100 clk | 0 | Startup reset |
| `test_step_timing` | Cycle-by-cycle FSM, `rot` pattern, `t_load` cycle, ring alignment per MAC/UPD cycle | 5 | **Yes**: the only white-box timing test |
| `test_mac_single_tap` | 4 positions × 11 weights × 256 tap values, adapt off | 11,264 | Exhaustive Booth digits per weight; mostly repeated (§2.1) |
| `test_rounding` | x = ±1, 1,024 weights with random low bits + 12 boundary weights | 2,072 | Only the 24 boundary steps (§2.2) |
| `test_saturation` | 9 directed y/e saturation cases + `sat_flag` | 9 | **Yes** |
| `test_mac_random` | 2,000 random taps/weights/r, adapt off | 2,000 | Partly covered by `test_update_random` (§2.4) |
| `test_update_sign_table` | Sign-sign table, 2 bases × 4 rotations × r ∈ {5, 0, −5}, independent oracle | 24 | **Yes** (e = 0, x = 0, sign pipeline per position) |
| `test_update_mu` | All 8 `mu_sel`, independent oracle | 16 | **Yes** |
| `test_update_saturation` | Weight clamp at ±2^13, exact-limit cases | 4 | **Yes** |
| `test_adapt_en_sampling` | `adapt_en` sampled in FIN only | 5 | **Yes** |
| `test_update_random` | 3,000 random steps, 90 % adapt, random `mu_sel`; checks y, e, full weights, `sat_flag` | 3,000 | Duplicate loop of `test_monitor_adapting` (§2.3) |
| `test_sample_spacing` | Second sample at 2..30 clk; drop boundary at 23, `ovf_flag` | 58 | **Yes**: the boundary sweep |
| `test_max_rate` | 500 samples at exactly 23 clk | 500 | Boundary already in `test_sample_spacing` (§2.6) |
| `test_overrun_random` | 1,000 samples, spacing 10..40 clk; outputs, weights, `ovf_flag` | 1,000 | Shares generator with `test_monitor_dropped_samples` (§2.5) |
| `test_reset_mid_operation` | Async reset in MAC/FIN/UPD; clean state; correct steps after | ~15 | Mostly unique; overlaps `test_monitor_reset` (§2.7) |
| `test_flags_sticky` | Each flag sticky and independent; cleared by reset | ~70 | **Yes** |
| `test_monitor_frozen` | Monitor lane cycles w0..w3 with fixed weights; truncation of −65 | 12 | Subset of `test_monitor_adapting`, cheap |
| `test_monitor_adapting` | 3,000 random steps; monitor = pre-update weight `n % 4` | 3,000 | Duplicate loop of `test_update_random` (§2.3) |
| `test_monitor_snapshot` | Adapt 301, freeze, read 4 weights; × 3 | 915 | Covered by `test_monitor_adapting` (§2.3) |
| `test_monitor_dropped_samples` | Monitor index advances per output, not per input | 400 | Merge candidate with `test_overrun_random` (§2.5) |
| `test_monitor_reset` | `mon_k` restarts after reset in MAC/UPD after 1–3 outputs | ~40 | Overlaps `test_reset_mid_operation` (§2.7) |

Total: about 24,400 steps. The four largest (`mac_single_tap`, `update_random`, `monitor_adapting`, `rounding`) are about 80 % of it.

### 1.2 `test.py`

| Test | What it checks | Steps | Unique coverage |
| --- | --- | ---: | --- |
| `test_reset_pins` | Pins idle after reset, FS_OUT high, `uio_oe`/`uio_out` = 0 | 0 | **Yes** (pin level, GL) |
| `test_first_samples` | 50 random samples, mu_sel 7, gap 5; bit-exact y, e, w | 50 | **No** (§3.1) |
| `test_partial_frames` | 28 aborted SPI frames (1–7 bits) interleaved with 28 good ones | 28 + 28 | **Yes** at integration level (§4.2) |
| `test_max_rate` | 400 samples at 12 SCLK = 24 clk, no drops, bit-exact | 400 | **Yes**: SPI throughput limit |
| `test_overrun` | 100 samples at 20 clk; some dropped; `ovf` pin sticky | 100 | **Yes** (pin); frame contents not checked |
| `test_saturation_flag` | `sat` pin stays 0 on small input, sets, stays set | 450 | Pin wiring + stickiness; oversized (§3.2) |
| `test_interference_cancelling` | 2,000 samples; ≥ 10 dB interference reduction | 2,000 | Algorithm property (§4.1) |
| `test_system_identification` | 1,500 samples, two `mu_sel` phases; weights within 3/64; error ≥ 20 dB below r | 1,500 | Algorithm property (§4.1) |

Total: about 4,550 steps, of which the two performance tests are 3,500 (77 %).

### 1.3 Study scripts

`study_sim.py` and `study_top.py` are drivers with no assertions of their own. They record outputs to `.npz` files. The test-like part is `filter_study.crosscheck()`, a bit-exact comparison with the golden model on the first seed of each configuration. In the quick RTL profile that is about 40 configurations and about 37,000 steps. It also runs `check_monitor()`; `warn_headroom()` only prints warnings.

## 2. Overlap within `test_filter_core.py`

### 2.1 `test_mac_single_tap`: four positions through one multiplier

The multiplier only ever reads ring position 0 (`w0_mul = w[0]`, `x0_ext = {x[0], 1'b0}`). The other positions reach it by rotation. Ring alignment is already checked cycle by cycle in `test_step_timing` and indirectly by every multi-tap test. Positions 1–3 therefore repeat the same 2,816-step multiplier sweep three more times. The random values on the other taps also do nothing, because their weights are 0 and adaptation is off.

**Suggestion:** do the full 256 × 11 sweep at position 0 only, plus a few tap values per weight at positions 1–3 to keep a direct alignment check. That is about 3,100 steps instead of 11,264.

### 2.2 `test_rounding`: mostly not testing rounding

With x = ±1 the product is ±w, so y = round(w / 4096) can only be −2..2. The rounding boundary is w ≡ 2048 (mod 4096). Only the 12 `edges` values per sign sit on it, which is 24 of the 2,072 steps. The 1,024-value sweep dates from before `e4e8cd8`, when the multiplier used `w[13:4]` and sweeping the top 10 bits was the point. What the sweep still adds (the +X and −X Booth paths for each weight pattern) is covered by `test_mac_single_tap` and `test_mac_random`.

**Suggestion:** keep the edge cases. Add multi-tap exact-half cases, for example x = [1, 1, 0, 0] with w = [1024, 1024, 0, 0] (acc = 2048) and the negative mirror. Drop the sweep.

### 2.3 `test_update_random`, `test_monitor_adapting` and `test_monitor_snapshot`

`test_update_random` and `test_monitor_adapting` use the same loop: 3,000 steps of random u and r, adaptation on with probability 0.9, random `mu_sel` 0–7, and y/e compared with the model each step. They differ only in start state and in what else they check:

| | `test_update_random` | `test_monitor_adapting` |
| --- | --- | --- |
| Start weights | random | zero |
| Full weights each step | yes | no |
| `sat_flag` each step | yes | no |
| Monitor lane each step | no | yes |

One 3,000-step loop could check all four outputs. Random start weights are the better choice because they reach saturation and the clamp more often.

`test_monitor_snapshot` (915 steps) freezes adaptation and reads 4 monitor values. `test_monitor_adapting` already compares every monitor reading with the model's pre-update weight, and `test_monitor_frozen` covers readout with adaptation off. The snapshot is the user's real workflow, but `test.py::test_system_identification` already does exactly that at pin level.

### 2.4 `test_mac_random` vs `test_update_random`

Both check y and e for random inputs. `test_update_random` covers the datapath with weights that drift from a random start. `test_mac_random` adds fresh random weights and taps on every step, which spreads coverage more evenly over the weight range. The overlap is partial. 2,000 steps is generous, but this test is a reasonable cross-check and lower priority than §2.1–2.3.

### 2.5 `test_overrun_random` vs `test_monitor_dropped_samples`

Both build their schedule with the same rule (spacing `randint(10, 40)`), predict drops with `accepted()`, and assert `ovf_flag == 1`. One checks y, e and weights; the other checks the monitor index. If `run_schedule()` also checked the monitor lane against the model's pre-update weights, the second test would not be needed (400 steps).

### 2.6 Rate tests

`test_sample_spacing` is the boundary test: spacings 22, 23 and 24 sit in its sweep. `test_max_rate` (500 samples at exactly 23 clk) repeats the s = 23 case 500 times. Back-to-back steps with no idle cycle are worth one longer run, but about 20–50 samples is enough, since nothing in the FSM changes after the first few steps. `test_overrun_random` also covers spacings ≥ 23.

### 2.7 Reset tests

- `test_reset_mid_operation` resets in MAC, FIN and UPD and checks state, rings, flags and a few steps afterwards. It does not check the monitor lane.
- `test_monitor_reset` resets in MAC and UPD after 1–3 outputs and checks only the monitor lane restart.
- `check_clean_after_reset()` repeats most of `test_reset`.
- The `fill()` setup in `test_reset_mid_operation` repeats the flag-setting sequence from `test_flags_sticky`.

Adding a monitor-lane check to `check_clean_after_reset()`, and looping it over the 1–3 prior outputs, would merge the two reset tests.

### 2.8 Small overlaps worth keeping

`test_update_sign_table` and `test_update_mu` both check the sign-sign update against hand-written expectations. The sign table covers e = 0 and every sign at every position. The second matters because `x_pos_q`/`x_neg_q` read `x[1]` during UPD and `x[0]` otherwise. `test_update_mu` covers all step sizes. Both take under 50 steps and are among the few checks independent of the golden model. `test_monitor_frozen` is a cheap, readable subset of `test_monitor_adapting`.

## 3. Overlap within `test.py`

### 3.1 `test_first_samples` is a subset of `test_max_rate`

Both stream random full-range pairs and compare y, e and w bit-exactly. `test_first_samples` uses 50 samples at gap 5 and `mu_sel` 7. `test_max_rate` uses 400 samples at gap 4 (the tighter timing). `mu_sel` 7 with full-range random input is also covered by the second phase of `test_saturation_flag`. `test_first_samples` also repeats the body of `stream_match()` inline.

### 3.2 `test_saturation_flag` is oversized

The core suite already covers the flag logic. At the top level the test only needs to show that the flag reaches `uo_out[6]` and stays set. It uses 100 + 300 + 50 random samples and relies on random input to saturate. A directed sequence would make that certain in about 20 samples. For example, with `mu_sel` 7 and u = r = 127 the weights grow by 128 per step, and y saturates within about 8 steps. A following r = −128 then saturates e. This also matters for the gate-level run.

## 4. Overlap between files

### 4.1 Top-level streams vs core arithmetic

Every `test.py` test that calls `stream_match()` asserts bit-exact equality with the golden model. The core suite already checks that model equivalence exhaustively, with direct access to taps and weights. What only the top level can check is:

- SPI bit order and pin mapping
- the `d_tog` → 3-flop synchronizer → `d_pre`/`d_stb` path
- the 2-flop control synchronizers
- the reset synchronizer
- the transmitter framing
- all of the above on the gate-level netlist

The two performance tests are the clearest case. Their inputs are fixed seeds, and they assert that the RTL output equals the golden output. So whether 13 dB or 31 dB comes out is decided entirely by `filter_golden` on that stimulus. The threshold assertions test the algorithm, not the Verilog, and could run in pure Python in milliseconds. As RTL tests they are 3,500 more steps of the bit-exact check `test_max_rate` already does. They also overlap the `anc` and `sysid` experiments in `filter_study.py`, which sweep `mu_sel` and seeds over the same scenarios.

They still have some value: they are readable end-to-end demonstrations, and the system-ID test exercises a `mu_sel` change mid-stream. A lighter option is to assert the thresholds on the golden model alone, keep one shortened stream (a few hundred samples) through the pins, and leave the long runs to `filter_study.py`.

### 4.2 `test.py::test_partial_frames` vs `test_spi_unit.py::test_rx_aborted_frame`

These run the same scenario (CS raised after 1–7 bits) at two levels. The unit test checks that `spi_receive` discards the partial byte and leaves `d_tog` alone. The top-level test checks that no spurious strobe reaches the core. The overlap is light, both are cheap, and the top-level one also runs at gate level, where `test_spi_unit` does not. Keep both.

### 4.3 Core rate tests vs top-level rate tests

The core tests use 23 clk per sample; the top level uses 24 clk (`test_max_rate`) and 20 clk (`test_overrun`), because SPI timing comes in whole SCLK periods of 2 clk. These are different limits, so this is not redundant. `test.py::test_overrun` checks only frame count, `bad_frames` and the flag, not frame contents. That is acceptable because the core suite checks contents under drops.

### 4.4 Study crosscheck vs the regression tests

The crosscheck is the same bit-exact comparison as the core random tests and the `test.py` streams. Its unique coverage is structured input (sine, multitone, chirp, AR(1)), long runs per `mu_sel`, and long runs on the netlist. The random tests have none of these. The rate experiment (periods 10–40 clk) covers what `test_sample_spacing`, `test_max_rate` and `test_overrun_random` cover. This is not a problem, since the study's purpose is the plots and it never runs in CI. Just don't count it as regression coverage.

## 5. Other factors

### 5.1 Stale or wrong comments

| Location | Comment | Actual |
| --- | --- | --- |
| `test_filter_core.py`, above `W_SWEEP` | "multiplier uses w[13:4] (Q2.8): 15 has only the ignored low bits set" | The full 14-bit weight has been used since `e4e8cd8`; 15 is now just a small weight |
| `test_filter_core.py::test_rounding` | "1.7 x 2.8 = 3.15, drop 8 frac" | Q1.7 × Q2.12; adds 2^11, drops 12 bits |
| `filter_golden.py::step` | "Q5.19 -> Q1.7: round half up (add 2^7, drop 8 LSBs)" | Code adds `1 << 11` and shifts by 12 |
| `filter_golden.py::step` | "FIR over x[n]..x[n-7]" | 4 taps |
| `filter_golden.py` | `weights_q28()`, `load_wt()` (10-bit check) | Leftovers from the Q2.8 multiplier; unused by the tests |
| `test.py::test_system_identification` | `set_ctl(tb, g, 1, 2) # 2^-12` | `mu_sel` 2 is 2^-10 (the comment a few lines up says so) |
| `test_filter_core.py`, `filter_study.py` | `filter_golden.N_TAPS = 4` | Already the default; no effect |

### 5.2 One oracle for almost everything

Nearly every arithmetic assertion compares against `filter_golden`. If the model and the RTL share a misunderstanding (rounding direction, saturation point, sign of e under saturation), every bit-exact test passes. The independent checks are `test_step_timing`, `test_update_sign_table`, `test_update_mu`, the bounds check in `test_update_saturation`, and the monitor-lane expectations. `test_saturation` already writes the expected y and e values in its comments but only asserts against the model. Asserting those numbers directly would give the MAC/saturation path an independent check at no cost.

### 5.3 Harness: clocks and monitors pile up

`test_saturation`, `test_update_saturation` and `test_sample_spacing` create a new `CoreTB` for each case and call `reset()`. `reset()` calls `start()`, which starts another `Clock` on `clk` and another `_monitor()` coroutine, and the old ones keep running. `test_sample_spacing` does this 29 times. It is not a correctness problem today, because the clocks are in phase and each monitor writes to its own `CoreTB`, but each extra one costs simulation time. `study_sim.fresh_reset()` already avoids this, and `test_filter_core.py` has a `pulse_reset()` helper that fits here.

### 5.4 Coverage gaps hidden by the overlap

- **`mu_sel` is not latched per step.** `mu_q <= 8'd1 << mu_sel` updates every clock, while `adapt_en` is latched in FIN (and `test_adapt_en_sampling` checks that). If `mu_sel` changes during UPD, different taps in one step get different step sizes. No test covers this, and the golden model cannot express it. At the top level `mu_sel` passes through a synchronizer with no relation to sample timing, so a user changing it while streaming can hit this case. Either latch `mu_sel` in FIN or document the behavior and add a test like `test_adapt_en_sampling`.
- **Saturated-y error signs with adaptation on.** `e_pos`/`e_neg` have special cases when y saturates: e = 0 when y = 127 and r = 127, or when y = −128 and r = −128, so no update happens. `test_saturation` runs with adaptation off, so these branches are only reached by chance in the random tests (r has to land exactly on a rail, 1 in 256). Add directed cases with `adapt=True`.
- **Multi-tap exact-half rounding** (see §2.2).
- **One SCLK setting at the top level.** `DutTB` always uses 20 MHz SCLK against 40 MHz clk with a fixed 3,300 ns offset, so the CDC path is tested at a single frequency ratio and phase. `DutTB` already takes `tsclk_ns`. Running one stream test at a non-integer ratio, or at a second phase, would cover more of the synchronizer behavior.
- **Control changes while streaming at the top level.** The `set_ctl()` helper in `test.py` always drains first, so no control change ever overlaps a frame in flight.

### 5.5 Duplicated helpers

The same logic is written more than once:

- `STEP_CLK = 23` appears in `test_filter_core.py`, `study_sim.py` and `filter_study.py`.
- `accepted()` appears in `test_filter_core.py` and `filter_study.py`.
- The monitor-lane expectation appears in `test.py` (`Golden.step`), `test_filter_core.py` (`mon()` + `before`) and `filter_study.py` (`mon_expected`, `golden_rate`).
- `load_runlist`, `Progress` and `save_run` appear in both `study_sim.py` and `study_top.py`. The `study_top.py` docstring says this is deliberate.

If the timing or monitor behavior changes, each copy has to be updated by hand. Moving the shared definitions into `filter_golden.py` would remove that risk. This is a maintenance point, not an overlap in coverage.

### 5.6 Where the cost lands in CI

- `make` runs `test.py` and `test_spi_unit.py`, and runs the core suite as a dependency (RTL only).
- `gl_test` runs `test.py` on the netlist, where simulation is much slower than RTL.
- The study scripts never run in CI.

Cuts to `test.py` therefore pay off twice, and most of that time is in the two performance tests.

## 6. Recommendations

Ordered by steps saved per change. Step counts are approximate.

| # | Change | File | Steps saved |
| --- | --- | --- | ---: |
| 1 | Full sweep at position 0 only in `test_mac_single_tap`; a few points at positions 1–3 | core | ~8,200 |
| 2 | Merge `test_update_random` and `test_monitor_adapting` into one loop checking y, e, weights, monitor, `sat_flag` | core | 3,000 |
| 3 | Assert performance thresholds on the golden model; shorten or drop the RTL streams in the two performance tests | top (+GL) | up to ~3,000 |
| 4 | Keep only edge cases in `test_rounding`; add multi-tap exact-half cases | core | ~2,000 |
| 5 | Drop `test_monitor_snapshot` | core | 915 |
| 6 | Shorten core `test_max_rate` to ~50 samples | core | ~450 |
| 7 | Directed sequence in `test_saturation_flag` | top (+GL) | ~400 |
| 8 | Fold `test_monitor_dropped_samples` into `run_schedule` / `test_overrun_random` | core | 400 |
| 9 | Drop `test_first_samples` | top (+GL) | 50 |
| 10 | Merge `test_monitor_reset` into `test_reset_mid_operation` via `check_clean_after_reset()` | core | small |

Changes that add coverage at little cost:

- Assert the y/e values already written in the `test_saturation` comments (§5.2).
- Add directed saturated-y cases with adaptation on (§5.4).
- Decide on `mu_sel` latching and test it (§5.4).
- Run one top-level stream at a second SCLK ratio or phase (§5.4).
- Use `pulse_reset()` instead of a new `CoreTB` in the per-case reset loops (§5.3).
- Fix the stale comments in §5.1.

Items 1–2, 4–6, 8 and 10 together take the core suite from about 24,400 steps to about 9,500 without losing any coverage listed in §1.1. Items 3, 7 and 9 take `test.py` from about 4,550 steps to roughly 1,000–1,500, depending on how much of the performance streams you keep.
