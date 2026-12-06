"""Candidate universe builder, legacy adapter, and conflict-graph generator (§7.1).

Supports:
- Translating SceneSnapshot -> production ProjectConfig/PanelSpec/RectObstacle without modifying legacy code.
- Single disjoint grid universe (U_disjoint) for E04 exact-sort vs CP-SAT proof.
- Common multi-grid conflict universe (U_common = top-k completed grids + optional previous panel seeds)
  for E05/E06/E07 with exact STRtree + Shapely conflict graph and naive O(n^2) verification helper.
- Translating independent OracleScene (n <= 18) directly into CandidateUniverse for exact gap validation.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from time import perf_counter_ns
from typing import Any

import numpy as np
import shapely
from shapely import prepare
from shapely.affinity import rotate
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from app.research.contracts import (
    CandidatePanel,
    CandidateUniverse,
    SceneSnapshot,
    canonical_candidate_id,
)
from app.research.evaluation.oracle import OracleScene
from app.schemas import PanelSpec, Point, ProjectConfig, RectObstacle, RoofFace
from app.services.energy import EnergyContext
from app.services.geometry import (
    TOP_PREFIX,
    build_context,
    contour_angle,
    footprint_dims,
    installable_regions,
    overlap_ratio,
    overlap_ratios,
    own_grid,
    panel_shape,
    panel_shapes,
    row_spacing,
    _parts,
)

OVERLAP_TOL_M2 = 1e-6
GAP_TOL_M = 3e-6


def snapshot_to_legacy_inputs(snapshot: SceneSnapshot) -> tuple[ProjectConfig, PanelSpec, list[RectObstacle]]:
    """Convert immutable SceneSnapshot into production schemas without mutating legacy models."""
    geom = snapshot.geometry
    outer = geom.outer_rings_m[0]
    xs = [p[0] for p in outer]
    ys = [p[1] for p in outer]
    roof_w = max(1.0, math.ceil(max(xs) + 0.01))
    roof_h = max(1.0, math.ceil(max(ys) + 0.01))

    # Build legacy RoofFaces only if multiple faces or non-base properties exist
    legacy_faces: list[RoofFace] = []
    first_face = geom.faces[0]
    if len(geom.faces) > 1 or first_face.face_id != "base":
        for f in geom.faces:
            legacy_faces.append(RoofFace(
                id=f.face_id,
                label=f.label,
                polygon=[Point(x=p[0], y=p[1]) for p in f.outer_ring_m],
                elevation_m=f.elevation_m,
                tilt_deg=f.tilt_deg,
                azimuth_deg=f.azimuth_deg,
                installable=f.installable,
                group=f.group,
            ))

    mounting = first_face.mount if first_face.mount in ("flush", "tilted_rack", "tracker") else "flush"
    cfg = ProjectConfig(
        project_name=snapshot.project_name,
        latitude=snapshot.weather_ref.latitude,
        longitude=snapshot.weather_ref.longitude,
        roof_width_m=float(roof_w),
        roof_height_m=float(roof_h),
        roof_azimuth_deg=first_face.azimuth_deg,
        roof_tilt_deg=first_face.tilt_deg,
        roof_elevation_m=first_face.elevation_m,
        north_rotation_deg=geom.north_rotation_deg,
        roof_polygon=[Point(x=p[0], y=p[1]) for p in outer],
        roof_faces=legacy_faces,
        roof_openings=[[Point(x=p[0], y=p[1]) for p in h] for h in geom.holes_m],
        geometry_confirmed=(geom.confirmation_state in ("ENGINEER_CONFIRMED", "SYNTHETIC_GROUND_TRUTH")),
        dimensions_source="measured",
        dimensions_verified=True,
        setback_m=snapshot.rules.setback_m,
        layout_edge_reserve_m=snapshot.rules.layout_edge_reserve_m,
        panel_gap_m=max(0.02, snapshot.rules.panel_gap_m),
        obstacle_clearance_m=snapshot.rules.obstacle_clearance_m,
        annual_irradiance_kwh_m2=snapshot.annual_irradiance_kwh_m2,
        performance_ratio=snapshot.performance_ratio,
        budget_vnd=float(snapshot.rules.budget_vnd),
        target_energy_kwh_year=snapshot.rules.target_energy_kwh_year,
        layout_angle_deg=snapshot.rules.layout_angle_deg,
        mounting=mounting,
        fire_code=snapshot.rules.fire_code,
        parapet=snapshot.rules.parapet,
    )
    panel = PanelSpec(
        manufacturer=snapshot.panel_spec.manufacturer,
        model=snapshot.panel_spec.model,
        width_m=snapshot.panel_spec.width_m,
        height_m=snapshot.panel_spec.height_m,
        power_w=snapshot.panel_spec.power_w,
        price_vnd=float(snapshot.panel_spec.price_vnd),
        voc_v=snapshot.panel_spec.voc_v,
        vmp_v=snapshot.panel_spec.vmp_v,
        imp_a=snapshot.panel_spec.imp_a,
    )
    obstacles: list[RectObstacle] = []
    for o in geom.obstacles:
        oxs = [p[0] for p in o.footprint_m]
        oys = [p[1] for p in o.footprint_m]
        ox0, oy0 = min(oxs), min(oys)
        ow = max(0.05, max(oxs) - ox0)
        od = max(0.05, max(oys) - oy0)
        local_pts = [Point(x=round(p[0] - ox0, 5), y=round(p[1] - oy0, 5)) for p in o.footprint_m]
        obstacles.append(RectObstacle(
            id=o.obstacle_id,
            label=o.label,
            x=ox0,
            y=oy0,
            width_m=ow,
            depth_m=od,
            height_m=o.height_m,
            scope=o.scope,
            shape="polygon",
            points=local_pts,
            base_elevation_m=o.base_z_m,
            top_installable=o.top_installable,
            confirmed=o.confirmed,
        ))
    return cfg, panel, obstacles


def build_conflict_graph(
    candidates: list[CandidatePanel],
    gap_m: float,
    *,
    overlap_tol_m2: float = OVERLAP_TOL_M2,
    gap_tol_m: float = GAP_TOL_M,
    max_edges: int = 200_000,
) -> list[tuple[int, int]]:
    """Build complete sorted undirected conflict graph using STRtree + exact Shapely checks.

    Two candidates conflict iff:
      intersection_area > overlap_tol_m2  OR  distance + gap_tol_m < gap_m.
    Raises ValueError if edge count exceeds max_edges (never silently drops edges!).
    """
    n = len(candidates)
    if n < 2:
        return []
    polys = [Polygon(c.polygon_m) for c in candidates]
    tree = STRtree(polys)
    query_dist = max(0.0, gap_m) + 1e-4
    edges: list[tuple[int, int]] = []

    for i in range(n):
        pi = polys[i]
        neighbors = tree.query(pi, predicate="dwithin", distance=query_dist)
        for j in sorted(int(k) for k in neighbors if int(k) > i):
            pj = polys[j]
            inter_area = pi.intersection(pj).area
            if inter_area > overlap_tol_m2:
                edges.append((i, j))
            elif gap_m > 0.0 and pi.distance(pj) + gap_tol_m < gap_m:
                edges.append((i, j))
            if len(edges) > max_edges:
                raise ValueError(
                    f"Conflict graph edge cap exceeded ({len(edges)} > {max_edges}); "
                    "reduce candidate universe before solve (never drop edges silently)."
                )
    edges.sort()
    return edges


def build_conflict_graph_naive(
    candidates: list[CandidatePanel],
    gap_m: float,
    *,
    overlap_tol_m2: float = OVERLAP_TOL_M2,
    gap_tol_m: float = GAP_TOL_M,
) -> list[tuple[int, int]]:
    """Reference O(n^2) all-pairs conflict graph for verifying STRtree completeness on small universes."""
    polys = [Polygon(c.polygon_m) for c in candidates]
    edges: list[tuple[int, int]] = []
    n = len(polys)
    for i in range(n):
        for j in range(i + 1, n):
            if polys[i].intersection(polys[j]).area > overlap_tol_m2:
                edges.append((i, j))
            elif gap_m > 0.0 and polys[i].distance(polys[j]) + gap_tol_m < gap_m:
                edges.append((i, j))
    return edges


def _discover_angles(cfg: ProjectConfig, roof_geom: Any, extra_angles: list[float] | None = None) -> list[float]:
    if cfg.layout_angle_deg is not None:
        base = [round(cfg.layout_angle_deg % 180.0, 3)]
    else:
        weights: dict[float, float] = {0.0: 0.0}
        for part in _parts(roof_geom):
            coords = list(part.exterior.coords)
            for a, b in zip(coords, coords[1:]):
                dx, dy = b[0] - a[0], b[1] - a[1]
                d = round(math.degrees(math.atan2(dy, dx)) % 90.0, 1)
                if d >= 89.9 or d < 0.1:
                    d = 0.0
                weights[d] = weights.get(d, 0.0) + math.hypot(dx, dy)
        top_dirs = sorted(weights, key=weights.get, reverse=True)[:2]
        base = sorted({round((a + d) % 180.0, 3) for a in top_dirs for d in (0.0, 90.0)})
    if extra_angles:
        base = sorted(set(base + [round(a % 180.0, 3) for a in extra_angles]))
    return base


def _generate_grid_candidates(
    snapshot: SceneSnapshot,
    cfg: ProjectConfig,
    spec: PanelSpec,
    ctx: Any,
    energy_ctx: EnergyContext,
    surfaces_list: list[tuple[Any, Any]],
    no_go_union: Any,
    *,
    angle: float,
    fx: float,
    fy: float,
    grid_tag: str,
) -> list[CandidatePanel]:
    """Generate all geometrically & shade-eligible candidates on a single (angle, fx, fy) grid."""
    margin = cfg.setback_m + cfg.layout_edge_reserve_m
    rad = math.radians(angle)
    co, si = math.cos(rad), math.sin(rad)
    minx, miny, maxx, maxy = rotate(ctx.roof, -angle, origin=(0, 0)).bounds
    anchorx, anchory = minx + margin, miny + margin
    sx, sy = spec.width_m + cfg.panel_gap_m, spec.height_m + cfg.panel_gap_m
    startx, starty = anchorx + fx * sx, anchory + fy * sy
    limitx, limity = maxx - margin, maxy - margin

    w, h = spec.width_m, spec.height_m
    positions = []
    y = starty
    row = 0
    while y + h <= limity + 1e-7:
        x = startx
        col = 0
        while x + w <= limitx + 1e-7:
            cx, cy = x + w / 2.0, y + h / 2.0
            px = round(cx * co - cy * si - w / 2.0, 6)
            py = round(cx * si + cy * co - h / 2.0, 6)
            positions.append((row, col, px, py))
            col += 1
            x = startx + col * sx
        row += 1
        y = starty + row * sy

    if not positions:
        return []

    shapes = panel_shapes([p[2] for p in positions], [p[3] for p in positions], w, h, angle)
    owner = np.full(len(shapes), -1)
    for i, (_, region) in enumerate(surfaces_list):
        free = owner < 0
        if free.any():
            owner[free] = np.where(shapely.covers(region, shapes[free]), i, -1)

    fits = (owner >= 0) & shapely.covers(ctx.usable_roof, shapes) & (overlap_ratios(shapes, ctx.obstacle_union) <= 1e-9)
    if no_go_union is not None and not no_go_union.is_empty:
        fits &= (overlap_ratios(shapes, no_go_union) <= 1e-9)

    idx_fit = np.flatnonzero(fits)
    if len(idx_fit) == 0:
        return []

    evals = energy_ctx.evaluate_many(shapes[idx_fit], spec.power_w, [surfaces_list[owner[i]][0] for i in idx_fit])
    out: list[CandidatePanel] = []
    max_shade = snapshot.rules.max_shading_loss_pct
    for pos_i, ev in zip(idx_fit.tolist(), evals):
        if ev.loss_pct > max_shade or ev.mean_cover >= 0.55 or ev.worst_cover >= 0.50:
            continue
        _, _, px, py = positions[pos_i]
        surf = surfaces_list[owner[pos_i]][0]
        poly = shapes[pos_i]
        ring = [(round(float(x), 6), round(float(y), 6)) for x, y in list(poly.exterior.coords)[:-1]]
        cx_w, cy_w = round(px + w / 2.0, 6), round(py + h / 2.0, 6)
        cid = canonical_candidate_id(
            snapshot.panel_spec.spec_revision,
            surf.id,
            cx_w,
            cy_w,
            angle,
            w,
            h,
            surf.mount or "flush",
            symmetric_180=snapshot.panel_spec.symmetric_180,
        )
        out.append(CandidatePanel(
            candidate_id=cid,
            face_id=surf.id,
            spec_revision=snapshot.panel_spec.spec_revision,
            polygon_m=ring,
            center_xy_m=(cx_w, cy_w),
            origin_xy_m=(px, py),
            rotation_deg=angle,
            physical_dims_m=(spec.width_m, spec.height_m),
            projected_dims_m=(w, h),
            mount=surf.mount or "flush",
            cost_vnd=snapshot.panel_spec.price_vnd,
            annual_energy_kwh=float(ev.annual_kwh),
            energy_centi_kwh=int(round(ev.annual_kwh * 100.0)),
            shading_loss_pct=round(float(ev.loss_pct), 2),
            source_grid_tags=[grid_tag],
            eligible=True,
            eligibility_reasons=["eligible"],
        ))
    return out


def _generate_own_grid_candidates(
    snapshot: SceneSnapshot,
    cfg: ProjectConfig,
    spec: PanelSpec,
    ctx: Any,
    energy_ctx: EnergyContext,
    own_surfaces: list[tuple[Any, Any]],
    no_go_union: Any,
    *,
    top_k_per_face: int = 2,
) -> list[list[CandidatePanel]]:
    """Generate grids for sloped / tilted_rack / tracker / obstacle-top faces."""
    grids: list[list[CandidatePanel]] = []
    max_shade = snapshot.rules.max_shading_loss_pct
    for f_idx, (surface, region) in enumerate(own_surfaces):
        shrunk = region.intersection(surface.polygon.buffer(-cfg.panel_gap_m / 2.0, join_style=2))
        if shrunk.is_empty:
            continue
        level = round(contour_angle(surface, cfg), 3)
        angles = sorted({level, round((level + 90.0) % 180.0, 3)})
        face_grids: list[tuple[int, list[CandidatePanel]]] = []
        for angle in angles:
            dims = footprint_dims(spec.width_m, spec.height_m, angle, surface, cfg)
            spacing = row_spacing(spec.width_m, spec.height_m, angle, surface, cfg)
            if dims is None or spacing is None:
                continue
            pw, ph = (round(v, 6) for v in dims)
            sx, sy = spacing
            rad = math.radians(angle)
            co, si = math.cos(rad), math.sin(rad)
            minx, miny, maxx, maxy = rotate(shrunk, -angle, origin=(0, 0)).bounds
            nx = int((maxx - minx - pw + 1e-7) // sx) + 1 if maxx - minx >= pw - 1e-7 else 0
            ny = int((maxy - miny - ph + 1e-7) // sy) + 1 if maxy - miny >= ph - 1e-7 else 0
            if not nx or not ny:
                continue
            spare_x = maxx - minx - ((nx - 1) * sx + pw)
            spare_y = maxy - miny - ((ny - 1) * sy + ph)
            for oi, (ox, oy) in enumerate([(0.0, 0.0), (spare_x / 2.0, spare_y / 2.0)]):
                gtag = f"own_{f_idx}_a{angle}_o{oi}"
                cands: list[CandidatePanel] = []
                for row in range(ny):
                    for col in range(nx):
                        x = minx + ox + col * sx
                        y = miny + oy + row * sy
                        cx, cy = x + pw / 2.0, y + ph / 2.0
                        px = round(cx * co - cy * si - pw / 2.0, 6)
                        py = round(cx * si + cy * co - ph / 2.0, 6)
                        poly = panel_shape(px, py, pw, ph, angle)
                        if not (shrunk.covers(poly) and ctx.usable_roof.covers(poly) and overlap_ratio(poly, ctx.obstacle_union) <= 1e-9):
                            continue
                        if no_go_union is not None and not no_go_union.is_empty and overlap_ratio(poly, no_go_union) > 1e-9:
                            continue
                        ev = energy_ctx.evaluate(poly, spec.power_w, surface)
                        if ev.loss_pct > max_shade or ev.mean_cover >= 0.55 or ev.worst_cover >= 0.50:
                            continue
                        ring = [(round(float(rx), 6), round(float(ry), 6)) for rx, ry in list(poly.exterior.coords)[:-1]]
                        cx_w, cy_w = round(px + pw / 2.0, 6), round(py + ph / 2.0, 6)
                        cid = canonical_candidate_id(
                            snapshot.panel_spec.spec_revision,
                            surface.id, cx_w, cy_w, angle, pw, ph, surface.mount or "flush",
                            symmetric_180=snapshot.panel_spec.symmetric_180,
                        )
                        cands.append(CandidatePanel(
                            candidate_id=cid,
                            face_id=surface.id,
                            spec_revision=snapshot.panel_spec.spec_revision,
                            polygon_m=ring,
                            center_xy_m=(cx_w, cy_w),
                            origin_xy_m=(px, py),
                            rotation_deg=angle,
                            physical_dims_m=(spec.width_m, spec.height_m),
                            projected_dims_m=(pw, ph),
                            mount=surface.mount or "flush",
                            cost_vnd=snapshot.panel_spec.price_vnd,
                            annual_energy_kwh=float(ev.annual_kwh),
                            energy_centi_kwh=int(round(ev.annual_kwh * 100.0)),
                            shading_loss_pct=round(float(ev.loss_pct), 2),
                            source_grid_tags=[gtag],
                            eligible=True,
                            eligibility_reasons=["eligible"],
                        ))
                if cands:
                    face_grids.append((sum(c.energy_centi_kwh for c in cands), cands))
        face_grids.sort(key=lambda item: item[0], reverse=True)
        for _, cg in face_grids[:top_k_per_face]:
            grids.append(cg)
    return grids


def _merge_and_dedup_candidates(
    candidate_lists: list[list[CandidatePanel]],
    *,
    max_candidates: int,
) -> tuple[list[CandidatePanel], bool, str | None, int]:
    """Merge candidates with 1mm collision guard; never silently merge distinct geometries."""
    by_id: dict[str, CandidatePanel] = {}
    for clist in candidate_lists:
        for cand in clist:
            cid = cand.candidate_id
            if cid not in by_id:
                by_id[cid] = cand
            else:
                existing = by_id[cid]
                # Collision guard: verify geometry centers/dims really agree within 1mm
                dc = math.hypot(
                    existing.center_xy_m[0] - cand.center_xy_m[0],
                    existing.center_xy_m[1] - cand.center_xy_m[1],
                )
                dd = max(
                    abs(existing.projected_dims_m[0] - cand.projected_dims_m[0]),
                    abs(existing.projected_dims_m[1] - cand.projected_dims_m[1]),
                )
                if dc <= 0.0015 and dd <= 0.0015 and existing.face_id == cand.face_id:
                    merged_tags = sorted(set(existing.source_grid_tags) | set(cand.source_grid_tags))
                    by_id[cid] = existing.model_copy(update={"source_grid_tags": merged_tags})
                else:
                    # Retain distinct disambiguator on fingerprint collision
                    suffix = 1
                    new_cid = f"{cid}_d{suffix}"
                    while new_cid in by_id:
                        suffix += 1
                        new_cid = f"{cid}_d{suffix}"
                    by_id[new_cid] = cand.model_copy(update={"candidate_id": new_cid})

    all_cands = list(by_id.values())
    raw_count = len(all_cands)
    truncated = False
    reason = None
    if raw_count > max_candidates:
        # Keep highest-energy candidates deterministically, then re-sort by candidate_id
        all_cands.sort(key=lambda c: (-c.energy_centi_kwh, c.candidate_id))
        all_cands = all_cands[:max_candidates]
        truncated = True
        reason = f"candidate_cap_{max_candidates}_from_{raw_count}"
    all_cands.sort(key=lambda c: c.candidate_id)
    return all_cands, truncated, reason, raw_count


def reevaluate_previous_panels_as_seeds(
    snapshot: SceneSnapshot,
    previous_panels: list[CandidatePanel],
    *,
    ctx: Any | None = None,
    energy_ctx: EnergyContext | None = None,
) -> tuple[list[CandidatePanel], dict[str, str]]:
    """Re-evaluate each previous panel on the NEW snapshot to determine still-eligible seeds & exact reasons."""
    cfg, spec, obstacles = snapshot_to_legacy_inputs(snapshot)
    ctx = ctx or build_context(cfg, obstacles, None)
    energy_ctx = energy_ctx or EnergyContext(cfg, obstacles, geometry=ctx)
    margin = cfg.setback_m + cfg.layout_edge_reserve_m
    face_regions = {s.id: r for s, r in installable_regions(ctx.surfaces, margin)}
    faces_by_id = {s.id: s for s in ctx.surfaces}
    no_go_union = unary_union([Polygon(r) for r in snapshot.geometry.no_go_rings_m]) if snapshot.geometry.no_go_rings_m else None

    seeds: list[CandidatePanel] = []
    reasons: dict[str, str] = {}
    for old in previous_panels:
        if old.spec_revision != snapshot.panel_spec.spec_revision:
            reasons[old.candidate_id] = "spec"
            continue
        surf = faces_by_id.get(old.face_id)
        if surf is None or old.face_id not in face_regions:
            reasons[old.candidate_id] = "geometry"
            continue
        dims = footprint_dims(spec.width_m, spec.height_m, old.rotation_deg % 180.0, surf, cfg)
        if dims is None:
            reasons[old.candidate_id] = "geometry"
            continue
        pw, ph = round(dims[0], 6), round(dims[1], 6)
        if abs(pw - old.projected_dims_m[0]) > 0.02 or abs(ph - old.projected_dims_m[1]) > 0.02:
            reasons[old.candidate_id] = "spec"
            continue
        px, py = old.origin_xy_m
        poly = panel_shape(px, py, pw, ph, old.rotation_deg)
        if not (ctx.usable_roof.covers(poly) and face_regions[old.face_id].covers(poly)):
            reasons[old.candidate_id] = "geometry"
            continue
        if overlap_ratio(poly, ctx.obstacle_union) > 1e-9:
            reasons[old.candidate_id] = "clearance"
            continue
        if no_go_union is not None and not no_go_union.is_empty and overlap_ratio(poly, no_go_union) > 1e-9:
            reasons[old.candidate_id] = "geometry"
            continue
        ev = energy_ctx.evaluate(poly, spec.power_w, surf)
        if ev.loss_pct > snapshot.rules.max_shading_loss_pct or ev.mean_cover >= 0.55 or ev.worst_cover >= 0.50:
            reasons[old.candidate_id] = "quality_floor"
            continue
        reasons[old.candidate_id] = "eligible"
        ring = [(round(float(x), 6), round(float(y), 6)) for x, y in list(poly.exterior.coords)[:-1]]
        cx_w, cy_w = round(px + pw / 2.0, 6), round(py + ph / 2.0, 6)
        cid = canonical_candidate_id(
            snapshot.panel_spec.spec_revision,
            surf.id, cx_w, cy_w, old.rotation_deg, pw, ph, surf.mount or "flush",
            symmetric_180=snapshot.panel_spec.symmetric_180,
        )
        seeds.append(CandidatePanel(
            candidate_id=cid,
            face_id=surf.id,
            spec_revision=snapshot.panel_spec.spec_revision,
            polygon_m=ring,
            center_xy_m=(cx_w, cy_w),
            origin_xy_m=(px, py),
            rotation_deg=old.rotation_deg,
            physical_dims_m=(spec.width_m, spec.height_m),
            projected_dims_m=(pw, ph),
            mount=surf.mount or "flush",
            cost_vnd=snapshot.panel_spec.price_vnd,
            annual_energy_kwh=float(ev.annual_kwh),
            energy_centi_kwh=int(round(ev.annual_kwh * 100.0)),
            shading_loss_pct=round(float(ev.loss_pct), 2),
            source_grid_tags=["previous_seed"],
            eligible=True,
            eligibility_reasons=["eligible"],
        ))
    return seeds, reasons


def build_candidate_universe(
    snapshot: SceneSnapshot,
    *,
    mode: str = "common_multi_grid",  # "single_disjoint_grid" | "common_multi_grid"
    top_k_grids: int | None = None,
    previous_panels: list[CandidatePanel] | None = None,
    ctx: Any | None = None,
    energy_ctx: EnergyContext | None = None,
) -> CandidateUniverse:
    """Build either a single disjoint grid (E04) or multi-grid conflict universe (E05/E06/E07)."""
    t0 = perf_counter_ns()
    cfg, spec, obstacles = snapshot_to_legacy_inputs(snapshot)
    ctx = ctx or build_context(cfg, obstacles, None)
    t_geom = perf_counter_ns()
    energy_ctx = energy_ctx or EnergyContext(cfg, obstacles, geometry=ctx)
    t_energy = perf_counter_ns()

    margin = cfg.setback_m + cfg.layout_edge_reserve_m
    regions = installable_regions(ctx.surfaces, margin)
    own_fn = lambda s: s.id.startswith(TOP_PREFIX) or own_grid(s)
    main_surfaces = [(s, r) for s, r in regions if not own_fn(s)]
    own_surfaces = [(s, r) for s, r in regions if own_fn(s)]
    for reg in [ctx.usable_roof, ctx.obstacle_union, *(r for _, r in main_surfaces)]:
        if reg is not None:
            prepare(reg)
    no_go_union = unary_union([Polygon(r) for r in snapshot.geometry.no_go_rings_m]) if snapshot.geometry.no_go_rings_m else None
    if no_go_union is not None:
        prepare(no_go_union)

    k_grids = 1 if mode == "single_disjoint_grid" else (top_k_grids or snapshot.solver_config.top_k_grids)
    extra_angles = [p.rotation_deg for p in (previous_panels or [])]
    angles = _discover_angles(cfg, ctx.roof, extra_angles=extra_angles)

    phases = [(0.0, 0.0), (0.5, 0.0), (0.0, 0.5), (0.5, 0.5)]
    budget_ns = int(snapshot.solver_config.candidate_gen_budget_s * 1e9)
    budget_reached = False
    evaluated_grids: list[tuple[int, str, list[CandidatePanel]]] = []

    if main_surfaces:
        for angle in angles:
            for fx, fy in phases:
                if (perf_counter_ns() - t0) >= budget_ns and evaluated_grids:
                    budget_reached = True
                    break
                tag = f"grid_a{angle}_fx{fx}_fy{fy}"
                cands = _generate_grid_candidates(
                    snapshot, cfg, spec, ctx, energy_ctx, main_surfaces, no_go_union,
                    angle=angle, fx=fx, fy=fy, grid_tag=tag,
                )
                evaluated_grids.append((sum(c.energy_centi_kwh for c in cands), tag, cands))
            if budget_reached:
                break

    evaluated_grids.sort(key=lambda item: (-item[0], item[1]))
    chosen_lists: list[list[CandidatePanel]] = [cands for _, _, cands in evaluated_grids[:k_grids] if cands]

    if own_surfaces:
        own_lists = _generate_own_grid_candidates(
            snapshot, cfg, spec, ctx, energy_ctx, own_surfaces, no_go_union,
            top_k_per_face=1 if mode == "single_disjoint_grid" else min(2, k_grids),
        )
        chosen_lists.extend(own_lists)

    if previous_panels and mode != "single_disjoint_grid":
        seeds, _ = reevaluate_previous_panels_as_seeds(snapshot, previous_panels, ctx=ctx, energy_ctx=energy_ctx)
        if seeds:
            chosen_lists.append(seeds)

    candidates, truncated, trunc_reason, raw_count = _merge_and_dedup_candidates(
        chosen_lists, max_candidates=snapshot.solver_config.max_candidates
    )
    t_cands = perf_counter_ns()

    edges = build_conflict_graph(
        candidates,
        snapshot.rules.panel_gap_m,
        max_edges=snapshot.solver_config.max_edges,
    )
    t_graph = perf_counter_ns()

    return CandidateUniverse(
        scene_compute_hash=snapshot.compute_hash,
        candidates=candidates,
        conflict_edges=edges,
        truncated=truncated,
        truncation_reason=trunc_reason,
        partial_universe=budget_reached,
        search_budget_reached=budget_reached,
        raw_candidate_count_before_cap=raw_count,
        generator_config={
            "mode": mode,
            "top_k_grids": k_grids,
            "angles_tried": angles,
            "grids_evaluated": len(evaluated_grids),
            "previous_seeds_injected": bool(previous_panels and mode != "single_disjoint_grid"),
        },
        generation_timings_ms={
            "geometry_ms": round((t_geom - t0) / 1e6, 3),
            "energy_ctx_ms": round((t_energy - t_geom) / 1e6, 3),
            "candidate_gen_ms": round((t_cands - t_energy) / 1e6, 3),
            "conflict_graph_ms": round((t_graph - t_cands) / 1e6, 3),
            "total_ms": round((t_graph - t0) / 1e6, 3),
        },
    )


def oracle_scene_to_candidate_universe(scene: OracleScene, *, scene_compute_hash: str | None = None) -> CandidateUniverse:
    """Convert an independent integer-mm OracleScene directly into a CandidateUniverse (exact coords)."""
    from app.research.evaluation.oracle import compute_oracle_eligibility_and_edges
    from app.research.contracts import sha256_canonical

    eligible_idx, _ = compute_oracle_eligibility_and_edges(scene)
    eligible_set = set(eligible_idx)
    cands: list[CandidatePanel] = []
    for idx, oc in enumerate(scene.candidates):
        x0, y0 = oc.rect.x0 / 1000.0, oc.rect.y0 / 1000.0
        x1, y1 = oc.rect.x1 / 1000.0, oc.rect.y1 / 1000.0
        w, h = x1 - x0, y1 - y0
        cands.append(CandidatePanel(
            candidate_id=oc.candidate_id,
            face_id=oc.face_id,
            spec_revision="oracle_spec_v1",
            polygon_m=[(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
            center_xy_m=((x0 + x1) / 2.0, (y0 + y1) / 2.0),
            origin_xy_m=(x0, y0),
            rotation_deg=0.0,
            physical_dims_m=(w, h),
            projected_dims_m=(w, h),
            mount="flush",
            cost_vnd=oc.cost_vnd,
            annual_energy_kwh=oc.energy_centi_kwh / 100.0,
            energy_centi_kwh=oc.energy_centi_kwh,
            shading_loss_pct=0.0,
            source_grid_tags=["oracle_small"],
            eligible=(idx in eligible_set),
            eligibility_reasons=["eligible" if idx in eligible_set else "oracle_ineligible"],
        ))
    cands.sort(key=lambda c: c.candidate_id)
    edges = build_conflict_graph(cands, scene.gap_m if hasattr(scene, "gap_m") else scene.gap_mm / 1000.0)
    sh = scene_compute_hash or sha256_canonical({"oracle_case_id": scene.case_id})
    return CandidateUniverse(
        scene_compute_hash=sh,
        candidates=cands,
        conflict_edges=edges,
        raw_candidate_count_before_cap=len(cands),
        generator_config={"mode": "oracle_small_bridge", "gap_mm": scene.gap_mm},
    )
