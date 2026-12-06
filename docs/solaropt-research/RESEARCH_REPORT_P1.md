# SolarOpt Research Edition — P1 Engineering & Benchmark Report (F13 + T09–T11)

**Date:** 2026-12-06 | **Publication State:** `DRAFT_RESEARCH` | **Branch:** `research/p0-foundation` | **Base Commit:** `12736ed7b2841a72e935cac1aabf305f0838590e`  
**Hardware:** Intel Core i5-1135G7 (8 logical CPUs, 7.68 GiB RAM, Intel Iris Xe, **no CUDA GPU**), Windows 10 AMD64, Python 3.11.8, `threads=1`, **100% offline**.

> [!IMPORTANT]
> **Safety & Scientific Claim Boundary:** Every result in this report is `DRAFT_RESEARCH` for preliminary design screening and algorithm evaluation ONLY. None of these experiments certify structural load capacity, fire safety (PCCC), electrical protection, actual metered energy yield, or financial payback.

---

## 1. Executive Summary

Following owner approval after Gate G3 (`RESEARCH_REPORT_P0.md`), we executed four CPU-offline engineering & P1 research milestones — each verified with cold-eyed red-team audits (`0 CRITICAL / 0 HIGH`) and full regression testing (**467/467 backend tests** = 402 legacy + 65 research; **87/87 frontend tests** + `tsc` + `vite build`):

1. **Production CV Regression Fix (`F13` in `backend/app/services/roof_extract.py`):**
   - Replaced raw unguarded edge color flipping in `_refine_band` with inscribed-radius band capping, connected-component core pruning, post-convergence Lab separability verification (`>= 0.90` on both inner and ring), and scale-invariant isoperimetric roughness ($P/\sqrt{A}$) anti-shatter guards, plus tighter Douglas-Peucker valid-outline recovery (`_simplify_valid_outline`, zero silent `buffer(0)`).
   - **Nacala `test/01` (50 real CC0-1.0 aerial roofs):** Recovered mean IoU from **`0.69461`** (43/50 extracted, 7 failed, 6 self-intersections) to **`0.85093`** (**+0.15632** vs pre-fix `HEAD`, **+0.00069** vs legacy STEP4 `0.85024`; median **`0.89776`**, `45/50 >= 0.75`, `49/50` extracted, **`0`** self-intersections).
   - **Soft-edge JPEG angled drone roof (`c1de1b7` use case):** Preserved full **`0.990`** IoU (vs `0.825` without band refinement).
   - **`D2 GeoRoof-PromptBench` (`24` positive + `2` negative):** `GT_BOX` improved **`0.9567 -> 0.9609`** (`24/24 >= 0.75`, `A1 - A0 = +0.2106`, 95% CI `[+0.1566, +0.2618]`); `JITTER_BOX` reduced failures `4/48 -> 3/48` with an honest `-0.0267` mean IoU trade-off (`0.6236 -> 0.5969`) on severely clipped synthetic jitter boxes; negative controls stayed `2/2` (`100% empty_correct`).

2. **Robust Multi-Scenario Optimization & `ASK_ENGINEER` Policy (`T09` / `E09`):**
   - Verified `R2_robust_maxmin` CP-SAT **4/4 (100%) exact integer parity** against an AST-isolated stdlib-only exact robust bitmask oracle (`n <= 14`, `robustness/oracle_robust.py`).
   - Across **12 stratified `D1 RoofSimBench` roofs** trained on `S_design` (`8` scenarios) and evaluated as **strictly fixed layouts** on unseen `S_heldout` (`12` scenarios): `R2_robust_maxmin` raised held-out hard feasibility from **`33.33%` (`R0_nominal`, `0/12` all-feasible) to `90.97%` (`+57.64` pp, beating `R0` on `12/12` roofs)** at median `41.9 ms` solve time, paying an honestly quantified **`41.07%` nominal price of robustness**.
   - **Scientific ablation insight:** Separating `R1_intersection_nominal` from `R2_robust_maxmin` proved that when a uniform multiplicative irradiance shock (`-15%`) dominates worst-case energy, the feasibility gain comes from the **hard intersection constraint set (`R1 == R2`)**; the max-min objective (`R2 > R1`) yields strictly higher worst-case energy (`+16.6%` on `rob_ora_shading_maxmin`) specifically under **spatially non-uniform shading perturbations**.
   - **Illegal re-optimization bias diagnostic:** Moving panels per scenario on `S_heldout` overstated worst-case energy by **`+6.59%` mean / `+14.30%` max** relative to fixed `R2`.

