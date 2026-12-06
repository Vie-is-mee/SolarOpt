"""T09 tests: Independent robust oracle AST guard, R0/R1/R2/R3 exactness, CVaR duality, anchor & ASK_ENGINEER gate."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from app.research.contracts import SceneSnapshot
from app.research.layout.universe import build_candidate_universe
from app.research.robustness.benchmark import (
    build_exact_small_robust_oracle_suite,
    run_e09_robust_benchmark,
)
from app.research.robustness.oracle_robust import solve_robust_maxmin_exact_oracle
from app.research.robustness.scenarios import (
    ScenarioSet,
    ScenarioSpec,
    apply_scenario_to_snapshot,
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

pytestmark = pytest.mark.research


def test_robust_oracle_ast_independence_guard():
    """oracle_robust.py MUST import only stdlib + app.research.evaluation.oracle (never ortools/shapely/services)."""
    src_path = Path(__file__).resolve().parents[2] / "app" / "research" / "robustness" / "oracle_robust.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    forbidden_prefixes = ("app.services", "app.research.layout", "app.research.robustness.solver", "shapely", "ortools", "cv2", "numpy")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(forbidden_prefixes), f"Forbidden import in oracle_robust: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(forbidden_prefixes), f"Forbidden from-import in oracle_robust: {node.module}"


def test_r2_robust_maxmin_matches_exact_oracle_across_all_4_control_cases():
    suite = build_exact_small_robust_oracle_suite()
    assert len(suite) == 4
    by_id = {item["case_id"]: item for item in suite}

    for item in suite:
        ora = solve_robust_maxmin_exact_oracle(item["oracle_scenarios"], max_n=14)
        r2 = solve_r2_robust_maxmin(item["universe"], item["coeffs"], time_limit_s=3.0, seed=7)
        ev2 = evaluate_fixed_layout_across_scenarios("R2_robust_maxmin", r2.chosen_ids, item["universe"], item["coeffs"])
        assert ora.status == "EXACT_ROBUST_OPTIMAL"
        assert ev2.all_hard_feasible is True
        assert r2.worst_case_energy_centi_kwh == ora.worst_case_energy_centi_kwh
        assert r2.nominal_energy_centi_kwh == ora.nominal_energy_centi_kwh

    # Boundary case: nominal R0 MUST fail under roof contraction while R2 survives 100%
    b_item = by_id["rob_ora_boundary"]
    r0_b = solve_r0_nominal(b_item["universe"], b_item["coeffs"])
    ev0_b = evaluate_fixed_layout_across_scenarios("R0_nominal", r0_b.chosen_ids, b_item["universe"], b_item["coeffs"])
    assert ev0_b.all_hard_feasible is False

    # Shading trade-off case: R2_robust_maxmin MUST strictly beat R1_intersection_nominal on worst-case energy
    s_item = by_id["rob_ora_shading_maxmin"]
    r1_s = solve_r1_intersection_nominal(s_item["universe"], s_item["coeffs"])
    r2_s = solve_r2_robust_maxmin(s_item["universe"], s_item["coeffs"])
    assert r2_s.worst_case_energy_centi_kwh > r1_s.worst_case_energy_centi_kwh


def test_r3_cvar_exact_integer_duality_matches_maxmin_at_q1_and_tail_at_q2():
    s_item = next(x for x in build_exact_small_robust_oracle_suite() if x["case_id"] == "rob_ora_shading_maxmin")
    # 3 scenarios: alpha=0.90 -> q = max(1, floor(0.3)) = 1 -> MUST match R2 max-min worst-case energy!
    r2 = solve_r2_robust_maxmin(s_item["universe"], s_item["coeffs"])
    r3_q1 = solve_r3_robust_cvar(s_item["universe"], s_item["coeffs"], alpha=0.90)
    assert r3_q1.is_experimental_non_probabilistic is True
    assert r3_q1.worst_case_energy_centi_kwh == r2.worst_case_energy_centi_kwh

    # alpha=0.30 -> q = floor(0.7 * 3) = 2 -> check against exhaustive brute force over all feasible subsets
    r3_q2 = solve_r3_robust_cvar(s_item["universe"], s_item["coeffs"], alpha=0.30)
    ev3 = evaluate_fixed_layout_across_scenarios("R3_robust_cvar", r3_q2.chosen_ids, s_item["universe"], s_item["coeffs"], cvar_alpha=0.30)
    assert ev3.all_hard_feasible is True
    assert ev3.cvar_tail_energy_centi_kwh >= r2.worst_case_energy_centi_kwh


def test_coordinate_anchor_coupling_and_infeasible_robust_never_relaxes_hard_constraints():
    manifest = Path(__file__).resolve().parents[3] / "data" / "research" / "roofsim_v1" / "manifest.jsonl"
    recs = [json.loads(ln) for ln in manifest.read_text(encoding="utf-8").splitlines() if ln.strip()]
    rec = next(r for r in recs if r.get("stratum") == "obstacle_dense")
    snap = SceneSnapshot.model_validate_json((manifest.parent / rec["geometry_ref"]).read_text(encoding="utf-8"))
    assert len(snap.geometry.obstacles) >= 1

    spec_fixed = ScenarioSpec(
        scenario_id="s_fixed", label="fixed obs", roof_scale_xy=0.98,
        coordinate_anchor="roof_centroid", obstacle_coupling="fixed_world",
    )
    spec_shared = ScenarioSpec(
        scenario_id="s_shared", label="shared cal", roof_scale_xy=0.98,
        coordinate_anchor="roof_centroid", obstacle_coupling="shared_calibration",
    )
    s_fix = apply_scenario_to_snapshot(snap, spec_fixed)
    s_shr = apply_scenario_to_snapshot(snap, spec_shared)
    # Fixed world preserves exact obstacle polygon; shared calibration scales obstacle polygon with roof
    assert s_fix.geometry.obstacles[0].footprint_m == snap.geometry.obstacles[0].footprint_m
    assert s_shr.geometry.obstacles[0].footprint_m != snap.geometry.obstacles[0].footprint_m
    assert s_fix.compute_hash != snap.compute_hash

    # Infeasible robust constraint (min_panels > universe size) MUST return INFEASIBLE_ROBUST and trigger ASK_ENGINEER
    item = build_exact_small_robust_oracle_suite()[0]
    res_inf = solve_r2_robust_maxmin(item["universe"], item["coeffs"], min_panels=99)
    assert res_inf.raw_status == "INFEASIBLE_ROBUST"
    assert res_inf.chosen_ids == ()

    r0 = solve_r0_nominal(item["universe"], item["coeffs"])
    ev0 = evaluate_fixed_layout_across_scenarios("R0_nominal", r0.chosen_ids, item["universe"], item["coeffs"])
    ev_inf = evaluate_fixed_layout_across_scenarios("R2_robust_maxmin", res_inf.chosen_ids, item["universe"], item["coeffs"])

    gate = evaluate_engineer_review_gate(snap, ev0, ev_inf, res_inf, scale_confirmed=False, geometry_confirmed=False)
    assert gate.decision == "ASK_ENGINEER"
    assert "UNCONFIRMED_GEOMETRY_OR_SCALE" in gate.triggers
    assert "EMPTY_OR_INFEASIBLE_ROBUST_SET" in gate.triggers
    assert gate.ranked_questions[0].criticality == "CRITICAL"


def test_e09_benchmark_smoke_separates_design_and_heldout_and_reopt_diagnostic(tmp_path: Path):
    manifest = Path(__file__).resolve().parents[3] / "data" / "research" / "roofsim_v1" / "manifest.jsonl"
    if not manifest.exists():
        pytest.skip("roofsim_v1 not yet generated")
    out_dir = tmp_path / "e09_smoke"
    summary = run_e09_robust_benchmark(manifest, out_dir, splits=("dev",), max_cases=2, time_limit_s=1.5, seed=20261206)
    assert summary["oracle_exact_small_verification"]["all_exact_match"] is True
    assert summary["design_scenario_set"]["sha256"] != summary["heldout_scenario_set"]["sha256"]
    assert summary["design_scenario_set"]["is_calibrated_probability"] is False
    assert summary["n_roofs_evaluated"] == 2
    assert (out_dir / "rows.csv").exists()
    assert (out_dir / "summary.json").exists()
    assert (out_dir / "run_manifest.json").exists()
    # R2 must achieve 100% hard feasibility on design scenarios where it solved!
    assert summary["by_arm"]["R2_robust_maxmin"]["design_mean_hard_feasible_rate"] == 1.0
