# SolarOpt Research Edition — P0 Technical Report (CPU-First Offline Lab)

**Date:** 2026-12-06 | **Branch:** `research/p0-foundation` (branched from untouched `main` `12736ed7b2841a72e935cac1aabf305f0838590e`)
**Publication State:** `DRAFT_RESEARCH` — Preliminary geospatial computer vision, finite combinatorial optimization, and incremental caching research. **NOT** a certified structural, fire-safety (PCCC), electrical, or energy-yield engineering tool.

---

## 1. Executive Summary & Measured Findings

This P0 release turns SolarOpt into an offline-reproducible CPU research lab under `backend/app/research/` with zero mutations to existing production Studio services (`backend/app/services/*`, `backend/app/main.py`, `backend/app/schemas.py`, `frontend/*`). All **453 backend tests** (402 legacy + 51 new research tests) and **87 frontend tests + TypeScript typecheck + Vite build** pass with exit code 0.

Six real-algorithm experiments (`E01`, `E02`, `E04`, `E05`, `E06`, `E07`) were executed on local CPU hardware (**Intel Core i5-1135G7, 8 logical CPUs, 7.68 GiB RAM, no CUDA GPU, `threads=1`**):

1. **Historical Replay Caught a Real Production CV Regression (E01 — `REPLAY`):**
   - **Exeter OSM (4 flat roofs, ODbL 1.0):** Reproduces STEP7 exactly (`mean_iou_same_area = 0.3055` vs `0.305` reported; `random = 0.2872` vs `0.287`).
   - **Nacala `test/01` (50 eligible roofs, CC0-1.0, GT-box +3 px):** **Drifted −0.1556 IoU** from STEP4 (`0.85024`, 1/50 failed) down to **`0.69461` (7/50 failed, 34/50 ≥ 0.75)** at commit `12736ed7` — falling below the non-model bounding-box fill baseline (**`0.70761`**). Root cause traced via `git log`: commits `c1de1b7` (2026-11-02) and `2a7f273` (2026-11-05) added `_refine_band()` and `_tidy_mask()` tuned on a synthetic JPEG roof without re-running `benchmark_public_roofs.py`, introducing 6 new simplified-polygon self-intersection failures (roofs `12, 18, 31, 34, 39, 44`).
2. **Prompt Sensitivity of GrabCut on Synthetic Overhead Roofs (E02 — `SYNTHETIC_REAL_ALGORITHM`):**
   - Across 24 synthetic roof families in `D2 GeoRoof-PromptBench` (216 real OpenCV inferences + 2 separate negative no-roof controls):
     - Under **`GT_BOX` (+3 px)**: `A1_legacy_grabcut` achieves **0.9567** mean vector IoU (median HD95 **1.0 px**, BF1@2px **0.9364**, 24/24 completed) vs `A0_bbox_fill` **0.7503** (HD95 **42.5 px**, BF1@2px **0.0000**); family-clustered paired bootstrap Δ = **+0.2064** (95% CI `[+0.1522, +0.2571]`).
     - Under **`JITTER_BOX`** (mild 10% shift/1.1× scale and hard 20% shift/0.85× scale): `A1_legacy_grabcut` drops sharply to **0.6236** mean vector IoU with **4/48 failures** (91.7% completion, P10 IoU **0.0042**, HD95 **25.0 px**). Orthogonal regularization (`A1_legacy_grabcut_ortho`) slightly reduces `GT_BOX` IoU (`0.9499` vs `0.9567`) on rotated/L shapes, while rescuing 1 self-intersecting jitter failure (`3/48` failures, `0.6354` vector IoU).
3. **Disjoint Single Grid vs Multi-Grid Conflict Graph Optimization (E04 & E05 — `SYNTHETIC_REAL_ALGORITHM`):**
   - **E04 (48 single disjoint equal-cost grids):** Exact $O(n \log n)$ top-$k$ sort (`L1_sort_grid`) matches CP-SAT (`L4_cpsat_grid`) identically on **46/46 feasible pairs (0 mismatches)** while running **83.11× faster** (median **0.041 ms** vs **3.408 ms**). CP-SAT adds zero objective value on a conflict-free uniform-cost grid.
   - **E05 Part A (12 independent exact integer-mm oracle cases, $n \le 18$):** STRtree conflict graph matches naive $O(n^2)$ and the independent pure-integer oracle on **12/12 cases**. CP-SAT (`L4_cpsat_graph`) hits exact optimum on **12/12** (0.00% gap), vs Local Swap (`L3_swap_graph`) **10/12** (mean gap 2.49%, max 29.87%) and Greedy (`L2_greedy_graph`) **8/12** (mean gap 5.04%, max 29.87%, including failing the hand-solved `A=9, B=6, C=6` counterexample: Greedy 9 vs Oracle/CP-SAT 12).
   - **E05 Part B (48 D1 RoofSimBench multi-grid conflict universes, `top_k_grids=3`, 44 paired feasible `max_energy` roofs):** All arms verified 100% valid by independent verifier. `L4_cpsat_graph` strictly beats `L2_greedy_graph` on **22/44 (50.0%)** roofs with **+4.68% mean relative energy gain** (95% family-bootstrap CI `[+2.24%, +7.32%]`, mean **13,918.99** vs **13,276.99 kWh/yr**, median solve **32.11 ms**, P95 **73.71 ms**, peak RSS **331.0 MiB**). `L3_swap_graph` captures **+2.67%** (95% CI `[+1.06%, +4.40%]`, 10/44 wins, median **0.62 ms**).
