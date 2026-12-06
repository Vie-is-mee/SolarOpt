"""T03 tests: independent exact integer oracle, AST import-guard, RoofSimBench & GeoRoof-PromptBench."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from app.research.evaluation.oracle import (
    IntRect,
    OracleCandidate,
    OracleScene,
    build_hand_solved_controls,
    compute_oracle_eligibility_and_edges,
    solve_exact_bitmask,
    verify_oracle_solution_independent,
)
from app.research.evaluation.roofsim import (
    generate_promptbench_dataset,
    generate_roofsim_dataset,
)
from app.research.registry import load_manifest_jsonl, verify_manifest

pytestmark = pytest.mark.research


def test_independent_oracle_ast_import_guard():
    """Verify oracle.py NEVER imports tested solver, geometry, shapely, ortools, or cv2."""
    oracle_path = Path(__file__).resolve().parents[2] / "app" / "research" / "evaluation" / "oracle.py"
    tree = ast.parse(oracle_path.read_text(encoding="utf-8"))
    forbidden_prefixes = ("app.services", "app.research.layout", "app.research.cv", "shapely", "ortools", "cv2", "pvlib")
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    for mod in imported:
        assert not any(mod == fp or mod.startswith(fp + ".") for fp in forbidden_prefixes), (
            f"Independent oracle violated isolation by importing {mod}"
        )


def test_hand_solved_controls_exact_optima_and_greedy_counterexample():
    controls = build_hand_solved_controls()

    # Control 1: A=900, B=600, C=600; AB & AC conflict; budget=2 -> exact optimum B+C = 1200 (greedy gets 900)
    s1, exp1 = controls["ctrl_01_greedy_counterexample"]
    sol1 = solve_exact_bitmask(s1, objective="max_energy")
    assert sol1.status == "EXACT_EXHAUSTIVE"
    assert sol1.energy_centi_kwh == 1200
    assert sol1.chosen_ids == ("B_left_med", "C_right_med")
    ok, viols = verify_oracle_solution_independent(s1, sol1.chosen_ids, claimed_energy_centi_kwh=1200, claimed_cost_vnd=2_000_000)
    assert ok and not viols

    # Control 2: Disjoint equal-cost grid -> top-3 sort matches exact oracle
    s2, exp2 = controls["ctrl_02_disjoint_exact_sort"]
    sol2 = solve_exact_bitmask(s2, objective="max_energy")
    assert sol2.energy_centi_kwh == exp2["expected_energy_centi_kwh"]
    assert sol2.chosen_ids == exp2["expected_ids"]
    assert len(sol2.conflict_edges) == 0

    # Control 3: Hole exclusion & exact 100mm vs 99mm gap boundary
    s3, exp3 = controls["ctrl_03_hole_and_exact_gap_boundary"]
    sol3 = solve_exact_bitmask(s3, objective="max_energy")
    assert sol3.energy_centi_kwh == exp3["expected_energy_centi_kwh"]
    assert sol3.chosen_ids == exp3["expected_ids"]
    assert "P_in_hole" not in sol3.chosen_ids


def test_oracle_boundary_contact_zero_budget_infeasible_and_fault_injection():
    # Boundary contact allowed iff gap_mm == 0
    a = IntRect(0, 0, 1000, 1000)
    b = IntRect(1000, 0, 2000, 1000)
    assert not a.conflicts_with(b, gap_mm=0)
    assert a.conflicts_with(b, gap_mm=1)

    # Budget zero -> EMPTY_FEASIBLE
    s_zero = OracleScene(
        case_id="zero_budget",
        usable_rects=(IntRect(0, 0, 3000, 3000),),
        forbidden_rects=(),
        gap_mm=80,
        budget_vnd=0,
        candidates=(OracleCandidate("p1", IntRect(100, 100, 1100, 2100), 50000, 2_650_000),),
    )
    res_zero = solve_exact_bitmask(s_zero, objective="max_energy")
    assert res_zero.status == "EMPTY_FEASIBLE" and res_zero.panel_count == 0 and res_zero.energy_centi_kwh == 0

    # Impossible min_cost target -> INFEASIBLE_IN_UNIVERSE
    s_imp = OracleScene(
        case_id="impossible_target",
        usable_rects=(IntRect(0, 0, 3000, 3000),),
        forbidden_rects=(),
        gap_mm=80,
        budget_vnd=10_000_000,
        target_energy_centi_kwh=999_999,
        candidates=(OracleCandidate("p1", IntRect(100, 100, 1100, 2100), 50000, 2_650_000),),
    )
    res_imp = solve_exact_bitmask(s_imp, objective="min_cost")
    assert res_imp.status == "INFEASIBLE_IN_UNIVERSE"

    # Fault injections caught by independent oracle verifier
    s1, _ = build_hand_solved_controls()["ctrl_01_greedy_counterexample"]
    ok_dup, v_dup = verify_oracle_solution_independent(s1, ["B_left_med", "B_left_med"])
    assert not ok_dup and "duplicate_candidate_id" in v_dup
    ok_ov, v_ov = verify_oracle_solution_independent(s1, ["A_center_high", "B_left_med"])
    assert not ok_ov and any(v.startswith("overlap:") for v in v_ov)
    ok_fe, v_fe = verify_oracle_solution_independent(s1, ["B_left_med"], claimed_energy_centi_kwh=99999)
    assert not ok_fe and any(v.startswith("forged_energy:") for v in v_fe)


def test_roofsim_generation_determinism_strata_and_overwrite_guard(tmp_path: Path):
    d1 = tmp_path / "run1"
    d2 = tmp_path / "run2"
    r1 = generate_roofsim_dataset(d1, seed=20261206, version="roofsim_v1")
    r2 = generate_roofsim_dataset(d2, seed=20261206, version="roofsim_v1")
    assert r1["valid"] and r2["valid"]
    assert r1["manifest_sha256"] == r2["manifest_sha256"]  # byte-identical determinism!

    # Check exact strata & counts (48 D1 + 12 oracle_small + 4 hard_negatives = 64 records)
    recs, _ = load_manifest_jsonl(d1 / "manifest.jsonl")
    d1_recs = [r for r in recs if r.dataset_id == "D1_RoofSimBench"]
    oracle_recs = [r for r in recs if r.dataset_id == "D5_OracleSmall"]
    neg_recs = [r for r in recs if r.dataset_id == "D1_HardNegatives"]
    assert len(d1_recs) == 48
    assert len(oracle_recs) == 12
    assert len(neg_recs) == 4 and all(not r.eligible for r in neg_recs)
    # Stratified split counts for D1
    assert sum(r.split in ("train_smoke", "dev") for r in d1_recs) == 24
    assert sum(r.split == "test_id" for r in d1_recs) == 16
    assert sum(r.split == "test_ood" for r in d1_recs) == 8

    # Overwrite refused without --resume; --resume verifies cleanly
    with pytest.raises(FileExistsError):
        generate_roofsim_dataset(d1, seed=20261206, version="roofsim_v1", resume=False)
    resumed = generate_roofsim_dataset(d1, seed=20261206, version="roofsim_v1", resume=True)
    assert resumed["resumed"] is True and resumed["valid"] is True


def test_promptbench_generation_determinism_and_gold_prompt_separation(tmp_path: Path):
    p1 = tmp_path / "pb1"
    p2 = tmp_path / "pb2"
    r1 = generate_promptbench_dataset(p1, seed=20261207, version="georoof_promptbench_v1")
    r2 = generate_promptbench_dataset(p2, seed=20261207, version="georoof_promptbench_v1")
    assert r1["valid"] and r2["valid"]
    assert r1["manifest_sha256"] == r2["manifest_sha256"]

    recs, _ = load_manifest_jsonl(p1 / "manifest.jsonl")
    pos_recs = [r for r in recs if r.eligible]
    neg_recs = [r for r in recs if not r.eligible]
    assert len(pos_recs) == 24
    assert len(neg_recs) == 2
    assert sum(r.split == "dev" for r in pos_recs) == 8
    assert sum(r.split == "test_id" for r in pos_recs) == 12
    assert sum(r.split == "test_ood" for r in pos_recs) == 4

    # Verify prompt files contain NO gold mask/polygon fields and inference strip works
    sample = pos_recs[0]
    prompt_payload = json.loads((p1 / sample.prompt_ref).read_text(encoding="utf-8"))
    assert len(prompt_payload) == 3  # GT_BOX + 2 JITTER_BOX
    assert all("gold" not in json.dumps(p).lower() or p["generation_source"] == "gold_bbox_plus_3px" for p in prompt_payload)
    stripped = sample.strip_labels_for_inference()
    assert stripped["mask_ref"] is None and stripped["gold_ref"] is None
