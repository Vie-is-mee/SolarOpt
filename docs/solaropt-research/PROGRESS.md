# SolarOpt Research Edition — Execution Progress

**Last Updated:** 2026-12-06T15:13:00Z | **Branch:** `research/p0-foundation` | **Base Commit:** `12736ed7b2841a72e935cac1aabf305f0838590e`

## Gate & Task Status

| Gate | Task | Priority | Title | Status | Key Deliverables & Verified Evidence |
|---|---|---|---|---|---|
| **G0** | T00 | P0 | Audit & freeze baseline | **PASS** | `BASELINE_LOCK.json`, `AUDIT_REGISTER.md`, `DECISIONS.md`, `baseline_test_log.txt`; 402/402 legacy backend + 87/87 FE + tsc + build |
| **G0** | T01 | P0 | Registry, rights, protocol freeze | **PASS** | `configs/p0.yaml`, `RIGHTS_INVENTORY.md`, `EXPERIMENT_PLAN.md`, `requirements-research-{cpu,cv}.txt`, `registry.py`, `doctor --offline` (exit 0) |
| **G1** | T02 | P0 | Immutable contracts & geometry transforms | **PASS** | `research/contracts.py`, `research/cv/transforms.py`, 23/23 tests in `test_contracts_and_transforms.py` (EXIF 1–8, GeoTIFF, <=1e-6 px roundtrip, similarity/homography) |
| **G1** | T03 | P0 | RoofSimBench, prompt dataset & independent oracle | **PASS** | `evaluation/oracle.py` (AST-guarded zero production imports), `cv/synth_renderer.py`, `evaluation/roofsim.py`, frozen `roofsim_v1` (64 records, `f3277fe6...`) & `georoof_promptbench_v1` (26 records, `8acd208a...`), data cards, 5/5 tests |
| **G2** | T04 | P0 | Prompt-conditioned CV benchmark | **PASS** | `cv/metrics.py`, `cv/adapters.py`, `cv/benchmark.py`, 6/6 tests, real OpenCV **E02** (216 runs + 2 negative controls + 72 overlays, pre-fix `da66b323...` & post-F13 `609406de...`) |
| **G2** | T05 | P0 | Conflict graph, finite solvers & verifier | **PASS** | `layout/{universe,solvers,matching,verifier,benchmark}.py`, 5/5 tests (A=9/B=6/C=6 opt=12, 11 verifier fault injections), real CPU **E04** (46/46 exact, `c3525a16...`) & **E05** (12/12 oracle + 48 D1, `37ed5837...`) |
| **G3** | T06 | P0 | Content-addressed DAG, cache parity & repair | **PASS** | `incremental/{cache,dag,repair,benchmark}.py`, 9/9 tests, real CPU **E06** (36/36 100% parity, `5ad1fdb0...`) & **E07** (180 valid evals, 0 parity mismatches, `1a4d8144...`) |
| **G3** | T07 | P0 | Reproducible local release & evidence | **PASS** | Full CLI (`cli.py`), `e01_replay.py`, `report.py`, 4/4 CLI tests, `.github/workflows/research-ci.yml`, `README.md`, `RESEARCH_REPORT_P0.md` |
| **FIX** | **F13** | P0+ | Fix production Nacala CV regression (`roof_extract.py`) | **PASS** | Post-convergence Lab separability + isoperimetric anti-shatter + valid-outline DP recovery in `roof_extract.py`. Nacala `0.69461 -> 0.85093` (49/50, 0 self-intersections, `b9b8a3f0...`); JPEG soft-edge kept at `0.990`; D2 `GT_BOX` `0.9567 -> 0.9609` (`609406de...`); 54/54 CV tests PASS |
| **G4** | **T08** | P1 | External prompted CV & model comparison | **NOT_RUN** | Blocked: external dataset/checkpoint rights (SpaceNet/Inria/SAM2) not approved & CPU-only host (no CUDA GPU) |
| **G4** | **T09** | P1 | Robust scenario solver & `ASK_ENGINEER` review policy | **PASS** | `robustness/{oracle_robust,scenarios,solver,benchmark}.py`, 5/5 tests (AST-guarded robust oracle, 4/4 exact parity, integer CVaR duality, anchor coupling, infeasibility gate), real CPU **E09** (`6e49bd4a...`, held-out feas. `33.3% -> 91.0%`, 41.1% price of robustness, re-opt bias `+6.59%` mean / `+14.3%` max) |
| **G5** | **T10** | P1 | Conservative space-time tile shadow invalidation & local graph | **PASS** | `incremental/{spatial,spatial_benchmark}.py`, 4/4 tests (overlap preservation, tile boundary move, fallback, parity fault recovery), real CPU **E10** (`8c18772a...`, 40/40 bit-exact parity, `obstacle_height_single` `2.65x` med / `3.26x` total with `29.6%` spacetime voxels, `obstacle_remove` `4.94x` med / `7.78x` total) |
| **G5** | **T11** | P1 | Hourly 8760h physics, timezone, ModelChain & 3D ray-slab shadow fidelity | **PASS** | `physics/reference.py`, 4/4 tests, real CPU **E11** (`2d317691...` pre-fix & `fedbd6d5...` post-F14) |
| **PROD** | **F14/F05/F08b/T10/T09** | P1+ | Production Studio Integration (Timezone + 1-1 Matching + Space-Time Shadow Cache + Robust Audit API & `RobustAuditPanel` UI) | **PASS** | `energy.py` (`F14` Exeter `6/9 -> 0/9` dark bug, `41.84° -> 0.00°`; `T10` `4.42x` height / `8.66x` remove parity-exact with `maxsize=2`), `layout_search.py`/`optimizer.py`/`uncertainty.py` (`F05` 1-1 geometric matching), `verifier.py` (`F08b` strict tolerances), `stress.py` + `robust_audit.py` + `main.py` (`POST /api/design/robust-audit`, verified roundtrip into `/api/design/evaluate`) + `StressResults.tsx` + `RobustAuditPanel.tsx` + `robustAudit.ts` + Step 4 `App.tsx` wiring (stale-key guard, `ASK_ENGINEER` questions, R0 vs R2 table, apply-to-canvas with Ctrl+Z), **475/475 backend + 93/93 FE + `tsc` + `vite build` PASS** |
| G6 | T12 | P2 | Optional ML training/export or field pilot | **NOT_RUN** | Blocked: CPU-only host (no CUDA GPU) and no consented field survey/meter data |
| G6 | T13 | P2 | Final research report & local decision | **NOT_RUN** | Gated on T08, T12, and owner release approval |