4. **Content-Addressed DAG Cache Parity & Why Node Ratios ≠ Wall Speedups (E06 — `SYNTHETIC_REAL_ALGORITHM`):**
   - Across 8 stratified families × 5 edit classes (36 edit evaluations, 1 warmup + 3 measured repeats), **36/36 (100%)** achieved exact parity between `node_incremental` and clean `same_algo_full` (0 mismatches, peak RSS **305.9 MiB**).
   - `metadata_only` (5/6 nodes hit): **47.7 ms** vs 568.8 ms full (**15.28×** median paired speedup; vs 118.6 ms `warm_legacy`).
   - `budget_change` (4/6 nodes hit): **65.8 ms** vs 620.4 ms full (**13.97×** median paired speedup; vs 101.8 ms `warm_legacy`).
   - **Direct empirical refutation of BFS node-ratio speedup claims:** Both `setback_change` and `obstacle_height` have the **exact same node recompute ratio (`0.8333`, 1/6 hit)**, yet `setback_change` achieves **3.58×** median paired speedup (saving 416.6 ms by reusing the 140-instant `shadow_and_weather` raster), whereas `obstacle_height` achieves **0.996×** (~0% savings, because only `feasible_region` ~1–5 ms is reused while `shadow_and_weather` must rebuild). On `roof_geometry` (0/6 hits), paired speedup is **0.988×** (−6.5 ms cache/hashing overhead).
5. **Minimal Repair Pareto Trade-off with Geometric 1-1 Matching (E07 — `SYNTHETIC_REAL_ALGORITHM`):**
   - Across 20 edit scenarios × 9 arm/$\delta$ points (180 verified evaluations, 0 hard violations, 0 parity mismatches between `full_epsilon_repair` and `inc_epsilon_repair`, peak RSS **185.1 MiB**):
     - `full_no_preserve`: 43.06% eligible-old 1-1 retention, 17.80 add/remove operations, 0.000% regret.
     - `epsilon_repair` at **$\delta = 0\%$**: raises eligible-old retention to **71.63%** (+28.6 pp) and cuts churn to **12.90 ops** at **0.000% nominal energy regret** (breaking ties in favor of physically preserved coordinates).
     - `epsilon_repair` at **$\delta = 1\%$**: **76.24%** eligible-old retention, **11.40 ops**, mean regret **0.019%** (max 0.226%).
     - `epsilon_repair` at **$\delta = 5\%$**: **79.02%** eligible-old retention, **10.50 ops**, mean regret **0.490%** (max 4.883%).

---

## 2. Paired Benchmark Tables

### Table 1 — E01 Offline Historical Replay (`REPLAY`, No Network)
| Historical Track | Metric | Legacy Reported | Replay at `12736ed7` | Non-Model Baseline | Interpretation |
|---|---|---:|---:|---:|---|
| Nacala `test/01` (50 eligible, CC0-1.0) | Mean IoU (incl. failed=0) | 0.8503 (STEP3) / 0.85024 (STEP4) | **0.69461** (Δ −0.15563) | 0.70761 (`A0_bbox_fill`) | Real regression from `c1de1b7`/`2a7f273` (`_refine_band`/`_tidy_mask`); 7/50 failed (6 self-intersections). |
| Nacala `test/01` | Extracted / Failed / IoU≥0.75 | 49 / 1 / 45 | **43 / 7 / 34** | 50 / 0 / — | Single image; GT-box (+3 px) assisted; NOT automatic detection. |
| Exeter OSM (4 flat roofs, ODbL 1.0) | Equal-area mean IoU | 0.305 | **0.3055** | 0.2872 (random) / 0.3857 (roof-fill) | Exact STEP7 reproduction; OSM lacks obstacles/walkways/budgets. |

