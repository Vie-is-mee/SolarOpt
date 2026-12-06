"""E09 Robust Multi-Scenario Optimization & Held-Out Stress Benchmark (§9).

Part A: Verifies R2_robust_maxmin CP-SAT against strictly independent exact integer oracle (n <= 14).
Part B: Solves R0/R1/R2/R3 on matched CandidateUniverse over S_design (8 scenarios) and evaluates
        FIXED layouts (no panel movement!) on BOTH S_design and strictly unseen S_heldout (12 scenarios),
        plus separate diagnostic illegal per-scenario re-optimization and typed ASK_ENGINEER gate.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from app.research.contracts import (
    CandidatePanel,
    CandidateUniverse,
    RunManifest,
    SceneSnapshot,
    canonical_json,
    sha256_bytes,
    sha256_canonical,
    utc_now,
)
from app.research.evaluation.oracle import IntRect, OracleCandidate, OracleScene
from app.research.layout.universe import build_candidate_universe
from app.research.robustness.oracle_robust import (
    RobustOracleScenario,
    solve_robust_maxmin_exact_oracle,
)
from app.research.robustness.scenarios import (
    PerScenarioData,
    ScenarioCoefficients,
    ScenarioSet,
    ScenarioSpec,
    build_p1_design_scenarios,
    build_p1_heldout_scenarios,
    evaluate_universe_under_scenarios,
)
from app.research.robustness.solver import (
    evaluate_engineer_review_gate,
    evaluate_fixed_layout_across_scenarios,
    run_diagnostic_illegal_per_scenario_reopt,
    solve_r0_nominal,
    solve_r1_intersection_nominal,
    solve_r2_robust_maxmin,
    solve_r3_robust_cvar,
)


def _mm(val_m: float) -> int:
    return int(round(val_m * 1000.0))


def _int_rect(x: float, y: float, w: float, h: float) -> IntRect:
    return IntRect(_mm(x), _mm(y), _mm(x + w), _mm(y + h))


def _rect_f(x: float, y: float, w: float, h: float) -> list[tuple[float, float]]:
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def build_exact_small_robust_oracle_suite() -> list[dict[str, Any]]:
    """4 deterministic exact small robust instances (n <= 12) testing boundary, shading, panel-gap, budget."""
    suite: list[dict[str, Any]] = []

    def _pack(
        case_id: str,
        roof_scenarios: list[tuple[str, bool, float, float, float, int, list[tuple[float, float, float, float, int, int]]]],
        # tuple: (scen_id, is_nom, rw, rh, gap_m, budget_vnd, [(x, y, pw, ph, energy_ckwh, cost_vnd), ...])
    ) -> dict[str, Any]:
        # Base candidate specs come from nominal scenario
        nom_entry = next(e for e in roof_scenarios if e[1])
        n = len(nom_entry[6])
        cands_model: list[CandidatePanel] = []
        for idx, (x, y, pw, ph, e_ckwh, cost) in enumerate(nom_entry[6]):
            cands_model.append(CandidatePanel(
                candidate_id=f"{case_id}_c{idx:02d}",
                face_id="base",
                spec_revision="oracle_small",
                polygon_m=_rect_f(x, y, pw, ph),
                center_xy_m=(x + pw / 2.0, y + ph / 2.0),
                origin_xy_m=(x, y),
                rotation_deg=0.0,
                physical_dims_m=(pw, ph),
                projected_dims_m=(pw, ph),
                mount="flush",
                cost_vnd=cost,
                energy_centi_kwh=e_ckwh,
                annual_energy_kwh=e_ckwh / 100.0,
                shading_loss_pct=0.0,
                eligible=True,
                eligibility_reasons=["eligible"],
            ))

        oracle_scenarios: list[RobustOracleScenario] = []
        per_scen_data: list[PerScenarioData] = []
        specs: list[ScenarioSpec] = []

        from app.research.evaluation.oracle import compute_oracle_eligibility_and_edges

        for sid, is_nom, rw, rh, gap_m, budget, c_specs in roof_scenarios:
            ocands = tuple(
                OracleCandidate(
                    candidate_id=f"{case_id}_c{idx:02d}",
                    rect=_int_rect(x, y, pw, ph),
                    energy_centi_kwh=e_ckwh,
                    cost_vnd=cost,
                )
                for idx, (x, y, pw, ph, e_ckwh, cost) in enumerate(c_specs)
            )
            usable = _int_rect(0.0, 0.0, rw, rh).shrink(_mm(0.5))
            oscene = OracleScene(
                case_id=f"{case_id}_{sid}",
                usable_rects=(usable,) if usable is not None else (),
                forbidden_rects=(),
                gap_mm=_mm(gap_m),
                budget_vnd=budget,
                candidates=ocands,
            )
            elig_idx, edges = compute_oracle_eligibility_and_edges(oscene)
            elig_set = set(elig_idx)
            oracle_scenarios.append(RobustOracleScenario(sid, oscene, is_nominal=is_nom))
            sp = ScenarioSpec(scenario_id=sid, label=sid, is_nominal=is_nom)
            specs.append(sp)
            per_scen_data.append(PerScenarioData(
                spec=sp,
                budget_vnd=budget,
                eligible=[(i in elig_set) for i in range(n)],
                energy_centi_kwh=[c[4] for c in c_specs],
                cost_vnd=[c[5] for c in c_specs],
                conflict_edges=list(edges),
                ineligible_reasons={i: "oracle_ineligible" for i in range(n) if i not in elig_set},
            ))

        scen_set = ScenarioSet(set_id=f"oracle_{case_id}", role="design_train", scenarios=specs)
        nom_idx = next(i for i, s in enumerate(specs) if s.is_nominal)
        univ = CandidateUniverse(
            scene_compute_hash=sha256_canonical({"case_id": case_id}),
            candidates=cands_model,
            conflict_edges=list(per_scen_data[nom_idx].conflict_edges),
        )
        coeffs = ScenarioCoefficients(
            universe_sha=univ.universe_sha,
            scenario_set=scen_set,
            per_scenario=per_scen_data,
            nominal_index=nom_idx,
        )
        return {"case_id": case_id, "oracle_scenarios": tuple(oracle_scenarios), "universe": univ, "coeffs": coeffs}

    # Case 1: Nominal prefers high-energy edge panel near x=9.5, which drops out when roof contracts to 9.2 m!
    c1_base = [
        (0.6, 1.0, 1.0, 2.0, 42000, 3_000_000),  # near left edge: survives
        (2.0, 1.0, 1.0, 2.0, 45000, 3_000_000),  # interior: survives
        (3.5, 1.0, 1.0, 2.0, 46000, 3_000_000),  # interior: survives
        (5.0, 1.0, 1.0, 2.0, 44000, 3_000_000),  # interior: survives
        (8.4, 1.0, 1.0, 2.0, 65000, 3_000_000),  # right edge: highest nominal, FAILS when rw=9.2 (setback 0.5 -> 8.7)
        (8.4, 3.5, 1.0, 2.0, 64000, 3_000_000),  # right edge: FAILS when rw=9.2
        (2.0, 3.5, 1.0, 2.0, 43000, 3_000_000),  # interior
        (3.5, 3.5, 1.0, 2.0, 41000, 3_000_000),  # interior
    ]
    suite.append(_pack("rob_ora_boundary", [
        ("nom", True, 10.0, 7.0, 0.05, 12_000_000, c1_base),
        ("shrink", False, 9.2, 7.0, 0.05, 12_000_000, c1_base),
    ]))

    # Case 2: Conflict-graph shading trade-off where R1_intersection_nominal picks A (nom=100, worst=50),
    # while R2_robust_maxmin picks conflicting B (nom=88, worst=84) -> strictly higher worst-case energy!
    c2_nom = [
        (1.0, 1.0, 2.0, 1.0, 52000, 3_000_000),  # A1
        (1.0, 2.2, 2.0, 1.0, 51000, 3_000_000),  # A2
        (1.4, 1.0, 2.0, 1.0, 45000, 3_000_000),  # B1 conflicts with A1
        (1.4, 2.2, 2.0, 1.0, 45000, 3_000_000),  # B2 conflicts with A2
        (4.5, 1.0, 2.0, 1.0, 48000, 3_000_000),  # C1 (sun-exposed in s1, shaded in s2)
        (4.5, 1.4, 2.0, 1.0, 44000, 3_000_000),  # D1 conflicts with C1 (balanced in both)
        (4.5, 3.0, 2.0, 1.0, 40000, 3_000_000),  # E1 independent
        (7.0, 1.0, 2.0, 1.0, 41000, 3_000_000),  # E2 independent
    ]
    c2_s1 = [
        (1.0, 1.0, 2.0, 1.0, 25000, 3_000_000),  # A1 heavy east shadow
        (1.0, 2.2, 2.0, 1.0, 26000, 3_000_000),  # A2 heavy east shadow
        (1.4, 1.0, 2.0, 1.0, 43000, 3_000_000),  # B1 sheltered
        (1.4, 2.2, 2.0, 1.0, 43000, 3_000_000),  # B2 sheltered
        (4.5, 1.0, 2.0, 1.0, 47000, 3_000_000),  # C1
        (4.5, 1.4, 2.0, 1.0, 42000, 3_000_000),  # D1
        (4.5, 3.0, 2.0, 1.0, 38000, 3_000_000),
        (7.0, 1.0, 2.0, 1.0, 39000, 3_000_000),
    ]
    c2_s2 = [
        (1.0, 1.0, 2.0, 1.0, 50000, 3_000_000),
        (1.0, 2.2, 2.0, 1.0, 49000, 3_000_000),
        (1.4, 1.0, 2.0, 1.0, 44000, 3_000_000),
        (1.4, 2.2, 2.0, 1.0, 44000, 3_000_000),
        (4.5, 1.0, 2.0, 1.0, 18000, 3_000_000),  # C1 heavy west shadow
        (4.5, 1.4, 2.0, 1.0, 41000, 3_000_000),  # D1 balanced
        (4.5, 3.0, 2.0, 1.0, 37000, 3_000_000),
        (7.0, 1.0, 2.0, 1.0, 38000, 3_000_000),
    ]
    suite.append(_pack("rob_ora_shading_maxmin", [
        ("nom", True, 10.0, 6.0, 0.05, 15_000_000, c2_nom),
        ("east_obs", False, 10.0, 6.0, 0.05, 15_000_000, c2_s1),
        ("west_obs", False, 10.0, 6.0, 0.05, 15_000_000, c2_s2),
    ]))

    # Case 3: Panel +2% physical growth creates a new gap violation between closely packed nominal panels
    c3_nom = [
        (1.00, 1.0, 1.00, 2.0, 50000, 3_000_000),  # x in [1.00, 2.00]
        (2.05, 1.0, 1.00, 2.0, 50000, 3_000_000),  # gap=0.05 exact! Fails when pw grows to 1.02 (gap=0.03 < 0.05)
        (3.20, 1.0, 1.00, 2.0, 48000, 3_000_000),  # plenty of gap
        (4.40, 1.0, 1.00, 2.0, 47000, 3_000_000),
        (5.60, 1.0, 1.00, 2.0, 46000, 3_000_000),
        (1.00, 3.3, 1.00, 2.0, 44000, 3_000_000),
    ]
    c3_grown = [
        (x - 0.01, y - 0.02, 1.02, 2.04, e, c) for (x, y, _, _, e, c) in c3_nom
    ]
    suite.append(_pack("rob_ora_panel_growth", [
        ("nom", True, 8.0, 7.0, 0.05, 15_000_000, c3_nom),
        ("panel_plus2", False, 8.0, 7.0, 0.05, 15_000_000, c3_grown),
    ]))

    # Case 4: Budget shock cuts affordable panels from 4 -> 3 with heterogeneous energies & costs
    c4 = [
        (1.0, 1.0, 1.0, 2.0, 55000, 4_000_000),
        (2.2, 1.0, 1.0, 2.0, 50000, 3_500_000),
        (3.4, 1.0, 1.0, 2.0, 46000, 3_000_000),
        (4.6, 1.0, 1.0, 2.0, 44000, 2_800_000),
        (5.8, 1.0, 1.0, 2.0, 41000, 2_500_000),
        (7.0, 1.0, 1.0, 2.0, 39000, 2_200_000),
    ]
    suite.append(_pack("rob_ora_budget_shock", [
        ("nom", True, 9.5, 5.0, 0.05, 13_500_000, c4),
        ("budget_cut", False, 9.5, 5.0, 0.05, 8_500_000, c4),
    ]))

    return suite


def _select_stratified_d1_snapshots(
    manifest_path: Path,
    splits: tuple[str, ...],
    max_cases: int,
) -> list[tuple[dict[str, Any], SceneSnapshot]]:
    base_dir = manifest_path.parent
    by_stratum: dict[str, list[tuple[dict[str, Any], SceneSnapshot]]] = {}
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if not rec.get("eligible", True) or rec.get("split") not in splits:
            continue
        stratum = rec.get("stratum", "")
        if stratum in ("oracle_small", "hard_negative"):
            continue
        snap = SceneSnapshot.model_validate_json((base_dir / rec["geometry_ref"]).read_text(encoding="utf-8"))
        # Skip tiny impossible min-cost/zero-budget negative controls if any
        if snap.rules.budget_vnd < snap.panel_spec.price_vnd:
            continue
        by_stratum.setdefault(stratum, []).append((rec, snap))

    strata = sorted(by_stratum.keys())
    selected: list[tuple[dict[str, Any], SceneSnapshot]] = []
    idx = 0
    while len(selected) < max_cases:
        added = False
        for st in strata:
            items = by_stratum[st]
            if idx < len(items):
                selected.append(items[idx])
                added = True
                if len(selected) >= max_cases:
                    break
        if not added:
            break
        idx += 1
    return selected


def run_e09_robust_benchmark(
    roofsim_manifest: Path,
    out_dir: Path,
    *,
    splits: tuple[str, ...] = ("dev", "test_id", "test_ood"),
    max_cases: int = 12,
    time_limit_s: float = 3.0,
    seed: int = 20261206,
    code_sha: str = "research-local",
    env_hash: str | None = None,
) -> dict[str, Any]:
    """Run E09: Exact small robust oracle parity + stratified D1 S_design -> S_heldout fixed-layout benchmark."""
    started = utc_now()
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_sha = sha256_bytes(roofsim_manifest.read_bytes())

    # ------------------------------------------------------------------
    # Part A: Exact Small Robust Oracle Parity (n <= 12)
    # ------------------------------------------------------------------
    oracle_suite = build_exact_small_robust_oracle_suite()
    oracle_rows: list[dict[str, Any]] = []
    oracle_exact_matches = 0
    for item in oracle_suite:
        cid = item["case_id"]
        ora = solve_robust_maxmin_exact_oracle(item["oracle_scenarios"], max_n=14)
        r0 = solve_r0_nominal(item["universe"], item["coeffs"], time_limit_s=time_limit_s, seed=seed)
        r1 = solve_r1_intersection_nominal(item["universe"], item["coeffs"], time_limit_s=time_limit_s, seed=seed)
        r2 = solve_r2_robust_maxmin(item["universe"], item["coeffs"], time_limit_s=time_limit_s, seed=seed)
        ev_r0 = evaluate_fixed_layout_across_scenarios("R0_nominal", r0.chosen_ids, item["universe"], item["coeffs"])
        ev_r1 = evaluate_fixed_layout_across_scenarios("R1_intersection_nominal", r1.chosen_ids, item["universe"], item["coeffs"])
        ev_r2 = evaluate_fixed_layout_across_scenarios("R2_robust_maxmin", r2.chosen_ids, item["universe"], item["coeffs"])
        matched = (
            r2.worst_case_energy_centi_kwh == ora.worst_case_energy_centi_kwh
            and r2.nominal_energy_centi_kwh == ora.nominal_energy_centi_kwh
            and ev_r2.all_hard_feasible
        )
        if matched:
            oracle_exact_matches += 1
        oracle_rows.append({
            "case_id": cid,
            "oracle_status": ora.status,
            "oracle_worst_ckwh": ora.worst_case_energy_centi_kwh,
            "oracle_nom_ckwh": ora.nominal_energy_centi_kwh,
            "r0_all_hard_feasible": ev_r0.all_hard_feasible,
            "r0_hard_feasible_rate": round(ev_r0.hard_feasible_rate, 4),
            "r1_worst_ckwh": ev_r1.worst_case_energy_centi_kwh,
            "r2_status": r2.raw_status,
            "r2_worst_ckwh": r2.worst_case_energy_centi_kwh,
            "r2_nom_ckwh": r2.nominal_energy_centi_kwh,
            "r2_all_hard_feasible": ev_r2.all_hard_feasible,
            "r2_exact_oracle_match": matched,
        })

    # ------------------------------------------------------------------
    # Part B: Stratified D1 RoofSimBench (S_design train -> S_heldout stress)
    # ------------------------------------------------------------------
    design_set = build_p1_design_scenarios()
    heldout_set = build_p1_heldout_scenarios(seed=seed + 3)
    selected_all = _select_stratified_d1_snapshots(roofsim_manifest, splits, max_cases=max_cases * 4)

    csv_rows: list[dict[str, Any]] = []
    gate_triggers_count: dict[str, int] = {}
    ask_engineer_count = 0
    reopt_overstatement_pcts: list[float] = []
    evaluated_roofs = 0
    excluded_empty = 0

    for rec, snap in selected_all:
        if evaluated_roofs >= max_cases:
            break
        case_id = rec["case_id"]
        stratum = rec["stratum"]
        split = rec["split"]
        universe = build_candidate_universe(snap, mode="conflict_graph", top_k_grids=3)
        if not universe.candidates:
            excluded_empty += 1
            continue
        evaluated_roofs += 1

        coeffs_design = evaluate_universe_under_scenarios(snap, universe, design_set)
        coeffs_heldout = evaluate_universe_under_scenarios(snap, universe, heldout_set)
        max_p = getattr(snap.rules, "max_panels", None)

        arms = {
            "R0_nominal": solve_r0_nominal(universe, coeffs_design, max_panels=max_p, time_limit_s=time_limit_s, seed=seed),
            "R1_intersection_nominal": solve_r1_intersection_nominal(universe, coeffs_design, max_panels=max_p, time_limit_s=time_limit_s, seed=seed),
            "R2_robust_maxmin": solve_r2_robust_maxmin(universe, coeffs_design, max_panels=max_p, time_limit_s=time_limit_s, seed=seed),
            "R3_robust_cvar": solve_r3_robust_cvar(universe, coeffs_design, alpha=0.75, max_panels=max_p, time_limit_s=time_limit_s, seed=seed),
        }

        evals_design = {
            aid: evaluate_fixed_layout_across_scenarios(aid, res.chosen_ids, universe, coeffs_design, max_panels=max_p)
            for aid, res in arms.items()
        }
        evals_heldout = {
            aid: evaluate_fixed_layout_across_scenarios(aid, res.chosen_ids, universe, coeffs_heldout, max_panels=max_p)
            for aid, res in arms.items()
        }

        # Separate diagnostic illegal per-scenario re-opt (NEVER scored as a fixed robust layout!)
        reopt_diag_design, reopt_matches_design = run_diagnostic_illegal_per_scenario_reopt(
            universe, coeffs_design, arms["R0_nominal"].chosen_ids, max_panels=max_p, time_limit_s=1.0, seed=seed,
        )
        reopt_diag_heldout, _ = run_diagnostic_illegal_per_scenario_reopt(
            universe, coeffs_heldout, arms["R0_nominal"].chosen_ids, max_panels=max_p, time_limit_s=1.0, seed=seed,
        )

        # Quantify how much illegal per-scenario reopt overstates worst-case vs best fixed R2 on heldout
        r2_ho_wc = evals_heldout["R2_robust_maxmin"].worst_case_energy_centi_kwh / 100.0
        reopt_ho_wc = float(reopt_diag_heldout["worst_case_reopt_energy_kwh"])
        if r2_ho_wc > 0:
            reopt_overstatement_pcts.append((reopt_ho_wc - r2_ho_wc) / r2_ho_wc * 100.0)

        # Typed ASK_ENGINEER review gate (tested assuming engineer confirmed geometry so robustness triggers isolate cleanly!)
        gate = evaluate_engineer_review_gate(
            snap,
            evals_design["R0_nominal"],
            evals_design["R2_robust_maxmin"],
            arms["R2_robust_maxmin"],
            reopt_matches=reopt_matches_design,
            scale_confirmed=True,
            geometry_confirmed=True,
        )
        if gate.decision == "ASK_ENGINEER":
            ask_engineer_count += 1
        for tr in gate.triggers:
            gate_triggers_count[tr] = gate_triggers_count.get(tr, 0) + 1

        nom_r0_e = evals_design["R0_nominal"].nominal_energy_centi_kwh
        for aid, res in arms.items():
            ev_d = evals_design[aid]
            ev_h = evals_heldout[aid]
            price_of_rob_pct = (
                ((nom_r0_e - ev_d.nominal_energy_centi_kwh) / float(nom_r0_e) * 100.0)
                if nom_r0_e > 0
                else 0.0
            )
            csv_rows.append({
                "case_id": case_id,
                "split": split,
                "stratum": stratum,
                "n_candidates": len(universe.candidates),
                "n_conflict_edges": len(universe.conflict_edges),
                "arm_id": aid,
                "raw_status": res.raw_status,
                "is_experimental": res.is_experimental_non_probabilistic,
                "panel_count": res.panel_count,
                "solve_ms": round(res.elapsed_wall_ms, 3),
                "nominal_kwh": round(ev_d.nominal_energy_centi_kwh / 100.0, 2),
                "price_of_robustness_pct": round(price_of_rob_pct, 3),
                "design_feasible_rate": round(ev_d.hard_feasible_rate, 6),
                "design_all_feasible": ev_d.all_hard_feasible,
                "design_worst_kwh": round(ev_d.worst_case_energy_centi_kwh / 100.0, 2),
                "design_worst_feasible_kwh": (
                    round(ev_d.worst_case_feasible_energy_centi_kwh / 100.0, 2)
                    if ev_d.worst_case_feasible_energy_centi_kwh is not None
                    else ""
                ),
                "design_cvar_kwh": round(ev_d.cvar_tail_energy_centi_kwh / 100.0, 2),
                "design_swing_pct": round(ev_d.energy_swing_pct, 3),
                "heldout_feasible_rate": round(ev_h.hard_feasible_rate, 6),
                "heldout_all_feasible": ev_h.all_hard_feasible,
                "heldout_worst_kwh": round(ev_h.worst_case_energy_centi_kwh / 100.0, 2),
                "heldout_worst_feasible_kwh": (
                    round(ev_h.worst_case_feasible_energy_centi_kwh / 100.0, 2)
                    if ev_h.worst_case_feasible_energy_centi_kwh is not None
                    else ""
                ),
                "heldout_cvar_kwh": round(ev_h.cvar_tail_energy_centi_kwh / 100.0, 2),
                "heldout_reopt_diagnostic_worst_kwh": reopt_ho_wc,
                "ask_engineer_decision": gate.decision,
                "ask_engineer_triggers": ";".join(gate.triggers),
            })

    rows_path = out_dir / "rows.csv"
    if csv_rows:
        with rows_path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(csv_rows[0].keys()))
            w.writeheader()
            w.writerows(csv_rows)

    # Aggregate by arm
    by_arm: dict[str, Any] = {}
    for aid in ("R0_nominal", "R1_intersection_nominal", "R2_robust_maxmin", "R3_robust_cvar"):
        sub = [r for r in csv_rows if r["arm_id"] == aid]
        if not sub:
            continue
        by_arm[aid] = {
            "n_cases": len(sub),
            "is_experimental_non_probabilistic": aid == "R3_robust_cvar",
            "design_mean_hard_feasible_rate": round(float(np.mean([r["design_feasible_rate"] for r in sub])), 5),
            "design_all_feasible_cases": sum(1 for r in sub if r["design_all_feasible"]),
            "heldout_mean_hard_feasible_rate": round(float(np.mean([r["heldout_feasible_rate"] for r in sub])), 5),
            "heldout_all_feasible_cases": sum(1 for r in sub if r["heldout_all_feasible"]),
            "mean_nominal_kwh": round(float(np.mean([r["nominal_kwh"] for r in sub])), 2),
            "mean_price_of_robustness_pct": round(float(np.mean([r["price_of_robustness_pct"] for r in sub])), 3),
            "design_mean_worst_kwh": round(float(np.mean([r["design_worst_kwh"] for r in sub])), 2),
            "heldout_mean_worst_kwh": round(float(np.mean([r["heldout_worst_kwh"] for r in sub])), 2),
            "heldout_mean_cvar_kwh": round(float(np.mean([r["heldout_cvar_kwh"] for r in sub])), 2),
            "solve_ms_median": round(float(np.median([r["solve_ms"] for r in sub])), 3),
            "solve_ms_p95": round(float(np.percentile([r["solve_ms"] for r in sub], 95)), 3),
        }

    # Paired R2 vs R0 and R2 vs R1 comparisons
    r0_by_case = {r["case_id"]: r for r in csv_rows if r["arm_id"] == "R0_nominal"}
    r1_by_case = {r["case_id"]: r for r in csv_rows if r["arm_id"] == "R1_intersection_nominal"}
    r2_by_case = {r["case_id"]: r for r in csv_rows if r["arm_id"] == "R2_robust_maxmin"}
    paired_cids = sorted(set(r0_by_case) & set(r1_by_case) & set(r2_by_case))

    r2_vs_r0_heldout_feas_delta = [
        r2_by_case[c]["heldout_feasible_rate"] - r0_by_case[c]["heldout_feasible_rate"] for c in paired_cids
    ]
    r2_vs_r1_design_worst_delta = [
        r2_by_case[c]["design_worst_kwh"] - r1_by_case[c]["design_worst_kwh"] for c in paired_cids
    ]

    summary: dict[str, Any] = {
        "experiment": "E09",
        "evidence_kind": "SYNTHETIC_REAL_ALGORITHM",
        "dataset_sha256": manifest_sha,
        "design_scenario_set": {
            "set_id": design_set.set_id,
            "n_scenarios": len(design_set.scenarios),
            "sha256": design_set.scenario_set_sha,
            "is_calibrated_probability": design_set.is_calibrated_probability,
        },
        "heldout_scenario_set": {
            "set_id": heldout_set.set_id,
            "n_scenarios": len(heldout_set.scenarios),
            "sha256": heldout_set.scenario_set_sha,
            "is_calibrated_probability": heldout_set.is_calibrated_probability,
        },
        "oracle_exact_small_verification": {
            "n_cases": len(oracle_rows),
            "exact_matches": oracle_exact_matches,
            "all_exact_match": oracle_exact_matches == len(oracle_rows),
            "cases": oracle_rows,
        },
        "n_roofs_evaluated": len(paired_cids),
        "by_arm": by_arm,
        "paired_comparisons": {
            "R2_minus_R0_heldout_feasible_rate_mean": round(float(np.mean(r2_vs_r0_heldout_feas_delta)), 5) if paired_cids else 0.0,
            "R2_strictly_better_heldout_feas_than_R0_count": sum(1 for d in r2_vs_r0_heldout_feas_delta if d > 1e-9),
            "R2_minus_R1_design_worst_kwh_mean": round(float(np.mean(r2_vs_r1_design_worst_delta)), 3) if paired_cids else 0.0,
            "R2_ge_R1_design_worst_count": sum(1 for d in r2_vs_r1_design_worst_delta if d >= -1e-6),
        },
        "illegal_reopt_overstatement_diagnostic": {
            "warning": "Per-scenario reoptimization moves panels between scenarios and is INVALID for fixed-layout robustness claims.",
            "mean_overstatement_vs_fixed_R2_pct": round(float(np.mean(reopt_overstatement_pcts)), 2) if reopt_overstatement_pcts else 0.0,
            "max_overstatement_vs_fixed_R2_pct": round(float(np.max(reopt_overstatement_pcts)), 2) if reopt_overstatement_pcts else 0.0,
        },
        "ask_engineer_gate_summary": {
            "n_cases": len(paired_cids),
            "ask_engineer_triggered_count": ask_engineer_count,
            "trigger_counts": gate_triggers_count,
        },
        "caveats": [
            "Perturbation scenarios in S_design and S_heldout are synthetic engineering bounds, NOT calibrated empirical error distributions.",
            "R3_robust_cvar uses equal-weight discrete tail averaging (experimental non-probabilistic), NOT stochastic expectation.",
            "Hard constraints are NEVER relaxed when infeasible; infeasible robust instances return INFEASIBLE_ROBUST and trigger ASK_ENGINEER.",
            "Fixed-layout evaluation enforces identical panel coordinates across all scenarios; re-optimization is reported strictly as a diagnostic.",
        ],
    }

    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    finished = utc_now()
    manifest_obj = RunManifest(
        run_id=f"e09_{started.strftime('%Y%m%dT%H%M%SZ')}",
        experiment="E09",
        split=",".join(splits),
        started_at_utc=started,
        ended_at_utc=finished,
        code_sha=code_sha if len(code_sha) >= 7 else "research-local",
        env_hash=env_hash or sha256_canonical({"offline": True}),
        config_hash=sha256_canonical({
            "splits": list(splits), "max_cases": max_cases, "time_limit_s": time_limit_s,
            "seed": seed, "design_sha": design_set.scenario_set_sha, "heldout_sha": heldout_set.scenario_set_sha,
        }),
        dataset_sha=manifest_sha,
        arms=["R0_nominal", "R1_intersection_nominal", "R2_robust_maxmin", "R3_robust_cvar"],
        seeds=[seed],
        mode="offline_cpu",
        actual_backend="ortools_cpsat_robust_cpu",
        evidence_kind="SYNTHETIC_REAL_ALGORITHM",
        rights_status="APPROVED_SYNTHETIC",
        status="SUCCESS" if oracle_exact_matches == len(oracle_rows) else "PARTIAL",
        n_requested=(evaluated_roofs + excluded_empty) * 4,
        n_excluded_predeclared=excluded_empty * 4,
        n_eligible=evaluated_roofs * 4,
        n_completed=len(csv_rows),
        n_failed=max(0, evaluated_roofs * 4 - len(csv_rows)),
        n_scored=len(csv_rows),
        stage_timings_ms={"total_wall_ms": round((finished - started).total_seconds() * 1000.0, 2)},
        output_hashes={
            "rows.csv": sha256_bytes(rows_path.read_bytes()) if rows_path.exists() else sha256_bytes(b""),
            "summary.json": sha256_bytes(summary_path.read_bytes()),
        },
        publication_state="DRAFT_RESEARCH",
    )
    (out_dir / "run_manifest.json").write_text(manifest_obj.canonical_json(), encoding="utf-8")
    return summary
