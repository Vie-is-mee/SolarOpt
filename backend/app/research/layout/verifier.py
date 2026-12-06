"""Independent research design verifier (§11).

Re-derives eligibility, containment (setback AND layout_edge_reserve_m), hole/no-go/obstacle
exclusion, all-pairs overlap/gap checks, exact integer budget, target energy, and energy/cost
recomputation directly from the immutable SceneSnapshot without trusting candidate flags or
solver claims. Marks structural, fire, electrical, and field-yield certification NOT_EVALUATED.
"""
from __future__ import annotations

import math
from typing import Any

from shapely.geometry import Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from app.research.contracts import (
    CandidatePanel,
    CandidateUniverse,
    CheckItem,
    SceneSnapshot,
    SolveResult,
    VerificationReport,
)
from app.research.layout.universe import GAP_TOL_M, OVERLAP_TOL_M2, snapshot_to_legacy_inputs
from app.services.energy import EnergyContext
from app.services.geometry import build_context, installable_regions, overlap_ratio, panel_shape


def verify_research_solution(
    snapshot: SceneSnapshot,
    universe: CandidateUniverse,
    solution: SolveResult,
    *,
    ctx: Any | None = None,
    energy_ctx: EnergyContext | None = None,
    overlap_tol_m2: float = OVERLAP_TOL_M2,
    gap_tol_m: float = GAP_TOL_M,
) -> VerificationReport:
    """Independently verify SolveResult against original SceneSnapshot and CandidateUniverse."""
    checks: list[CheckItem] = []

    # 1. Hash & universe binding
    hash_ok = (universe.scene_compute_hash == snapshot.compute_hash) and (solution.universe_sha == universe.universe_sha)
    checks.append(CheckItem(
        check_id="hash_and_revision_binding",
        status="PASS" if hash_ok else "FAIL",
        detail="Scene, universe, and solution hashes match." if hash_ok else "Stale or mismatched scene/universe hash.",
    ))

    # 2. Geometry confirmation provenance
    conf = snapshot.geometry.confirmation_state
    checks.append(CheckItem(
        check_id="geometry_confirmation",
        status="PASS" if conf in ("ENGINEER_CONFIRMED", "SYNTHETIC_GROUND_TRUTH") else "WARN",
        detail=f"confirmation_state={conf} (DRAFT_RESEARCH publication only).",
    ))

    # 3. Chosen ID uniqueness & existence in universe
    by_id: dict[str, CandidatePanel] = {c.candidate_id: c for c in universe.candidates}
    missing_ids = [cid for cid in solution.chosen_ids if cid not in by_id]
    dup_ids = len(solution.chosen_ids) != len(set(solution.chosen_ids))
    checks.append(CheckItem(
        check_id="selected_id_integrity",
        status="PASS" if (not missing_ids and not dup_ids) else "FAIL",
        detail="All chosen IDs are unique and exist in frozen universe." if (not missing_ids and not dup_ids)
               else f"missing={missing_ids[:5]}, duplicate={dup_ids}",
        affected_ids=missing_ids,
    ))

    chosen = [by_id[cid] for cid in solution.chosen_ids if cid in by_id]

    # Rebuild geometry & energy from original immutable snapshot
    cfg, spec, obstacles = snapshot_to_legacy_inputs(snapshot)
    ctx = ctx or build_context(cfg, obstacles, None)
    energy_ctx = energy_ctx or EnergyContext(cfg, obstacles, geometry=ctx)

    setback_regions = {s.id: r for s, r in installable_regions(ctx.surfaces, cfg.setback_m)}
    reserve_margin = cfg.setback_m + cfg.layout_edge_reserve_m
    reserve_regions = {s.id: r for s, r in installable_regions(ctx.surfaces, reserve_margin)}
    faces_by_id = {s.id: s for s in ctx.surfaces}
    hole_union = unary_union([Polygon(h) for h in snapshot.geometry.holes_m]) if snapshot.geometry.holes_m else None
    nogo_union = unary_union([Polygon(n) for n in snapshot.geometry.no_go_rings_m]) if snapshot.geometry.no_go_rings_m else None

    outside_setback: list[str] = []
    outside_reserve: list[str] = []
    hole_or_nogo_hits: list[str] = []
    obstacle_hits: list[str] = []
    geom_mismatch: list[str] = []
    recomputed_energy_ckwh = 0
    recomputed_cost_vnd = 0
    polys: list[Polygon] = []

    for c in chosen:
        # Rebuild polygon strictly from origin/dims/rotation and verify it matches CandidatePanel.polygon_m
        expected_poly = panel_shape(
            c.origin_xy_m[0], c.origin_xy_m[1], c.projected_dims_m[0], c.projected_dims_m[1], c.rotation_deg
        )
        stored_poly = Polygon(c.polygon_m)
        if not stored_poly.is_valid or stored_poly.symmetric_difference(expected_poly).area > 1e-4:
            geom_mismatch.append(c.candidate_id)
        polys.append(expected_poly)

        f_reg = setback_regions.get(c.face_id)
        if f_reg is None or not ctx.usable_roof.covers(expected_poly) or not f_reg.covers(expected_poly):
            outside_setback.append(c.candidate_id)
        r_reg = reserve_regions.get(c.face_id)
        if r_reg is None or not r_reg.covers(expected_poly):
            outside_reserve.append(c.candidate_id)
        if hole_union is not None and not hole_union.is_empty and expected_poly.intersection(hole_union).area > overlap_tol_m2:
            hole_or_nogo_hits.append(c.candidate_id)
        if nogo_union is not None and not nogo_union.is_empty and expected_poly.intersection(nogo_union).area > overlap_tol_m2:
            hole_or_nogo_hits.append(c.candidate_id)
        if overlap_ratio(expected_poly, ctx.obstacle_union) > 1e-9:
            obstacle_hits.append(c.candidate_id)

        surf = faces_by_id.get(c.face_id)
        ev = energy_ctx.evaluate(expected_poly, spec.power_w, surf)
        recomputed_energy_ckwh += int(round(ev.annual_kwh * 100.0))
        recomputed_cost_vnd += int(c.cost_vnd)

    checks.append(CheckItem(
        check_id="panel_geometry_consistency",
        status="PASS" if not geom_mismatch else "FAIL",
        detail="Stored polygons match reconstructed origin/dims/rotation." if not geom_mismatch else f"Mismatch: {geom_mismatch[:5]}",
        affected_ids=geom_mismatch,
    ))
    checks.append(CheckItem(
        check_id="roof_setback_containment",
        status="PASS" if not outside_setback else "FAIL",
        detail="All panels inside assigned face after setback." if not outside_setback else f"Outside: {outside_setback[:5]}",
        affected_ids=outside_setback,
    ))
    checks.append(CheckItem(
        check_id="edge_reserve_containment",
        status="PASS" if not outside_reserve else "FAIL",
        detail="All panels inside setback + layout_edge_reserve_m." if not outside_reserve else f"Reserve violation: {outside_reserve[:5]}",
        affected_ids=outside_reserve,
    ))
    checks.append(CheckItem(
        check_id="holes_and_nogo_exclusion",
        status="PASS" if not hole_or_nogo_hits else "FAIL",
        detail="No panel overlaps roof holes or no-go zones." if not hole_or_nogo_hits else f"Hits: {hole_or_nogo_hits[:5]}",
        affected_ids=sorted(set(hole_or_nogo_hits)),
    ))
    checks.append(CheckItem(
        check_id="obstacle_clearance",
        status="PASS" if not obstacle_hits else "FAIL",
        detail="No panel violates obstacle clearance." if not obstacle_hits else f"Obstacle hits: {obstacle_hits[:5]}",
        affected_ids=obstacle_hits,
    ))

    # Pairwise overlap & gap check across ALL selected pairs (all-pairs exact for n<=200, STRtree above)
    overlap_pairs: list[tuple[str, str]] = []
    gap_pairs: list[tuple[str, str]] = []
    gap_req = snapshot.rules.panel_gap_m
    n_sel = len(polys)
    if n_sel <= 200:
        for i in range(n_sel):
            for j in range(i + 1, n_sel):
                if polys[i].intersection(polys[j]).area > overlap_tol_m2:
                    overlap_pairs.append((chosen[i].candidate_id, chosen[j].candidate_id))
                elif gap_req > 0.0 and polys[i].distance(polys[j]) + gap_tol_m < gap_req:
                    gap_pairs.append((chosen[i].candidate_id, chosen[j].candidate_id))
    else:
        tree = STRtree(polys)
        for i in range(n_sel):
            for j in sorted(int(k) for k in tree.query(polys[i], predicate="dwithin", distance=gap_req + 1e-4) if int(k) > i):
                if polys[i].intersection(polys[j]).area > overlap_tol_m2:
                    overlap_pairs.append((chosen[i].candidate_id, chosen[j].candidate_id))
                elif gap_req > 0.0 and polys[i].distance(polys[j]) + gap_tol_m < gap_req:
                    gap_pairs.append((chosen[i].candidate_id, chosen[j].candidate_id))

    checks.append(CheckItem(
        check_id="panel_overlap",
        status="PASS" if not overlap_pairs else "FAIL",
        detail="No overlapping selected panels." if not overlap_pairs else f"{len(overlap_pairs)} overlapping pairs.",
        affected_ids=sorted({cid for pair in overlap_pairs for cid in pair}),
        witness={"pairs": overlap_pairs[:10]} if overlap_pairs else None,
    ))
    checks.append(CheckItem(
        check_id="panel_gap",
        status="PASS" if not gap_pairs else "FAIL",
        detail=f"All panel pairs satisfy gap >= {gap_req:.3f} m." if not gap_pairs else f"{len(gap_pairs)} gap violations.",
        affected_ids=sorted({cid for pair in gap_pairs for cid in pair}),
        witness={"pairs": gap_pairs[:10]} if gap_pairs else None,
    ))

    # Exact integer budget (zero slack!)
    budget_ok = recomputed_cost_vnd <= snapshot.rules.budget_vnd
    checks.append(CheckItem(
        check_id="budget_exact",
        status="PASS" if budget_ok else "FAIL",
        detail=f"{recomputed_cost_vnd:,} / {snapshot.rules.budget_vnd:,} VND (panel-only scope).",
    ))

    # Recomputed energy & cost consistency against SolveResult
    energy_diff = abs(recomputed_energy_ckwh - solution.energy_centi_kwh)
    cost_match = recomputed_cost_vnd == solution.panel_only_cost_vnd
    metrics_ok = (energy_diff <= max(2, len(chosen))) and cost_match
    checks.append(CheckItem(
        check_id="energy_and_cost_recompute",
        status="PASS" if metrics_ok else "FAIL",
        detail=f"Recomputed energy={recomputed_energy_ckwh/100:.2f} kWh vs claimed={solution.energy_centi_kwh/100:.2f} kWh; "
               f"cost={recomputed_cost_vnd} vs {solution.panel_only_cost_vnd}.",
    ))

    # Target energy check for min_cost
    if snapshot.solver_config.objective == "min_cost" and snapshot.rules.target_energy_kwh_year is not None:
        target_ckwh = math.ceil(snapshot.rules.target_energy_kwh_year * 100.0 - 1e-9)
        if solution.raw_status in ("INFEASIBLE", "INFEASIBLE_IN_UNIVERSE") and len(chosen) == 0:
            checks.append(CheckItem(
                check_id="target_energy",
                status="WARN",
                detail=f"Target {target_ckwh/100:.2f} kWh declared unreachable in finite universe (status={solution.raw_status}, 0 panels).",
            ))
        else:
            met = recomputed_energy_ckwh >= target_ckwh
            checks.append(CheckItem(
                check_id="target_energy",
                status="PASS" if met else "FAIL",
                detail=f"{recomputed_energy_ckwh/100:.2f} / {target_ckwh/100:.2f} kWh/year.",
            ))

    # Explicit NOT_EVALUATED engineering boundaries (never claim safety certification!)
    for check_id, note in (
        ("structural_load_certification", "NOT_EVALUATED: requires licensed structural engineer."),
        ("fire_safety_code_certification", "NOT_EVALUATED: requires local PCCC authority review."),
        ("electrical_engineering_certification", "NOT_EVALUATED: preliminary research layout only."),
        ("measured_field_yield_validation", "NOT_EVALUATED: synthetic / TMY screening model only."),
    ):
        checks.append(CheckItem(check_id=check_id, status="NOT_EVALUATED", detail=note))

    hard_fails = sum(1 for c in checks if c.status == "FAIL")
    return VerificationReport(
        verifier_lane="independent_verifier",
        scene_compute_hash=snapshot.compute_hash,
        universe_sha=universe.universe_sha,
        revision=snapshot.revision,
        solver_scope=solution.scope,
        valid_in_scope=(hard_fails == 0),
        hard_failure_count=hard_fails,
        checks=checks,
        recomputed_panel_count=len(chosen),
        recomputed_energy_centi_kwh=recomputed_energy_ckwh,
        recomputed_annual_energy_kwh=round(recomputed_energy_ckwh / 100.0, 2),
        recomputed_cost_vnd=recomputed_cost_vnd,
        numeric_tolerances={"overlap_tol_m2": overlap_tol_m2, "gap_tol_m": gap_tol_m},
    )