### Table 2 — E02 Prompt-Conditioned CV on D2 `georoof_promptbench_v1` (24 Families, 216 Runs, `SYNTHETIC_REAL_ALGORITHM`)
| Arm | Protocol | Completed | Raw IoU Mean | Vector IoU Mean (Median / P10) | Vector BF1@2px | Vector HD95 Median | Latency Med (P95) |
|---|---|---:|---:|---:|---:|---:|---:|
| `A0_bbox_fill` | `GT_BOX` (n=24) | 24/24 | 0.7616 | 0.7503 (0.7717 / 0.5819) | 0.0000 | 42.50 px | 0.14 ms (0.34) |
| `A1_legacy_grabcut` | `GT_BOX` (n=24) | 24/24 | 0.9612 | **0.9567** (0.9800 / 0.8933) | **0.9364** | **1.00 px** | 261.1 ms (480.9) |
| `A1_legacy_grabcut_ortho` | `GT_BOX` (n=24) | 24/24 | 0.9612 | 0.9499 (0.9809 / 0.8607) | 0.9122 | 1.00 px | 266.0 ms (418.6) |
| `A0_bbox_fill` | `JITTER_BOX` (n=48) | 48/48 | 0.5043 | 0.5044 (0.4654 / 0.3752) | 0.0335 | 42.00 px | 0.07 ms (0.24) |
| `A1_legacy_grabcut` | `JITTER_BOX` (n=48) | 44/48 | 0.6265 | 0.6236 (0.7025 / 0.0042) | 0.5405 | 25.01 px | 319.3 ms (918.8) |
| `A1_legacy_grabcut_ortho` | `JITTER_BOX` (n=48) | 45/48 | 0.6434 | **0.6354** (0.7362 / 0.0062) | 0.5373 | 29.38 px | 341.9 ms (953.8) |

*Note: 2 negative no-roof control images were scored separately (`negative_controls` in `output/research/e02_all_splits/summary.json`) and excluded from positive roof IoU.*

### Table 3 — E04 & E05 Finite Optimization Comparison (`SYNTHETIC_REAL_ALGORITHM`, `threads=1`)
| Experiment & Scope | Arm | Valid Rate | Exact / Oracle Agreement | Mean Energy (Paired) | Mean Gap / Gain vs Baseline | Median Solve (P95) |
|---|---|---:|---:|---:|---:|---:|
| **E04** Disjoint Single Grid (48 cases, 46 feasible pairs) | `L1_sort_grid` | 48/48 | 46/46 = CP-SAT | Equal | 0.00% diff (**83.11× faster**) | **0.041 ms** (0.104) |
| **E04** Disjoint Single Grid | `L4_cpsat_grid` | 48/48 | 46/46 = Sort | Equal | 0.00% diff | 3.408 ms (6.280) |
| **E05A** Exact Small Oracle ($n \le 18$, 12 cases) | `L2_greedy_graph` | 12/12 | 8/12 exact | — | 5.04% mean gap (max 29.87%) | 0.065 ms |
| **E05A** Exact Small Oracle ($n \le 18$, 12 cases) | `L3_swap_graph` | 12/12 | 10/12 exact | — | 2.49% mean gap (max 29.87%) | 0.094 ms |
| **E05A** Exact Small Oracle ($n \le 18$, 12 cases) | `L4_cpsat_graph` | 12/12 | **12/12 exact** | — | **0.00% mean gap (max 0.00%)** | 2.810 ms |
| **E05B** D1 Conflict Universe (`top_k=3`, 44 paired feasible) | `L2_greedy_graph` | 48/48 | baseline | 13,276.99 kWh/yr | baseline (17.75 panels) | 0.182 ms (0.479) |
| **E05B** D1 Conflict Universe (`top_k=3`, 44 paired feasible) | `L3_swap_graph` | 48/48 | 10/44 beats greedy | 13,634.92 kWh/yr | **+2.67%** (CI `[+1.06%, +4.40%]`) | 0.624 ms (1.569) |
| **E05B** D1 Conflict Universe (`top_k=3`, 44 paired feasible) | `L4_cpsat_graph` | 48/48 | **22/44 beats greedy** | **13,918.99 kWh/yr** | **+4.68%** (CI `[+2.24%, +7.32%]`) | 32.11 ms (73.71) |