## Gate Verdict Summary
- **G0–G3 (T00–T07): PASS**
- **F13 Production CV Regression Fix: PASS (0 CRITICAL / 0 HIGH)**
- **G4–G5 CPU-Offline P1 Lane (T09, T10, T11): PASS (0 CRITICAL / 0 HIGH; `E09, E10, E11` `status=SUCCESS` with offline HTML reports)**
- **Full Regression Verdict:** **475/475 backend tests PASS** (402 legacy + 8 new production fix tests + 65 research), **93/93 frontend tests + `tsc` + `vite build` PASS**, `main` untouched at `12736ed7`.
- **Blocked / Not-Run:** `T08` (external datasets/SAM2 + GPU), `T12` (GPU fine-tuning / consented field telemetry), `T13` (P2 decision).

## Next Concrete Owner Action
1. Review `git log --oneline research/p0-foundation ^main`, `docs/solaropt-research/RESEARCH_REPORT_P1.md`, and local HTML reports under `output/research/{e01_offline_replay_post_f13,e02_all_splits_post_f13,e09_robust_stress,e10_spatial_invalidation,e11_physics_fidelity_post_f14}/report.html`.
2. Decide whether to:
   - Merge `research/p0-foundation` into `main` locally when ready (never auto-pushed/merged), and/or
   - Provision external dataset rights + CUDA GPU if proceeding to `T08`/`T12`.