3. **Conservative Per-Instant `(tile, t)` Space-Time Shadow Invalidation (`T10` / `E10`):**
   - Directly resolved the `E06` `obstacle_height` bottleneck (`0.996x`) via fixed `2.0 m` world-frame tiling, cached per-obstacle shadow tracks, per-instant `(tile, t)` dirty-union re-rasterization (re-rasterizing `unary_union` of all active overlapping shadows, never subtracting removed masks!), local candidate energy update, and local STRtree conflict-graph update.
   - Achieved **`40/40` (100.0%) bit-for-bit raster + candidate energy + conflict-graph parity** across 8 multi-obstacle roofs × 5 edit classes.
   - Real CPU wall-clock speedups vs uncached legacy `energy.shade_series`: `metadata_noop` **`920.1x`** (`0.73` vs `915.0 ms`), `obstacle_remove` **`4.94x` median / `7.78x` total** (`55.8` vs `624.8 ms`), **`obstacle_height_single` `2.65x` median / `3.26x` total** (`194.4` vs `1,043.8 ms`, only **`29.56%`** space-time voxels touched despite `84.06%` 2D sunrise/sunset sweep!), `obstacle_move_across_tile` **`2.83x` median / `3.13x` total** (`200.8` vs `968.0 ms`), and `roof_geometry_fallback` `1.18x` (`FULL_REBUILD`).

4. **Hourly 8760h Physics, Timezone, ModelChain & Independent 3D Ray-Slab Shadow Fidelity (`T11` / `E11`, `SIMULATED_REFERENCE`):**
   - Verified legacy 2D prism-projection shadow rasters (`5 cm / 10 cm / 20 cm`) against an **independent 3D Kay-Kajiya ray-AABB slab engine** (`576` rays/panel, AST-verified zero `_project_prism`/`shadow_polygon` imports) across 48 panel evaluations: **`10 cm` default achieves `0.1418 pct-pts` MAE (`+0.016` bias) at `379.6 ms`** vs `5 cm` (`0.1209 pct-pts`, `834.5 ms`, `2.20x` slower) and `20 cm` (`0.2734 pct-pts`, `285.0 ms`, `~2x` error).
   - Quantified temporal error of 12 representative days vs full 8760h clear-sky & pinned PVGIS TMY: **`<= 0.192%`** annual POA error (`<= 0.012%` in HCMC, `<= 1.25%` monthly nRMSE in Exeter).
   - **Quantified legacy timezone bug (`F14`):** Legacy `energy.py` hardcodes `Asia/Ho_Chi_Minh`, causing **`41.84°` mean solar altitude error and `6/9` `CHECK_HOURS` in the dark (`altitude <= 0°`)** on Exeter UK (`Europe/London`)!
   - Cross-checked `pvlib.modelchain.ModelChain` on pinned HCMC PVGIS TMY: matched isotropic POA agreed to **`-0.0016%`**; Hay-Davies anisotropic sky shifted POA by `-1.11%` (N 20°) to `+0.32%` (S 15°); PVWatts+SAPM thermal/AOI/inverter yielded effective PR **`0.7865–0.7903`** vs constant `PR = 0.82` (`+3.6%` to `+5.4%` sensitivity — simulated reference only, NOT field yield).

---

## 2. Paired Experimental Evidence Tables

### 2.1 `F13` Before/After Production CV Fix (`E01` & `E02`, Offline CPU)

| Benchmark / Metric | Pre-Fix `HEAD` (`12736ed7`) | Legacy STEP4 (`fc9ab79`) | Post-F13 (`roof_extract.py`) | Delta vs Pre-Fix `HEAD` |
|---|---:|---:|---:|---:|
| Nacala `test/01` Mean IoU (n=50, incl. failed) | 0.69461 | 0.85024 | **0.85093** | **+0.15632** |
| Nacala `test/01` Median IoU / `>= 0.75` | 0.82653 / 34 | 0.89626 / 45 | **0.89776 / 45** | +0.07123 / +11 |
| Nacala `test/01` Extracted / Self-Intersection Fails | 43/50 / 6 | 49/50 / 0 | **49/50 / 0** | +6 / -6 |
| Soft-Edge Blurred JPEG Angled Roof (`c1de1b7` case) | 0.9900 | 0.8254 | **0.9900** | 0.0000 |
| D2 `GT_BOX` Vector Mean IoU (`A1_legacy_grabcut`, n=24) | 0.95670 | — | **0.96086** | **+0.00416** |
| D2 `JITTER_BOX` Vector Mean IoU / Completed (n=48) | 0.62360 / 44 | — | **0.59690 / 45** | -0.02670 / +1 |
| D2 Negative Controls `empty_correct` (n=2) | 2/2 (100%) | — | **2/2 (100%)** | 0 |

*Artifacts:* `output/research/e01_offline_replay_post_f13/` (`manifest_sha=b9b8a3f0...`), `output/research/e02_all_splits_post_f13/` (`manifest_sha=609406de...`).