### Table 4 — E06 Incremental Cache Parity & Latency (`SYNTHETIC_REAL_ALGORITHM`, 36 Edits, 100% Parity)
| Edit Class (n) | Nodes Hit (/6) | Recompute Ratio | `cold_legacy` Med | `warm_legacy` Med | `same_algo_full` Med | `node_incremental` Med (P95) | Paired Speedup (`full/inc`) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `metadata_only` (8) | 5.0 | 0.1667 | 854.8 ms | 118.6 ms | 568.8 ms | **47.7 ms** (106.9) | **15.28×** |
| `budget_change` (8) | 4.0 | 0.3333 | 879.6 ms | 101.8 ms | 620.4 ms | **65.8 ms** (96.4) | **13.97×** |
| `setback_change` (8) | 1.0 | 0.8333 | 785.0 ms | 401.5 ms | 606.2 ms | **245.2 ms** (373.3) | **3.58×** |
| `obstacle_height` (4) | 1.0 | 0.8333 | 3415.8 ms | 2602.1 ms | 2372.7 ms | **2276.3 ms** (3532.7) | **0.996×** |
| `roof_geometry` (8) | 0.0 | 1.0000 | 962.1 ms | 1077.1 ms | 952.4 ms | **782.4 ms** (2489.8) | **0.988×** |

### Table 5 — E07 Minimal Repair Pareto Frontier (`SYNTHETIC_REAL_ALGORITHM`, 180 Evaluations, 0 Parity Mismatches)
| Arm | $\delta$ | Retention (All Old) | Retention (Eligible Old) | Mean Regret (%) | Max Regret (%) | Mean Ops (`#rem+#add`) | Valid & Floor |
|---|---:|---:|---:|---:|---:|---:|---|
| `full_no_preserve` | N/A | 40.18% | 43.06% | 0.000% | 0.000% | 17.80 | 20/20 |
| `full` / `inc_epsilon_repair` | 0.00 | 54.91% | **71.63%** | **0.000%** | 0.000% | 12.90 | 40/40 |
| `full` / `inc_epsilon_repair` | 0.01 | 58.63% | **76.24%** | **0.019%** | 0.226% | 11.40 | 40/40 |
| `full` / `inc_epsilon_repair` | 0.03 | 58.63% | **76.24%** | **0.019%** | 0.226% | 11.40 | 40/40 |
| `full` / `inc_epsilon_repair` | 0.05 | 60.34% | **79.02%** | **0.490%** | 4.883% | 10.50 | 40/40 |

---

## 3. Reproducibility & Artifact Manifests

All runs were executed offline via `python -m app.research.cli` (with local HTML reports in `output/research/<run>/report.html`):
- `roofsim_v1` manifest SHA-256: `f3277fe63692fac5a0d3e631b3534dfd87ae8c0afac8e080a8667e2cfda261b4`
- `georoof_promptbench_v1` manifest SHA-256: `8acd208a01ebcbaad0d4dc0dfabb1441cfe3951989b02ce8e5650eb4ca1d8f05`
- `E01` manifest SHA-256: `7293fb1718932eb75fa9a9765b0a85d1204eaca523e832a307760119acd247e4`
- `E02` manifest SHA-256: `da66b323d17ad3048fc91be5de3c86a967cb5c99131a726aae3e978491bf9c65`
- `E04` manifest SHA-256: `c3525a16c7d8ab630b7b1618f208dbc8872ed9dfe0b9e112095e3cead7e47035`
- `E05` manifest SHA-256: `37ed58372da07ddd8b5b3225411c891ad1bb99dc7a3d10636998fe25c7721253`
- `E06` manifest SHA-256: `5ad1fdb0a4ec5f322836ecf6b6124fd64494236e0b57e2a2e2b5ac6eb6f4e73a`
- `E07` manifest SHA-256: `1a4d81449490be5a9e5d9cb088ce834bfee2bc40e78456b8035a5d42f74d14ef`

## 4. Explicit `NOT_RUN` & Blocked P1/P2 Lanes
- **T08 (`E03`/`E08` external multi-site CV + SAM2):** `NOT_RUN` — blocked by dataset/checkpoint rights (`SpaceNet`/`Inria`/`SAM2`) and CPU-only host (no CUDA GPU).
- **T09 (`E09` robust max-min scenario solver):** `NOT_RUN` — P1 scope gated after owner G3 review.
- **T10 (`E10` spatial tile shadow invalidation):** `NOT_RUN` — P1 scope (E06 profiling confirms `shadow_and_weather` dominates `obstacle_height` at ~83–94% of runtime, making T10 a high-value P1 next step!).
- **T11 (`E11` 8760-hour weather & ray-tracing reference):** `NOT_RUN` — P1 scope.
- **T12/T13 (`E12`/`E13` fine-tuning & consented field pilot):** `NOT_RUN` — blocked by GPU compute and absence of consented measured rooftop/inverter telemetry.
