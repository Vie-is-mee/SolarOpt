"""Frozen ScenarioSet definitions, anchor-consistent perturbations, and scenario coefficient matrices (§9)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union

from app.research.contracts import (
    CandidatePanel,
    CandidateUniverse,
    ResearchModel,
    SceneSnapshot,
    sha256_canonical,
)
from app.research.layout.universe import (
    GAP_TOL_M,
    OVERLAP_TOL_M2,
    build_conflict_graph,
    snapshot_to_legacy_inputs,
)
from app.services.energy import EnergyContext
from app.services.geometry import build_context, installable_regions, overlap_ratio, panel_shape
from pydantic import Field


class ScenarioSpec(ResearchModel):
    scenario_id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=128)
    provenance: Literal["SYNTHETIC_PERTURBATION", "EXTERNAL_MEASURED"] = "SYNTHETIC_PERTURBATION"
    is_nominal: bool = False
    coordinate_anchor: Literal["roof_centroid", "world_origin"] = "roof_centroid"
    obstacle_coupling: Literal["fixed_world", "shared_calibration"] = "fixed_world"
    roof_scale_xy: float = Field(default=1.0, gt=0.5, le=1.5)
    panel_scale_dims: float = Field(default=1.0, gt=0.8, le=1.2)
    setback_delta_m: float = Field(default=0.0, ge=-0.5, le=2.0)
    obstacle_height_scale: float = Field(default=1.0, ge=0.0, le=3.0)
    budget_scale: float = Field(default=1.0, gt=0.0, le=2.0)
    irradiance_scale: float = Field(default=1.0, gt=0.1, le=2.0)
    weight: float = Field(default=1.0, gt=0.0)


class ScenarioSet(ResearchModel):
    set_id: str = Field(min_length=1, max_length=128)
    role: Literal["design_train", "heldout_stress"]
    scenarios: list[ScenarioSpec] = Field(min_length=1)
    is_calibrated_probability: bool = False
    scenario_set_sha: str = ""

    def model_post_init(self, __context: Any) -> None:
        ids = [s.scenario_id for s in self.scenarios]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate scenario_id in ScenarioSet.")
        sha = sha256_canonical([s.model_dump(mode="python") for s in self.scenarios])
        object.__setattr__(self, "scenario_set_sha", sha)


def build_p1_design_scenarios() -> ScenarioSet:
    """Frozen 8-scenario design set S_design (nominal + 6 single-axis + 1 compound corner)."""
    specs = [
        ScenarioSpec(scenario_id="s0_nominal", label="Nominal baseline", is_nominal=True),
        ScenarioSpec(scenario_id="s1_roof_in_2pct", label="Roof boundary -2% about centroid (fixed obstacles)", roof_scale_xy=0.98, coordinate_anchor="roof_centroid", obstacle_coupling="fixed_world"),
        ScenarioSpec(scenario_id="s2_panel_plus_1pct", label="Panel physical dims +1% about center", panel_scale_dims=1.01),
        ScenarioSpec(scenario_id="s3_setback_plus_15cm", label="Setback +0.15 m", setback_delta_m=0.15),
        ScenarioSpec(scenario_id="s4_budget_minus_15pct", label="Budget -15%", budget_scale=0.85),
        ScenarioSpec(scenario_id="s5_obs_height_plus_20pct", label="Obstacle height +20%", obstacle_height_scale=1.20),
        ScenarioSpec(scenario_id="s6_irradiance_minus_15pct", label="Annual irradiance -15%", irradiance_scale=0.85),
        ScenarioSpec(
            scenario_id="s7_compound_corner",
            label="Compound: roof -1.5%, setback +0.10m, obs_h +20%, irr -10%",
            roof_scale_xy=0.985, setback_delta_m=0.10, obstacle_height_scale=1.20, irradiance_scale=0.90,
        ),
    ]
    w = round(1.0 / len(specs), 8)
    weighted = [s.model_copy(update={"weight": w}) for s in specs]
    return ScenarioSet(set_id="p1_design_scenarios_v1", role="design_train", scenarios=weighted)


def build_p1_heldout_scenarios(seed: int = 20261209) -> ScenarioSet:
    """Frozen 12-scenario HELD-OUT stress set S_heldout (distinct intermediates, outward/inward, shared-cal, corners).

    NEVER passed to any robust solver during optimization!
    """
    rng = np.random.Generator(np.random.PCG64(seed))
    specs = [
        ScenarioSpec(scenario_id="h01_roof_in_1pct", label="Intermediate roof -1% (centroid)", roof_scale_xy=0.99),
        ScenarioSpec(scenario_id="h02_roof_in_2_5pct", label="Severe roof -2.5% (centroid)", roof_scale_xy=0.975),
        ScenarioSpec(scenario_id="h03_roof_out_2pct", label="Outward roof +2% (centroid)", roof_scale_xy=1.02),
        ScenarioSpec(scenario_id="h04_shared_cal_in_2pct", label="Shared-calibration scale -2% (roof+obstacles)", roof_scale_xy=0.98, obstacle_coupling="shared_calibration"),
        ScenarioSpec(scenario_id="h05_setback_plus_08cm", label="Intermediate setback +0.08 m", setback_delta_m=0.08),
        ScenarioSpec(scenario_id="h06_setback_plus_20cm", label="Severe setback +0.20 m", setback_delta_m=0.20),
        ScenarioSpec(scenario_id="h07_obs_h_plus_30pct", label="Severe obstacle height +30%", obstacle_height_scale=1.30),
        ScenarioSpec(scenario_id="h08_panel_plus_1_5pct", label="Panel dims +1.5% about center", panel_scale_dims=1.015),
        ScenarioSpec(scenario_id="h09_budget_minus_10pct", label="Intermediate budget -10%", budget_scale=0.90),
        ScenarioSpec(scenario_id="h10_irr_minus_20pct", label="Severe irradiance -20%", irradiance_scale=0.80),
    ]
    # Add 2 seeded compound held-out corners
    for k in range(2):
        specs.append(ScenarioSpec(
            scenario_id=f"h{11 + k:02d}_seeded_compound",
            label=f"Held-out compound corner #{k + 1}",
            roof_scale_xy=round(float(rng.uniform(0.975, 0.995)), 4),
            panel_scale_dims=round(float(rng.uniform(1.005, 1.012)), 4),
            setback_delta_m=round(float(rng.uniform(0.05, 0.14)), 3),
            obstacle_height_scale=round(float(rng.uniform(1.10, 1.35)), 3),
            budget_scale=round(float(rng.uniform(0.84, 0.94)), 3),
            irradiance_scale=round(float(rng.uniform(0.82, 0.95)), 3),
        ))
    w = round(1.0 / len(specs), 8)
    weighted = [s.model_copy(update={"weight": w}) for s in specs]
    return ScenarioSet(set_id="p1_heldout_stress_v1", role="heldout_stress", scenarios=weighted)


def apply_scenario_to_snapshot(snapshot: SceneSnapshot, spec: ScenarioSpec) -> SceneSnapshot:
    """Apply explicit ScenarioSpec perturbation to immutable SceneSnapshot with stated coordinate anchor."""
    if spec.is_nominal:
        return snapshot

    ring0 = snapshot.geometry.outer_rings_m[0]
    if spec.coordinate_anchor == "roof_centroid":
        ax = sum(p[0] for p in ring0) / len(ring0)
        ay = sum(p[1] for p in ring0) / len(ring0)
    else:
        ax, ay = 0.0, 0.0

    def _scale_ring(ring: list[tuple[float, float]]) -> list[tuple[float, float]]:
        if abs(spec.roof_scale_xy - 1.0) < 1e-12:
            return ring
        return [
            (round(ax + (x - ax) * spec.roof_scale_xy, 5), round(ay + (y - ay) * spec.roof_scale_xy, 5))
            for x, y in ring
        ]

    # Ensure positive shift if scaling pushes coordinates below 0? No! Keep exact world coordinates so fixed
    # layout positions NEVER magically translate with the roof!
    new_outers = [_scale_ring(r) for r in snapshot.geometry.outer_rings_m]
    new_holes = [_scale_ring(h) for h in snapshot.geometry.holes_m]
    new_nogos = [_scale_ring(n) for n in snapshot.geometry.no_go_rings_m]
    new_faces = [
        f.model_copy(update={
            "outer_ring_m": _scale_ring(f.outer_ring_m),
            "holes_m": [_scale_ring(h) for h in f.holes_m],
        })
        for f in snapshot.geometry.faces
    ]
    new_obstacles = []
    for o in snapshot.geometry.obstacles:
        new_fp = _scale_ring(o.footprint_m) if spec.obstacle_coupling == "shared_calibration" else o.footprint_m
        new_h = round(max(0.0, o.height_m * spec.obstacle_height_scale), 4)
        new_obstacles.append(o.model_copy(update={"footprint_m": new_fp, "height_m": new_h}))

    new_geom = snapshot.geometry.model_copy(update={
        "outer_rings_m": new_outers,
        "holes_m": new_holes,
        "no_go_rings_m": new_nogos,
        "faces": new_faces,
        "obstacles": new_obstacles,
    })
    new_rules = snapshot.rules.model_copy(update={
        "setback_m": round(max(0.0, snapshot.rules.setback_m + spec.setback_delta_m), 4),
        "budget_vnd": int(math.floor(snapshot.rules.budget_vnd * spec.budget_scale)),
    })
    new_panel = snapshot.panel_spec.model_copy(update={
        "width_m": round(snapshot.panel_spec.width_m * spec.panel_scale_dims, 6),
        "height_m": round(snapshot.panel_spec.height_m * spec.panel_scale_dims, 6),
    })
    return snapshot.with_updates(
        geometry=new_geom,
        rules=new_rules,
        panel_spec=new_panel,
        annual_irradiance_kwh_m2=round(snapshot.annual_irradiance_kwh_m2 * spec.irradiance_scale, 3),
        scenario_hash=spec.content_sha256(),
    )


@dataclass(frozen=True)
class PerScenarioData:
    spec: ScenarioSpec
    budget_vnd: int
    eligible: list[bool]                     # length N = len(universe.candidates)
    energy_centi_kwh: list[int]              # length N
    cost_vnd: list[int]                      # length N
    conflict_edges: list[tuple[int, int]]    # pairwise edges under scaled panel footprint!
    ineligible_reasons: dict[int, str]


@dataclass(frozen=True)
class ScenarioCoefficients:
    universe_sha: str
    scenario_set: ScenarioSet
    per_scenario: list[PerScenarioData]
    nominal_index: int


def _shift_snapshot_if_negative(snap: SceneSnapshot) -> tuple[SceneSnapshot, float, float]:
    """Rigidly translate entire scene by (dx, dy) >= 0 ONLY when outward scaling yields negative coords.

    Caller applies the exact same (dx, dy) to fixed candidate polygons so relative geometry is 100% invariant
    while satisfying legacy ProjectConfig's non-negative coordinate bounds.
    """
    xs: list[float] = []
    ys: list[float] = []
    for ring in (*snap.geometry.outer_rings_m, *snap.geometry.holes_m, *snap.geometry.no_go_rings_m):
        for x, y in ring:
            xs.append(x); ys.append(y)
    for f in snap.geometry.faces:
        for x, y in f.outer_ring_m:
            xs.append(x); ys.append(y)
    for o in snap.geometry.obstacles:
        for x, y in o.footprint_m:
            xs.append(x); ys.append(y)
    min_x = min(xs) if xs else 0.0
    min_y = min(ys) if ys else 0.0
    dx = round(-min_x + 0.05, 5) if min_x < 0.0 else 0.0
    dy = round(-min_y + 0.05, 5) if min_y < 0.0 else 0.0
    if dx == 0.0 and dy == 0.0:
        return snap, 0.0, 0.0

    def _sh(ring: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [(round(x + dx, 5), round(y + dy, 5)) for x, y in ring]

    new_geom = snap.geometry.model_copy(update={
        "outer_rings_m": [_sh(r) for r in snap.geometry.outer_rings_m],
        "holes_m": [_sh(h) for h in snap.geometry.holes_m],
        "no_go_rings_m": [_sh(ng) for ng in snap.geometry.no_go_rings_m],
        "faces": [
            f.model_copy(update={"outer_ring_m": _sh(f.outer_ring_m), "holes_m": [_sh(h) for h in f.holes_m]})
            for f in snap.geometry.faces
        ],
        "obstacles": [o.model_copy(update={"footprint_m": _sh(o.footprint_m)}) for o in snap.geometry.obstacles],
    })
    return snap.with_updates(geometry=new_geom), dx, dy


def evaluate_universe_under_scenarios(
    base_snapshot: SceneSnapshot,
    universe: CandidateUniverse,
    scenario_set: ScenarioSet,
) -> ScenarioCoefficients:
    """Evaluate every fixed candidate in `universe` under every scenario s in `scenario_set`.

    CRITICAL INVARIANTS (§9):
    - Candidate centers (cx, cy) and rotations remain FIXED in world coordinates; panels NEVER move!
    - When panel_scale_dims != 1.0, each panel polygon is rebuilt centered at (cx, cy) and conflict
      edges C_s are recomputed against the exact gap requirement.
    - Shadow raster is reused across scenarios whose geometry & obstacle heights did not change!
    """
    n = len(universe.candidates)
    per_scen: list[PerScenarioData] = []
    nom_idx = 0

    # Cache (geom_shadow_key -> EnergyContext) locally inside this evaluation for clean speed without changing math
    energy_cache: dict[str, tuple[Any, EnergyContext]] = {}

    for s_idx, spec in enumerate(scenario_set.scenarios):
        if spec.is_nominal:
            nom_idx = s_idx
        snap_raw = apply_scenario_to_snapshot(base_snapshot, spec)
        snap_s, shift_dx, shift_dy = _shift_snapshot_if_negative(snap_raw)
        cfg_s, panel_s, obs_s = snapshot_to_legacy_inputs(snap_s)

        # Build geometry & energy contexts (reuse shadow raster when roof/obstacles/irradiance unchanged)
        e_key = sha256_canonical({
            "outer": snap_s.geometry.outer_rings_m,
            "holes": snap_s.geometry.holes_m,
            "faces": [(f.outer_ring_m, f.holes_m, f.tilt_deg, f.azimuth_deg, f.elevation_m) for f in snap_s.geometry.faces],
            "obs": [(o.footprint_m, o.height_m, o.base_z_m, o.scope) for o in snap_s.geometry.obstacles],
            "irr": snap_s.annual_irradiance_kwh_m2,
            "pr": snap_s.performance_ratio,
        })
        if e_key in energy_cache:
            base_ctx, e_ctx = energy_cache[e_key]
            # Still build fresh ctx if setback changed!
            ctx_s = build_context(cfg_s, obs_s, None)
        else:
            ctx_s = build_context(cfg_s, obs_s, None)
            e_ctx = EnergyContext(cfg_s, obs_s, geometry=ctx_s)
            energy_cache[e_key] = (ctx_s, e_ctx)

        margin_s = cfg_s.setback_m + cfg_s.layout_edge_reserve_m
        face_regions = {s.id: r for s, r in installable_regions(ctx_s.surfaces, margin_s)}
        faces_by_id = {s.id: s for s in ctx_s.surfaces}
        hole_union = unary_union([Polygon(h) for h in snap_s.geometry.holes_m]) if snap_s.geometry.holes_m else None
        nogo_union = unary_union([Polygon(ng) for ng in snap_s.geometry.no_go_rings_m]) if snap_s.geometry.no_go_rings_m else None

        eligible_s: list[bool] = []
        energy_s: list[int] = []
        cost_s: list[int] = []
        reasons_s: dict[int, str] = {}
        scaled_cands: list[CandidatePanel] = []

        scale_d = spec.panel_scale_dims
        for i, c in enumerate(universe.candidates):
            pw = round(c.projected_dims_m[0] * scale_d, 6)
            ph = round(c.projected_dims_m[1] * scale_d, 6)
            # Re-center around exact fixed world center (cx, cy) + uniform frame shift (shift_dx, shift_dy)
            cx, cy = c.center_xy_m[0] + shift_dx, c.center_xy_m[1] + shift_dy
            px, py = round(cx - pw / 2.0, 6), round(cy - ph / 2.0, 6)
            poly = panel_shape(px, py, pw, ph, c.rotation_deg)

            if abs(scale_d - 1.0) > 1e-12:
                ring = [(round(float(x), 6), round(float(y), 6)) for x, y in list(poly.exterior.coords)[:-1]]
                scaled_cands.append(c.model_copy(update={
                    "polygon_m": ring, "origin_xy_m": (px, py), "projected_dims_m": (pw, ph),
                }))
            else:
                scaled_cands.append(c)

            f_reg = face_regions.get(c.face_id)
            ok = True
            reason = "eligible"
            if f_reg is None or not ctx_s.usable_roof.covers(poly) or not f_reg.covers(poly):
                ok, reason = False, "roof_boundary_or_setback"
            elif hole_union is not None and not hole_union.is_empty and poly.intersection(hole_union).area > OVERLAP_TOL_M2:
                ok, reason = False, "roof_hole"
            elif nogo_union is not None and not nogo_union.is_empty and poly.intersection(nogo_union).area > OVERLAP_TOL_M2:
                ok, reason = False, "no_go_zone"
            elif overlap_ratio(poly, ctx_s.obstacle_union) > 1e-9:
                ok, reason = False, "obstacle_clearance"

            surf = faces_by_id.get(c.face_id)
            ev = e_ctx.evaluate(poly, panel_s.power_w, surf)
            if ok and (ev.loss_pct > snap_s.rules.max_shading_loss_pct or ev.mean_cover >= 0.55 or ev.worst_cover >= 0.50):
                ok, reason = False, "shading_cap"

            eligible_s.append(ok)
            if not ok:
                reasons_s[i] = reason
            energy_s.append(int(round(ev.annual_kwh * 100.0)))
            cost_s.append(int(c.cost_vnd))

        if abs(scale_d - 1.0) > 1e-12:
            edges_s = build_conflict_graph(
                scaled_cands, snap_s.rules.panel_gap_m, max_edges=snap_s.solver_config.max_edges
            )
        else:
            edges_s = list(universe.conflict_edges)

        per_scen.append(PerScenarioData(
            spec=spec,
            budget_vnd=snap_s.rules.budget_vnd,
            eligible=eligible_s,
            energy_centi_kwh=energy_s,
            cost_vnd=cost_s,
            conflict_edges=edges_s,
            ineligible_reasons=reasons_s,
        ))

    return ScenarioCoefficients(
        universe_sha=universe.universe_sha,
        scenario_set=scenario_set,
        per_scenario=per_scen,
        nominal_index=nom_idx,
    )
