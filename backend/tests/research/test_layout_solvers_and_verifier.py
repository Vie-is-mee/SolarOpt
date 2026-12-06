"""T05 tests: conflict graph completeness, exact oracle parity, solvers, 1-1 matching, and verifier fault injections."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.research.contracts import (
    Calibration,
    CandidatePanel,
    CandidateUniverse,
    DesignRules,
    ObstacleSpec,
    ResearchPanelSpec,
    RoofFaceSpec,
    RoofGeometry,
    SceneSnapshot,
    SolveResult,
    SolverConfig,
    WeatherRef,
)
from app.research.evaluation.oracle import (
    build_hand_solved_controls,
    solve_exact_bitmask,
    verify_oracle_solution_independent,
)
from app.research.layout.matching import match_layouts_1to1
from app.research.layout.solvers import (
    CPSATConflictSolver,
    ExactDisjointSortSolver,
    GreedyConflictSolver,
    GreedyLocalSwapSolver,
)
from app.research.layout.universe import (
    build_candidate_universe,
    build_conflict_graph,
    build_conflict_graph_naive,
    oracle_scene_to_candidate_universe,
)
from app.research.layout.verifier import verify_research_solution

pytestmark = pytest.mark.research


def _make_snapshot(
    *,
    w: float = 12.0,
    h: float = 9.0,
    setback: float = 0.35,
    edge_reserve: float = 0.0,
    gap: float = 0.08,
    budget_vnd: int = 50_000_000,
    holes: list | None = None,
    obstacles: list | None = None,
) -> SceneSnapshot:
    outer = [(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)]
    return SceneSnapshot(
        project_scope="test_t05",
        revision=1,
        geometry=RoofGeometry(
            geometry_id="g_t05",
            calibration=Calibration(
                calibration_id="c_t05", mode="ORTHO_AFFINE", scale_m_per_px=0.05,
                confirmation_state="SYNTHETIC_GROUND_TRUTH", source="SYNTHETIC_ORACLE",
            ),
            outer_rings_m=[outer],
            holes_m=holes or [],
            faces=[RoofFaceSpec(face_id="base", outer_ring_m=outer, holes_m=holes or [], confirmed=True)],
            obstacles=obstacles or [],
            confirmation_state="SYNTHETIC_GROUND_TRUTH",
            needs_review=False,
        ),
        panel_spec=ResearchPanelSpec(
            spec_revision="sp1", width_m=1.134, height_m=2.278, power_w=580.0, price_vnd=2_650_000
        ),
        rules=DesignRules(
            setback_m=setback, layout_edge_reserve_m=edge_reserve, panel_gap_m=gap,
            obstacle_clearance_m=0.25, budget_vnd=budget_vnd,
        ),
        weather_ref=WeatherRef(
            weather_id="w_test", latitude=10.7769, longitude=106.7009,
            timezone_name="Asia/Ho_Chi_Minh", utc_offset_hours=7.0,
            source="PVGIS", source_version="v5.3", radiation_db="PVGIS-ERA5",
            data_sha256="a" * 64, period_label="2005-2023", rights_status="APPROVED_LOCAL_OFFLINE",
        ),
        solver_config=SolverConfig(objective="max_energy", top_k_grids=3, threads=1, seed=20261206),
    )


def test_conflict_counterexample_a9_b6_c6_greedy_9_vs_swap_cpsat_oracle_12():
    """Mandatory §5.2 & T05 acceptance: A=900, B=600, C=600 -> Greedy=900, Swap/CP-SAT/Oracle=1200."""
    s1, _ = build_hand_solved_controls()["ctrl_01_greedy_counterexample"]
    uni = oracle_scene_to_candidate_universe(s1)
    assert uni.conflict_edges == build_conflict_graph_naive(uni.candidates, s1.gap_mm / 1000.0)

    r_greedy = GreedyConflictSolver().solve(uni, budget_vnd=s1.budget_vnd)
    r_swap = GreedyLocalSwapSolver().solve(uni, budget_vnd=s1.budget_vnd)
    r_cpsat = CPSATConflictSolver().solve(uni, budget_vnd=s1.budget_vnd)
    r_oracle = solve_exact_bitmask(s1)

    assert r_greedy.energy_centi_kwh == 900
    assert r_greedy.bound_kind == "NONE" and r_greedy.relative_gap is None
    assert r_swap.energy_centi_kwh == 1200
    assert r_cpsat.energy_centi_kwh == 1200 and r_cpsat.raw_status == "OPTIMAL" and r_cpsat.relative_gap == 0.0
    assert r_oracle.energy_centi_kwh == 1200
    for res in (r_greedy, r_swap, r_cpsat):
        ok, viols = verify_oracle_solution_independent(s1, res.chosen_ids, claimed_energy_centi_kwh=res.energy_centi_kwh)
        assert ok and not viols


def test_disjoint_equal_cost_sort_matches_cpsat_and_refuses_conflict_graph():
    snap = _make_snapshot(budget_vnd=20_000_000)
    uni_disjoint = build_candidate_universe(snap, mode="single_disjoint_grid")
    assert len(uni_disjoint.conflict_edges) == 0

    r_sort = ExactDisjointSortSolver().solve(uni_disjoint, budget_vnd=snap.rules.budget_vnd)
    r_cp = CPSATConflictSolver(scope="SINGLE_DISJOINT_GRID").solve(uni_disjoint, budget_vnd=snap.rules.budget_vnd)
    assert r_sort.raw_status == "EXACT_DISJOINT_GRID"
    assert r_cp.raw_status == "OPTIMAL"
    assert r_sort.energy_centi_kwh == r_cp.energy_centi_kwh
    assert r_sort.panel_only_cost_vnd == r_cp.panel_only_cost_vnd

    # ExactDisjointSortSolver MUST refuse a universe with conflict edges
    s1, _ = build_hand_solved_controls()["ctrl_01_greedy_counterexample"]
    with pytest.raises(ValueError, match="conflict-free"):
        ExactDisjointSortSolver().solve(oracle_scene_to_candidate_universe(s1), budget_vnd=s1.budget_vnd)


def test_strtree_conflict_graph_matches_naive_on_multi_grid_universe():
    snap = _make_snapshot(w=10.0, h=8.0, budget_vnd=40_000_000)
    uni = build_candidate_universe(snap, mode="common_multi_grid", top_k_grids=3)
    assert len(uni.candidates) > 0
    assert len(uni.conflict_edges) > 0  # overlapping grids MUST generate real conflicts
    naive = build_conflict_graph_naive(uni.candidates, snap.rules.panel_gap_m)
    assert uni.conflict_edges == naive


def test_geometric_1to1_bipartite_matching_ignores_panel_ids_and_prevents_double_count():
    def _cand(cid: str, cx: float, cy: float, face: str = "base", rot: float = 0.0) -> CandidatePanel:
        w, h = 1.0, 2.0
        x0, y0 = cx - w / 2, cy - h / 2
        return CandidatePanel(
            candidate_id=cid, face_id=face, spec_revision="sp1",
            polygon_m=[(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)],
            center_xy_m=(cx, cy), origin_xy_m=(x0, y0), rotation_deg=rot,
            physical_dims_m=(w, h), projected_dims_m=(w, h), cost_vnd=1_000_000,
            annual_energy_kwh=500.0, energy_centi_kwh=50000,
        )

    # Completely different IDs, same physical positions (including 180° symmetric flip) -> 100% matched!
    old_layout = [_cand("g0r0c0", 2.0, 2.0, rot=0.0), _cand("g0r0c1", 4.0, 2.0, rot=0.0)]
    new_layout = [_cand("g5r9c9", 2.01, 2.0, rot=180.0), _cand("g5r9c8", 4.0, 2.01, rot=0.0)]
    rep = match_layouts_1to1(old_layout, new_layout)
    assert rep.matched_count == 2 and rep.retention_all_old == 1.0 and rep.jaccard == 1.0

    # Two old panels within 2cm of ONE new panel -> 1-1 bipartite matching matches at most 1 (never 2!)
    old_close = [_cand("o1", 2.0, 2.0), _cand("o2", 2.015, 2.0)]
    new_one = [_cand("n1", 2.005, 2.0)]
    rep_1to1 = match_layouts_1to1(old_close, new_one)
    assert rep_1to1.matched_count == 1
    assert rep_1to1.matched_pairs[0][0] == "o1"  # closer displacement (0.005 m vs 0.010 m)

    # Same ID moved by 1m -> NOT matched!
    rep_moved = match_layouts_1to1([_cand("same_id", 2.0, 2.0)], [_cand("same_id", 3.0, 2.0)])
    assert rep_moved.matched_count == 0

    # Different face_id at same XY -> NOT matched!
    rep_face = match_layouts_1to1([_cand("a", 2.0, 2.0, face="f1")], [_cand("b", 2.0, 2.0, face="f2")])
    assert rep_face.matched_count == 0


def test_independent_verifier_catches_all_fault_injections():
    """Verify §11 fault injection suite: outside by 1cm, hole hit, obstacle hit, edge reserve,
    overlap, gap off by >tol, budget over by 1 VND, forged energy, stale hash, wrong face_id."""
    obs = ObstacleSpec(
        obstacle_id="obs_mid", footprint_m=[(5.0, 4.0), (6.5, 4.0), (6.5, 5.5), (5.0, 5.5)],
        height_m=2.0, source="SYNTHETIC_ORACLE", confirmed=True,
    )
    hole = [(8.5, 2.0), (10.0, 2.0), (10.0, 3.5), (8.5, 3.5)]
    snap = _make_snapshot(w=12.0, h=9.0, setback=0.35, edge_reserve=0.50, gap=0.08, budget_vnd=10_000_000, holes=[hole], obstacles=[obs])
    uni = build_candidate_universe(snap, mode="common_multi_grid", top_k_grids=2)
    sol = CPSATConflictSolver().solve(uni, budget_vnd=snap.rules.budget_vnd)
    ver_ok = verify_research_solution(snap, uni, sol)
    assert ver_ok.valid_in_scope is True
    assert any(c.status == "NOT_EVALUATED" and c.check_id == "structural_load_certification" for c in ver_ok.checks)

    def _custom_cand(cid: str, x0: float, y0: float, face_id: str = "base", cost: int = 2_650_000, e_ckwh: int = 75000) -> CandidatePanel:
        w, h = 1.134, 2.278
        return CandidatePanel(
            candidate_id=cid, face_id=face_id, spec_revision="sp1",
            polygon_m=[(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)],
            center_xy_m=(x0 + w / 2, y0 + h / 2), origin_xy_m=(x0, y0), rotation_deg=0.0,
            physical_dims_m=(w, h), projected_dims_m=(w, h), cost_vnd=cost,
            annual_energy_kwh=e_ckwh / 100.0, energy_centi_kwh=e_ckwh,
        )

    def _verify_cands(cands: list[CandidatePanel], *, claim_e: int | None = None, claim_c: int | None = None, bad_hash: bool = False):
        cands_sorted = sorted(cands, key=lambda c: c.candidate_id)
        u = CandidateUniverse(
            scene_compute_hash=("0" * 64 if bad_hash else snap.compute_hash),
            candidates=cands_sorted,
            conflict_edges=[],
        )
        s = SolveResult(
            arm_id="fault_test", raw_status="FEASIBLE", scope="FINITE_CONFLICT_UNIVERSE",
            chosen_ids=[c.candidate_id for c in cands_sorted], panel_count=len(cands_sorted),
            energy_centi_kwh=claim_e if claim_e is not None else sum(c.energy_centi_kwh for c in cands_sorted),
            annual_energy_kwh=(claim_e if claim_e is not None else sum(c.energy_centi_kwh for c in cands_sorted)) / 100.0,
            panel_only_cost_vnd=claim_c if claim_c is not None else sum(c.cost_vnd for c in cands_sorted),
            solver_backend="test", elapsed_wall_ms=0.1, universe_sha=u.universe_sha,
        )
        return verify_research_solution(snap, u, s)

    # 1. Outside setback by 1 cm (x0 = 0.34 < setback 0.35)
    v1 = _verify_cands([_custom_cand("c_out", 0.34, 1.5)])
    assert not v1.valid_in_scope and any(c.check_id == "roof_setback_containment" and c.status == "FAIL" for c in v1.checks)

    # 2. Inside setback (0.50 >= 0.35) but violating layout_edge_reserve_m (0.50 < 0.35 + 0.50 = 0.85)!
    v2 = _verify_cands([_custom_cand("c_res", 0.50, 1.5)])
    assert not v2.valid_in_scope and any(c.check_id == "edge_reserve_containment" and c.status == "FAIL" for c in v2.checks)

    # 3. Inside roof hole
    v3 = _verify_cands([_custom_cand("c_hole", 8.6, 1.5)])
    assert not v3.valid_in_scope and any(c.check_id == "holes_and_nogo_exclusion" and c.status == "FAIL" for c in v3.checks)

    # 4. Obstacle clearance hit
    v4 = _verify_cands([_custom_cand("c_obs", 4.5, 4.0)])
    assert not v4.valid_in_scope and any(c.check_id == "obstacle_clearance" and c.status == "FAIL" for c in v4.checks)

    # 5. Pair overlap
    v5 = _verify_cands([_custom_cand("c_a", 1.0, 1.0), _custom_cand("c_b", 1.5, 1.0)])
    assert not v5.valid_in_scope and any(c.check_id == "panel_overlap" and c.status == "FAIL" for c in v5.checks)

    # 6. Gap violation (0.070 m < 0.080 m)
    v6 = _verify_cands([_custom_cand("c_a", 1.0, 1.0), _custom_cand("c_b", 1.0 + 1.134 + 0.070, 1.0)])
    assert not v6.valid_in_scope and any(c.check_id == "panel_gap" and c.status == "FAIL" for c in v6.checks)

    # 7. Over budget by 1 VND (no +1 VND slack!)
    v7 = _verify_cands([_custom_cand("c_over", 1.0, 1.0, cost=10_000_001)])
    assert not v7.valid_in_scope and any(c.check_id == "budget_exact" and c.status == "FAIL" for c in v7.checks)

    # 8. Forged annual energy
    v8 = _verify_cands([_custom_cand("c_forged", 1.0, 1.0)], claim_e=999_999)
    assert not v8.valid_in_scope and any(c.check_id == "energy_and_cost_recompute" and c.status == "FAIL" for c in v8.checks)

    # 9. Stale/mismatched scene hash
    v9 = _verify_cands([_custom_cand("c_stale", 1.0, 1.0)], bad_hash=True)
    assert not v9.valid_in_scope and any(c.check_id == "hash_and_revision_binding" and c.status == "FAIL" for c in v9.checks)

    # 10. Wrong face_id
    v10 = _verify_cands([_custom_cand("c_face", 1.0, 1.0, face_id="nonexistent_face")])
    assert not v10.valid_in_scope and any(c.check_id == "roof_setback_containment" and c.status == "FAIL" for c in v10.checks)

    # 11. Impossible min_cost target properly declared INFEASIBLE by CP-SAT with 0 panels -> WARN, valid_in_scope=True
    snap_imp = snap.with_updates(
        rules=snap.rules.model_copy(update={"target_energy_kwh_year": 999_999.0}),
        solver_config=snap.solver_config.model_copy(update={"objective": "min_cost"}),
    )
    uni_imp = build_candidate_universe(snap_imp, mode="single_disjoint_grid")
    sol_imp = CPSATConflictSolver(scope="SINGLE_DISJOINT_GRID").solve(
        uni_imp, budget_vnd=snap_imp.rules.budget_vnd, objective="min_cost",
        target_energy_kwh_year=snap_imp.rules.target_energy_kwh_year,
    )
    assert sol_imp.raw_status == "INFEASIBLE" and sol_imp.panel_count == 0
    v_imp = verify_research_solution(snap_imp, uni_imp, sol_imp)
    assert v_imp.valid_in_scope is True
    assert any(c.check_id == "target_energy" and c.status == "WARN" for c in v_imp.checks)
