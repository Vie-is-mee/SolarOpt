from __future__ import annotations

from collections import deque

from app.schemas import DependencyImpact, RepairRequest
from app.services.geometry import is_roof_exit


DEPENDENCIES: dict[str, list[str]] = {
    "roof_geometry": ["feasible_region", "shadow_map", "layout"],
    "roof_dimensions": ["roof_geometry"],
    "roof_orientation": ["sun_geometry", "irradiance", "energy"],
    "sun_geometry": ["shadow_map"],
    "obstacle_geometry": ["feasible_region", "shadow_map"],
    "obstacle_height": ["shadow_map"],
    "shadow_map": ["feasible_region", "energy"],
    "panel_spec": ["candidate_grid", "layout", "cost", "energy"],
    "candidate_grid": ["layout"],
    "feasible_region": ["layout"],
    "layout": ["energy", "cost", "verification"],
    "irradiance": ["energy", "layout"],
    "energy": ["verification"],
    "cost": ["verification"],
    "budget": ["layout", "verification"],
    "design_rules": ["feasible_region", "candidate_grid"],
    "objective": ["layout"],
    "verification": ["report"],
}

ALL_NODES = sorted(set(DEPENDENCIES) | {x for vs in DEPENDENCIES.values() for x in vs})


def repair_inputs(req: RepairRequest) -> list[str]:
    """Describe edits using the same geometry and yield inputs as the solver."""
    changed = []
    before = {o.id: o for o in req.obstacles_before}
    after = {o.id: o for o in req.obstacles_after}
    common = before.keys() & after.keys()
    geometry = ("x", "y", "width_m", "depth_m", "scope", "shape", "rotation_deg", "points",
                "base_elevation_m", "top_installable")
    if before.keys() != after.keys() or any(
        any(getattr(before[k], field) != getattr(after[k], field) for field in geometry)
        or is_roof_exit(before[k]) != is_roof_exit(after[k]) for k in common
    ):
        changed.append("obstacle_geometry")
    if any((before[k].height_m, before[k].clear_height_m) != (after[k].height_m, after[k].clear_height_m)
           for k in common):
        changed.append("obstacle_height")
    if req.previous_config:
        fields_by_node = {
            "roof_dimensions": ("roof_width_m", "roof_height_m", "roof_polygon", "roof_faces", "roof_openings"),
            "roof_orientation": ("north_rotation_deg", "roof_azimuth_deg", "roof_tilt_deg", "latitude", "longitude", "roof_elevation_m"),
            "irradiance": ("annual_irradiance_kwh_m2", "irradiance_reference_tilt_deg", "irradiance_reference_azimuth_deg",
                           "performance_ratio", "weather", "yield_losses"),
            "budget": ("budget_vnd",),
            "design_rules": ("setback_m", "obstacle_clearance_m", "panel_gap_m", "layout_angle_deg", "layout_edge_reserve_m",
                             "target_energy_kwh_year", "mounting", "rack_tilt_deg", "rack_azimuth_deg", "tracker_gcr",
                             "tracker_max_angle_deg", "fire_code", "parapet"),
        }
        for node, fields in fields_by_node.items():
            if any(getattr(req.previous_config, field) != getattr(req.config, field) for field in fields):
                changed.append(node)
    if req.previous_panel and req.previous_panel != req.panel:
        changed.append("panel_spec")
    if req.previous_design.objective is not None and req.previous_design.objective != req.objective:
        changed.append("objective")
    return changed


def trace_impact(changed_input: str | list[str]) -> DependencyImpact:
    inputs = [changed_input] if isinstance(changed_input, str) else changed_input
    q = deque(inputs)
    seen = set(inputs)
    affected: list[str] = []
    while q:
        cur = q.popleft()
        for nxt in DEPENDENCIES.get(cur, []):
            if nxt not in seen:
                seen.add(nxt)
                affected.append(nxt)
                q.append(nxt)
    reused = [n for n in ALL_NODES if n not in seen]
    ratio = 100.0 * len(affected) / max(1, len(ALL_NODES))
    return DependencyImpact(
        changed_input=", ".join(inputs),
        affected_nodes=affected,
        reused_nodes=reused,
        recomputation_ratio_pct=round(ratio, 1),
    )
