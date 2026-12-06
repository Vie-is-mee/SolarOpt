"""Immutable edit-event application and minimal repair orchestration (§10.1)."""
from __future__ import annotations

from typing import Any

from app.research.contracts import (
    CandidatePanel,
    EditEvent,
    SceneSnapshot,
    sha256_canonical,
)
from app.research.incremental.dag import DAGRunResult, ResearchDAGExecutor
from app.research.layout.matching import GeometricMatchReport, match_layouts_1to1
from app.research.layout.universe import reevaluate_previous_panels_as_seeds


def apply_edit_event(snapshot: SceneSnapshot, event: EditEvent) -> SceneSnapshot:
    """Apply an explicit EditEvent to an immutable SceneSnapshot, producing revision + 1.

    - Rejects stale base_revision or mismatched base_compute_hash (no silent overwrite!).
    - Validates old_value_hash against current snapshot field before mutating.
    - Resets confirmation_state to UNCONFIRMED_DRAFT whenever geometry changes on non-synthetic scenes.
    """
    if event.base_revision != snapshot.revision:
        raise ValueError(
            f"Stale edit rejected: event.base_revision={event.base_revision} != snapshot.revision={snapshot.revision}"
        )
    if event.base_compute_hash != snapshot.compute_hash:
        raise ValueError("Stale edit rejected: base_compute_hash does not match current snapshot.compute_hash.")

    fp = event.field_path
    next_rev = snapshot.revision + 1

    if fp == "project_name":
        if sha256_canonical(snapshot.project_name) != event.old_value_hash:
            raise ValueError("old_value_hash mismatch for project_name.")
        return snapshot.with_updates(
            project_name=str(event.new_value),
            revision=next_rev,
            previous_revision=snapshot.revision,
        )

    if fp == "rules.budget_vnd":
        if sha256_canonical(snapshot.rules.budget_vnd) != event.old_value_hash:
            raise ValueError("old_value_hash mismatch for rules.budget_vnd.")
        new_rules = snapshot.rules.model_copy(update={"budget_vnd": int(event.new_value)})
        return snapshot.with_updates(
            rules=new_rules,
            revision=next_rev,
            previous_revision=snapshot.revision,
        )

    if fp == "rules.setback_m":
        if sha256_canonical(snapshot.rules.setback_m) != event.old_value_hash:
            raise ValueError("old_value_hash mismatch for rules.setback_m.")
        new_rules = snapshot.rules.model_copy(update={"setback_m": float(event.new_value)})
        return snapshot.with_updates(
            rules=new_rules,
            revision=next_rev,
            previous_revision=snapshot.revision,
        )

    if fp == "obstacles.0.height_m":
        if not snapshot.geometry.obstacles:
            raise ValueError("Cannot edit obstacles.0.height_m when scene has no obstacles.")
        obs0 = snapshot.geometry.obstacles[0]
        if sha256_canonical(obs0.height_m) != event.old_value_hash:
            raise ValueError("old_value_hash mismatch for obstacles.0.height_m.")
        new_obs0 = obs0.model_copy(update={"height_m": float(event.new_value)})
        new_obstacles = [new_obs0, *snapshot.geometry.obstacles[1:]]
        new_geom = snapshot.geometry.model_copy(update={"obstacles": new_obstacles})
        return snapshot.with_updates(
            geometry=new_geom,
            revision=next_rev,
            previous_revision=snapshot.revision,
        )

    if fp == "geometry.scale_outer_xy":
        scale_f = float(event.new_value)
        if not (0.5 <= scale_f <= 1.5):
            raise ValueError("geometry.scale_outer_xy factor must be in [0.5, 1.5].")
        if sha256_canonical(snapshot.geometry.outer_rings_m) != event.old_value_hash:
            raise ValueError("old_value_hash mismatch for geometry.outer_rings_m.")
        # Scale about roof centroid (explicit anchor)
        ring0 = snapshot.geometry.outer_rings_m[0]
        cx = sum(p[0] for p in ring0) / len(ring0)
        cy = sum(p[1] for p in ring0) / len(ring0)

        def _scale_ring(ring: list[tuple[float, float]]) -> list[tuple[float, float]]:
            return [(round(cx + (x - cx) * scale_f, 4), round(cy + (y - cy) * scale_f, 4)) for x, y in ring]

        new_outers = [_scale_ring(r) for r in snapshot.geometry.outer_rings_m]
        new_holes = [_scale_ring(h) for h in snapshot.geometry.holes_m]
        new_faces = [
            f.model_copy(update={"outer_ring_m": _scale_ring(f.outer_ring_m), "holes_m": [_scale_ring(h) for h in f.holes_m]})
            for f in snapshot.geometry.faces
        ]
        # Reset ENGINEER_CONFIRMED -> UNCONFIRMED_DRAFT on real geometry edits; preserve synthetic oracle tag
        new_conf = (
            "SYNTHETIC_GROUND_TRUTH"
            if snapshot.geometry.confirmation_state == "SYNTHETIC_GROUND_TRUTH"
            else "UNCONFIRMED_DRAFT"
        )
        new_geom = snapshot.geometry.model_copy(update={
            "outer_rings_m": new_outers,
            "holes_m": new_holes,
            "faces": new_faces,
            "confirmation_state": new_conf,
            "needs_review": True,
        })
        return snapshot.with_updates(
            geometry=new_geom,
            revision=next_rev,
            previous_revision=snapshot.revision,
        )

    raise ValueError(f"Unsupported edit field_path: {fp!r}")


def evaluate_minimal_repair(
    executor: ResearchDAGExecutor,
    old_snapshot: SceneSnapshot,
    old_panels: list[CandidatePanel],
    new_snapshot: SceneSnapshot,
    *,
    delta: float | None,
    use_cache: bool = True,
    edit_class: str | None = None,
) -> tuple[DAGRunResult, GeometricMatchReport, float | None]:
    """Run nominal (delta=None) or epsilon-retention repair (delta>=0) and measure 1-1 geometric retention."""
    run_res = executor.run(
        new_snapshot,
        use_cache=use_cache,
        previous_panels=old_panels if delta is not None else None,
        repair_delta=delta,
        edit_class=edit_class,
    )
    by_id = {c.candidate_id: c for c in run_res.universe.candidates}
    new_panels = [by_id[cid] for cid in run_res.solution.chosen_ids if cid in by_id]

    _, old_reasons = reevaluate_previous_panels_as_seeds(new_snapshot, old_panels)
    match_report = match_layouts_1to1(
        old_panels,
        new_panels,
        symmetric_180=new_snapshot.panel_spec.symmetric_180,
        old_eligibility_reasons=old_reasons,
        budget_reduced=(new_snapshot.rules.budget_vnd < old_snapshot.rules.budget_vnd),
    )
    regret_pct: float | None = None
    if run_res.reference_energy_centi_kwh is not None and run_res.reference_energy_centi_kwh > 0:
        regret_pct = round(
            100.0 * (run_res.reference_energy_centi_kwh - run_res.verification.recomputed_energy_centi_kwh)
            / run_res.reference_energy_centi_kwh,
            4,
        )
    return run_res, match_report, regret_pct
