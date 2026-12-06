# SolarOpt Research Edition — Frozen P0 Experiment Plan

**Frozen Before Execution:** 2026-12-06 (T01 Gate G0) | **Config:** `docs/solaropt-research/configs/p0.yaml`

## 1. Hypotheses Under Test (Not Claims)
- **H1 (CV):** Prompt-conditioned segmentation (GrabCut + band refinement + vectorization) vs bounding-box fill baseline on identical prompts/crops: measure raw mask IoU, vector IoU, boundary F1 (1/2/4 px), Hausdorff95, topology validity, hole preservation, and wall latency under `GT_BOX` and `JITTER_BOX` protocols.
- **H2 (Optimization):**
  - **H2a (Disjoint single-grid baseline):** On a single non-overlapping grid with uniform positive panel price and additive objective, exact top-$k$ sort achieves identical objective to CP-SAT at lower latency (so CP-SAT must NOT be advertised as adding value on a disjoint grid).
  - **H2b (Multi-grid conflict graph):** Combining top-$k$ candidate grids into a common finite universe $U$ with an explicit pairwise conflict graph creates genuine combinatorial trade-offs; evaluate Greedy (`L2`), Greedy + bounded 1→2/2→1 Local Swap (`L3`), Conflict-Graph CP-SAT (`L4`), and Exhaustive Bitmask Oracle (`L5`, $n \le 18$) under identical $U$, coefficients, constraints, and wall budget.
- **H3 (Incremental Execution & Minimal Repair):**
  - **H3a (Cache & Parity):** Content-addressed node-level DAG execution preserves exact parity with clean same-algorithm full recomputation across edit classes (`metadata_only`, `budget_change`, `obstacle_height`, `setback_change`, `roof_geometry`), benchmarked honestly against BOTH `cold_legacy` and `warm_legacy` (with existing `_GRID_CACHE` and `_SERIES` enabled).
  - **H3b (Repair Trade-off):** Sequential epsilon-constraint preservation (maximize geometric 1-1 preserved placements subject to $E(x) \ge (1 - \delta) E_{\text{ref}}$, $\delta \in \{0\%, 1\%, 3\%, 5\%\}$, and all hard constraints) quantified by geometric retention, eligible-retention, energy regret, add/remove operations, and 0 hard violations.

## 2. Leakage, Split, and Evaluation Discipline
1. **Family-disjoint splits frozen before running any model/solver:**
   - D1 (`roofsim_v1`): 48 families across 6 strata (8 each) -> 24 `dev` (8 `train_smoke` + 16 `dev`), 16 `test_id`, 8 `test_ood` (distinct unseen geometry templates/configurations, NOT mere rotations of dev shapes).
   - D2 (`georoof_promptbench_v1`): 24 synthetic image families -> 8 `dev`, 12 `test_id`, 4 `test_ood`. All photometric/jitter variants stay within the same family split.
   - D5 (`oracle_small`): 12 exact axis-aligned integer-mm instances ($n \le 18$) including 3 hand-solved controls (explicit conflict counterexample `A=9, B=6, C=6` -> exact optimum 12 vs greedy 9; disjoint grid where greedy is exact; infeasible/zero-budget/target-unmet controls).
2. **Process & Code Isolation:**
   - Inference inputs strictly strip gold masks, gold polygons, and oracle optima.
   - Independent oracle (`app/research/evaluation/oracle.py`) is forbidden from importing `app/services/*` or `app/research/layout/*` (verified via automated AST import-guard test).
3. **Denominator & Failure Accounting:**
   - Every run logs `n_requested`, `n_excluded_predeclared`, `n_eligible`, `n_completed`, `n_failed`, `n_scored`, plus per-status counts (`SUCCESS`, `FAILED`, `TIMEOUT`, `NO_CANDIDATE_IN_SEARCH`, `INFEASIBLE_IN_UNIVERSE`, `EMPTY_FEASIBLE`, `SKIPPED_RIGHTS`, `NOT_RUN`).
   - Failed CV extractions score IoU = 0 in intent-to-evaluate means and are NEVER silently dropped.
   - Invalid solver outputs receive 0 objective credit and are rejected by the independent verifier.
   - Paired solver objective deltas are computed over cases where both arms produce verified feasible solutions, while overall feasibility rates are reported over all eligible cases.
4. **Timing & Memory Protocol:**
   - Monotonic `time.perf_counter_ns()` per stage (`decode`, `preprocess`, `candidate_gen`, `shadow`, `energy`, `conflict_graph`, `solve`, `verify`, `total_wall`).
   - Fixed `threads=1` for reproducibility; 1 warmup repeat (logged & excluded) + 3 measured repeats in P0; peak RSS sampled via `psutil` at 20 ms intervals.
   - Cluster bootstrap (1000 resamples, seed `20261206`) grouped by `family_id`.

## 3. P0 Experiment Matrix
| ID | Arms | Dataset & Split | Required Artifacts |
|---|---|---|---|
| E00 | Contract + Transform + Oracle fault-injection | Hand controls + seeded synthetic | Pytest report + fault-injection matrix |
| E01 | Offline legacy replay (Nacala 50 roofs + Exeter 4 roofs) | D0 local verified assets | `results.json`, per-case CSV, comparison vs `legacy_reported` |
| E02 | `A0_bbox_fill`, `A1_legacy_grabcut`, `A1_legacy_grabcut_ortho` | D2 `dev` + `test_id` + `test_ood` (`GT_BOX`, `JITTER_BOX`) | Per-case CSV, raw & vector IoU, boundary F1, Hausdorff95, topology counts, SVG/PNG overlays |
| E04 | `L1_sort_grid` vs `L4_cpsat_grid` | D1 single disjoint grids (`dev` + `test_id` + `test_ood`) | Exact objective equality proof, per-case CSV, wall-time & RSS comparison |
| E05 | `L2_greedy_graph`, `L3_swap_graph`, `L4_cpsat_graph`, `L5_exact_oracle` (small) | D5 exact small (`n<=18`) + D1 multi-grid common universe | Objective gaps, verified feasibility, solver status/bounds, wall-time & RSS |
| E06 | `cold_legacy`, `warm_legacy`, `same_algo_full`, `node_incremental` | D1 edit sequences across 5 edit classes | Parity assertion log (0 mismatches), stage hit/miss counts, wall-time speedup ratios, peak RSS |
| E07 | `full_no_preserve`, `full_epsilon_repair`, `inc_epsilon_repair` | D1 edit sequences × $\delta \in \{0, 0.01, 0.03, 0.05\}$ | Geometric 1-1 retention, eligible retention, energy regret, add/remove ops, Pareto table |