### 2.2 `E09` Robust Scenario Optimization (`S_design=8` -> Unseen `S_heldout=12`, 12 Stratified D1 Roofs)

| Arm | `S_design` Hard Feas. | Unseen `S_heldout` Hard Feas. | `S_heldout` All-Feas. Roofs | Mean Nominal (kWh) | Price of Robustness | Median Solve (ms) | Notes |
|---|---:|---:|---:|---:|---:|---:|---|
| `R0_nominal` | 44.79% | 33.33% | 0 / 12 | 14,543.52 | 0.00% | 24.97 | Fails hard bounds on every roof under perturbations |
| `R1_intersection_nominal` | 100.00% | 90.97% | 4 / 12 | 8,457.49 | 41.07% | 15.62 | Hard intersection set; nominal objective |
| **`R2_robust_maxmin`** | **100.00%** | **90.97%** | **4 / 12** | 8,457.49 | 41.07% | 41.92 | Exact 4/4 oracle parity; beats `R1` +16.6% under asymmetric shading |
| `R3_robust_cvar` *(exp.)* | 100.00% | 90.97% | 4 / 12 | 8,457.49 | 41.07% | 52.20 | Non-probabilistic equal-weight lower-quartile tail (`q=2/8`) |

*Diagnostic:* Illegal per-scenario re-optimization overstated held-out worst-case energy by **+6.59% mean / +14.30% max**. `ASK_ENGINEER` fired on `12/12` roofs with scenario witnesses.  
*Artifact:* `output/research/e09_robust_stress/` (`manifest_sha=6e49bd4a...`).

### 2.3 `E10` Space-Time Tile Shadow Invalidation (`tile=2.0 m`, 8 Multi-Obstacle Roofs × 5 Edits = 40 Checks)

| Edit Class | Parity Pass | 2D Swept Dirty Tiles | 3D Space-Time Voxels | Legacy Shade Med. (ms) | Spatial Update Med. (ms) | Median Speedup | Total-Time Speedup | Mode |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `metadata_noop` | 8 / 8 | 0.00% | 0.00% | 914.96 | **0.73** | **920.14x** | **1,152.72x** | `ZERO_DIRTY_REUSE` |
| `obstacle_remove` | 8 / 8 | 75.77% | 28.06% | 624.79 | **55.80** | **4.94x** | **7.78x** | `PARTIAL_TILE_UPDATE` |
| `obstacle_move_across_tile` | 8 / 8 | 77.71% | 32.15% | 968.00 | **200.79** | **2.83x** | **3.13x** | `PARTIAL_TILE_UPDATE` |
| **`obstacle_height_single`** | **8 / 8** | 84.06% | **29.56%** | 1,043.82 | **194.42** | **2.65x** | **3.26x** | `PARTIAL_TILE_UPDATE` |
| `roof_geometry_fallback` | 8 / 8 | 100.00% | 100.00% | 974.91 | 832.43 | 1.18x | 1.11x | `FULL_REBUILD` |

*Artifact:* `output/research/e10_spatial_invalidation/` (`manifest_sha=8c18772a...`).

### 2.4 `E11` Shadow Resolution vs Independent 3D Ray-Slab Ground Truth (4 Scenes × 12 Probes = 48 Evals / Res)

| Raster Resolution | MAE vs 3D Ray-Slab (pct-pts) | Max Abs Diff (pct-pts) | Signed Bias (pct-pts) | Raster Build Median (ms) | Takeaway |
|---|---:|---:|---:|---:|---|
| `5 cm` | 0.1209 | 0.6099 | -0.0584 | 834.54 | Highest precision, 2.20x slower than 10 cm |
| **`10 cm` (default)** | **0.1418** | **0.7199** | **+0.0159** | **379.58** | Optimal accuracy/speed knee (+0.021 pct-pts MAE vs 5 cm) |
| `20 cm` | 0.2734 | 1.4399 | +0.1897 | 285.00 | Nearly 2x MAE with noticeable positive shading bias |

*Artifact:* `output/research/e11_physics_fidelity/` (`manifest_sha=2d317691...`).

---

## 3. Explicitly Blocked / Not-Run Lanes (`T08`, `T12`, `T13`)

| Task | Status | Concrete Reason / Blocker |
|---|---|---|
| **T08** (External Prompted CV — SpaceNet / Inria / SAM2) | `NOT_RUN` / `BLOCKED` | No approved local external dataset archives or SAM2 weights; host has no CUDA GPU; offline default forbids unsolicited downloads. |
| **T12** (Optional Fine-Tuning / Field Pilot) | `NOT_RUN` / `BLOCKED` | No CUDA GPU for model fine-tuning; no consented measured rooftop survey or inverter telemetry dataset. |
| **T13** (Final P2 Promotion Decision) | `NOT_RUN` | Depends on T08 & T12 plus formal owner approval. |
