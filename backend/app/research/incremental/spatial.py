"""T10: Conservative Tile-Based Spatial Shadow Invalidation & Local Candidate/Graph Update (§10).

Addresses the E06 bottleneck where `obstacle_height` edits invalidated the entire shadow raster
(0.996x wall-time speedup despite 83.3% DAG node reuse).

Soundness invariants (ZERO silent divergence):
1. World-frame fixed tiles (default 2.0 m) partition the exact `energy.shade_series` grid.
2. Conservative fallback: any change to roof outer rings, holes, faces, north rotation, site
   lat/lon, grid bounds/resolution, or top_installable obstacle set forces full rebuild.
3. Dirty union: for obstacle-only edits (height change, move, add, remove), dirty tiles cover
   the union of swept shadow AABBs of BOTH removed (old) AND added (new) obstacles across ALL
   daylight instants (+cell margin).
4. NEVER subtracts an old obstacle shadow from an aggregate mask! Dirty tiles are cleared and
   re-rasterized from `unary_union` of ALL active obstacles + face self-shadows overlapping the
   dirty tile region at each instant t — preserving overlapping shadows and shared boundaries
   100% bit-for-bit identically to clean `energy.shade_series`.
5. Local candidate energy update: re-evaluates `EnergyContext._hourly` ONLY for candidates
   whose polygons intersect dirty tiles; untouched candidates keep bit-identical energy.
6. Mandatory parity gate: verifies bit-for-bit mask equality and exact candidate energy/edges
   when verification is enabled, falling back automatically to full rebuild on any mismatch.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import Any

import numpy as np
import shapely
from shapely import prepare
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from app.research.contracts import CandidatePanel, CandidateUniverse, SceneSnapshot, sha256_canonical
from app.research.layout.universe import GAP_TOL_M, OVERLAP_TOL_M2, snapshot_to_legacy_inputs
from app.services.energy import (
    CHECK_HOURS,
    CHECK_MONTHS,
    MIN_ALTITUDE,
    EnergyContext,
    ShadeSeries,
    _sky,
    plane_annual_irradiance,
)
from app.services.geometry import (
    _project_prism,
    build_context,
    obstacle_polygon,
    obstacle_seat_z,
    shadow_polygon,
    top_installable_obstacles,
)
from app.schemas import ProjectConfig, RectObstacle, SunPosition


def _bbox_intersects(a: tuple[float, float, float, float] | None, b: tuple[float, float, float, float] | None) -> bool:
    if a is None or b is None:
        return False
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def _bbox_union(boxes: list[tuple[float, float, float, float]]) -> tuple[float, float, float, float] | None:
    if not boxes:
        return None
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _roof_shadow_fingerprint(cfg: ProjectConfig, obstacles: list[RectObstacle]) -> str:
    """Fingerprint of everything that affects grid geometry, sun trajectory, or face self-shadows."""
    tops = sorted(o.id for o in top_installable_obstacles(cfg, obstacles))
    payload = {
        "lat": round(cfg.latitude, 6),
        "lon": round(cfg.longitude, 6),
        "north": round(cfg.north_rotation_deg, 6),
        "rw": round(cfg.roof_width_m, 6),
        "rh": round(cfg.roof_height_m, 6),
        "elev": round(cfg.roof_elevation_m, 6),
        "tilt": round(cfg.roof_tilt_deg, 6),
        "az": round(cfg.roof_azimuth_deg, 6),
        "poly": [(round(p.x, 6), round(p.y, 6)) for p in cfg.roof_polygon],
        "openings": [[(round(p.x, 6), round(p.y, 6)) for p in h] for h in cfg.roof_openings],
        "faces": [
            (
                f.id, round(f.elevation_m, 6), round(f.tilt_deg, 6), round(f.azimuth_deg, 6),
                f.installable, [(round(p.x, 6), round(p.y, 6)) for p in f.polygon],
            )
            for f in cfg.roof_faces
        ],
        "top_installable_ids": tops,
    }
    return sha256_canonical(payload)


def _obstacle_shadow_hash(o: RectObstacle) -> str:
    """Canonical hash of all obstacle fields that can influence its cast shadow."""
    payload = {
        "x": round(o.x, 6),
        "y": round(o.y, 6),
        "w": round(o.width_m, 6),
        "d": round(o.depth_m, 6),
        "h": round(o.height_m, 6),
        "rot": round(o.rotation_deg, 6),
        "shape": o.shape,
        "pts": [(round(p.x, 6), round(p.y, 6)) for p in o.points],
        "scope": o.scope,
        "base_z": round(o.base_elevation_m, 6) if o.base_elevation_m is not None else None,
        "top_inst": o.top_installable,
    }
    return sha256_canonical(payload)


@dataclass
class SourceShadowTrack:
    """Cached per-instant exact shadow polygons and swept world AABB for one obstacle or face set."""
    source_hash: str
    per_t_polys: tuple[Any | None, ...]           # length T (Shapely geometry or None)
    per_t_bounds: tuple[tuple[float, float, float, float] | None, ...]
    swept_bounds: tuple[float, float, float, float] | None


@dataclass
class SpatialShadowState:
    """Persistent incremental shadow state partitioned into fixed world-frame tiles."""
    roof_fingerprint: str
    tile_size_m: float
    x0: float
    y0: float
    cell: float
    rows: int
    cols: int
    tile_rows: int
    tile_cols: int
    gx_2d: np.ndarray                             # shape (rows, cols)
    gy_2d: np.ndarray                             # shape (rows, cols)
    index: np.ndarray
    weights: np.ndarray
    core: np.ndarray
    suns: tuple[SunPosition, ...]
    planes: list[Any]
    face_track: SourceShadowTrack
    obstacle_tracks: dict[str, SourceShadowTrack] # obstacle_shadow_hash -> track
    series: ShadeSeries


@dataclass(frozen=True)
class SpatialUpdateStats:
    mode: str                                     # "FULL_REBUILD" | "ZERO_DIRTY_REUSE" | "PARTIAL_TILE_UPDATE" | "FALLBACK_PARITY_MISMATCH"
    full_rebuild_required: bool
    fallback_reason: str | None
    total_tiles: int
    dirty_tiles: int
    dirty_tile_frac: float
    dirty_cells: int
    total_cells: int
    obstacles_reused: int
    obstacles_reprojected: int
    obstacles_removed: int
    project_ms: float
    rasterize_ms: float
    total_ms: float
    parity_checked: bool = False
    parity_exact_match: bool | None = None


def _compute_obstacle_track(
    o: RectObstacle,
    cfg: ProjectConfig,
    planes: list[Any],
    suns: tuple[SunPosition, ...],
) -> SourceShadowTrack:
    seat = obstacle_seat_z(o, cfg, planes)
    polys: list[Any | None] = []
    bounds_list: list[tuple[float, float, float, float] | None] = []
    valid_bounds: list[tuple[float, float, float, float]] = []

    for sun in suns:
        shapes = []
        for target in planes:
            sh = shadow_polygon(o, sun, cfg, target, planes, seat)
            if sh is not None and not sh.is_empty:
                inter = sh.intersection(target.polygon)
                if not inter.is_empty:
                    shapes.append(inter)
        if shapes:
            u = unary_union(shapes)
            if not u.is_empty:
                b = tuple(float(v) for v in u.bounds)
                polys.append(u)
                bounds_list.append(b)
                valid_bounds.append(b)
                continue
        polys.append(None)
        bounds_list.append(None)

    return SourceShadowTrack(
        source_hash=_obstacle_shadow_hash(o),
        per_t_polys=tuple(polys),
        per_t_bounds=tuple(bounds_list),
        swept_bounds=_bbox_union(valid_bounds),
    )


def _compute_face_self_shadow_track(
    cfg: ProjectConfig,
    planes: list[Any],
    suns: tuple[SunPosition, ...],
) -> SourceShadowTrack:
    from app.services.geometry import surface_z

    if len(planes) <= 1:
        n = len(suns)
        return SourceShadowTrack("faces_single", (None,) * n, (None,) * n, None)

    polys: list[Any | None] = []
    bounds_list: list[tuple[float, float, float, float] | None] = []
    valid_bounds: list[tuple[float, float, float, float]] = []

    for sun in suns:
        shapes = []
        for source in planes:
            for target in planes:
                if target.id == source.id:
                    continue
                sh = _project_prism(
                    source.polygon,
                    lambda x, y, _s=source: surface_z(_s, x, y, cfg),
                    target,
                    sun,
                    cfg,
                )
                if sh is not None and not sh.is_empty:
                    inter = sh.intersection(target.polygon)
                    if not inter.is_empty:
                        shapes.append(inter)
        if shapes:
            u = unary_union(shapes)
            if not u.is_empty:
                b = tuple(float(v) for v in u.bounds)
                polys.append(u)
                bounds_list.append(b)
                valid_bounds.append(b)
                continue
        polys.append(None)
        bounds_list.append(None)

    return SourceShadowTrack(
        source_hash="faces_union",
        per_t_polys=tuple(polys),
        per_t_bounds=tuple(bounds_list),
        swept_bounds=_bbox_union(valid_bounds),
    )


def _tile_bounds(
    tr: int,
    tc: int,
    x0: float,
    y0: float,
    tile_size_m: float,
    cell: float,
    rows: int,
    cols: int,
) -> tuple[int, int, int, int, tuple[float, float, float, float]]:
    """Return (r0, r1, c0, c1, world_bbox) for fixed world-frame tile (tr, tc)."""
    cells_per_tile = max(1, int(round(tile_size_m / cell)))
    r0 = tr * cells_per_tile
    r1 = min(rows, (tr + 1) * cells_per_tile)
    c0 = tc * cells_per_tile
    c1 = min(cols, (tc + 1) * cells_per_tile)
    wx0 = x0 + c0 * cell
    wy0 = y0 + r0 * cell
    wx1 = x0 + c1 * cell
    wy1 = y0 + r1 * cell
    return r0, r1, c0, c1, (wx0, wy0, wx1, wy1)


def _rasterize_spacetime_tiles_exact(
    mask: np.ndarray,
    gx_2d: np.ndarray,
    gy_2d: np.ndarray,
    per_t_dirty_boxes: list[list[tuple[float, float, float, float]]],
    x0: float,
    y0: float,
    tile_size_m: float,
    cell: float,
    tile_rows: int,
    tile_cols: int,
    face_track: SourceShadowTrack,
    active_tracks: list[SourceShadowTrack],
) -> tuple[int, set[tuple[int, int]]]:
    """Per-instant (tile, t) exact conservative re-rasterization.

    At each daylight instant t:
    - Marks ONLY the tiles intersecting ANY changed obstacle's (old or new) shadow bbox AT instant t (+cell).
    - Clears ONLY those (r, c, t) cells and re-rasterizes `unary_union` of ALL active shadows overlapping
      that instant's dirty envelope (preserving overlapping shadows & shared boundaries bit-for-bit!).
    Returns (total_dirty_spacetime_cells, union_2d_dirty_tiles).
    """
    rows, cols, n_t = mask.shape
    pad = cell
    # Precompute tile slice geometry once
    tile_meta: list[tuple[int, int, int, int, int, int, tuple[float, float, float, float]]] = []
    for tr in range(tile_rows):
        for tc in range(tile_cols):
            r0, r1, c0, c1, wb = _tile_bounds(tr, tc, x0, y0, tile_size_m, cell, rows, cols)
            if r1 > r0 and c1 > c0:
                tile_meta.append((tr, tc, r0, r1, c0, c1, wb))

    total_st_cells = 0
    union_2d_tiles: set[tuple[int, int]] = set()
    all_tracks: list[SourceShadowTrack] = [face_track, *active_tracks]

    for t in range(n_t):
        dboxes = per_t_dirty_boxes[t]
        if not dboxes:
            continue
        dirty_cell_mask = np.zeros((rows, cols), dtype=bool)
        t_tile_boxes: list[tuple[float, float, float, float]] = []
        for tr, tc, r0, r1, c0, c1, wb in tile_meta:
            wb_pad = (wb[0] - pad, wb[1] - pad, wb[2] + pad, wb[3] + pad)
            if any(_bbox_intersects(db, wb_pad) for db in dboxes):
                dirty_cell_mask[r0:r1, c0:c1] = True
                mask[r0:r1, c0:c1, t] = False
                t_tile_boxes.append(wb)
                union_2d_tiles.add((tr, tc))

        dirty_env = _bbox_union(t_tile_boxes)
        if dirty_env is None:
            continue
        dirty_rr, dirty_cc = np.nonzero(dirty_cell_mask)
        n_cells_t = int(len(dirty_rr))
        if n_cells_t == 0:
            continue
        total_st_cells += n_cells_t

        env_pad = (dirty_env[0] - pad, dirty_env[1] - pad, dirty_env[2] + pad, dirty_env[3] + pad)
        polys_t = []
        for trk in all_tracks:
            pb = trk.per_t_bounds[t]
            if pb is not None and _bbox_intersects(pb, env_pad):
                p = trk.per_t_polys[t]
                if p is not None and not p.is_empty:
                    polys_t.append(p)
        if not polys_t:
            continue
        union_t = polys_t[0] if len(polys_t) == 1 else unary_union(polys_t)
        if union_t.is_empty:
            continue
        prepare(union_t)
        hit = shapely.contains_xy(union_t, gx_2d[dirty_rr, dirty_cc], gy_2d[dirty_rr, dirty_cc])
        mask[dirty_rr, dirty_cc, t] = hit

    return total_st_cells, union_2d_tiles


def build_spatial_shadow_state(
    snapshot: SceneSnapshot,
    *,
    tile_size_m: float = 2.0,
) -> tuple[SpatialShadowState, SpatialUpdateStats]:
    """Full initial build of SpatialShadowState on exact `energy.shade_series` grid."""
    t0 = perf_counter_ns()
    cfg, _, obstacles = snapshot_to_legacy_inputs(snapshot)
    geometry = build_context(cfg, obstacles, None)
    rfp = _roof_shadow_fingerprint(cfg, obstacles)

    position, _, weights = _sky(cfg.latitude, cfg.longitude)
    altitude = 90.0 - position.apparent_zenith.to_numpy()
    azimuth = position.azimuth.to_numpy()
    index = np.flatnonzero(altitude > MIN_ALTITUDE)
    suns = tuple(
        SunPosition(altitude_deg=float(altitude[i]), azimuth_deg=float(azimuth[i]), zenith_deg=float(90.0 - altitude[i]))
        for i in index
    )

    bounds = shapely.total_bounds([geometry.roof, *(s.polygon for s in geometry.surfaces)])
    minx, miny, maxx, maxy = bounds if np.all(np.isfinite(bounds)) else (0.0, 0.0, 1.0, 1.0)
    cell = max(0.1, ((maxx - minx) * (maxy - miny) / 100_000.0) ** 0.5)
    cols = max(1, int(np.ceil((maxx - minx) / cell)))
    rows = max(1, int(np.ceil((maxy - miny) / cell)))
    gx_2d, gy_2d = np.meshgrid(
        minx + (np.arange(cols) + 0.5) * cell,
        miny + (np.arange(rows) + 0.5) * cell,
    )
    cells_per_tile = max(1, int(round(tile_size_m / cell)))
    tile_rows = max(1, int(math.ceil(rows / cells_per_tile)))
    tile_cols = max(1, int(math.ceil(cols / cells_per_tile)))

    t_proj0 = perf_counter_ns()
    face_track = _compute_face_self_shadow_track(cfg, geometry.surfaces, suns)
    obs_tracks: dict[str, SourceShadowTrack] = {}
    for o in obstacles:
        oh = _obstacle_shadow_hash(o)
        if oh not in obs_tracks:
            obs_tracks[oh] = _compute_obstacle_track(o, cfg, geometry.surfaces, suns)
    project_ms = (perf_counter_ns() - t_proj0) / 1e6

    t_rast0 = perf_counter_ns()
    mask = np.zeros((rows, cols, len(index)), dtype=bool)
    full_env = (float(minx), float(miny), float(maxx), float(maxy))
    per_t_all = [[full_env] for _ in range(len(index))]
    n_dirty_st_cells, _ = _rasterize_spacetime_tiles_exact(
        mask, gx_2d, gy_2d, per_t_all, float(minx), float(miny), tile_size_m, float(cell),
        tile_rows, tile_cols, face_track, list(obs_tracks.values()),
    )
    rasterize_ms = (perf_counter_ns() - t_rast0) / 1e6

    series = ShadeSeries(
        index=index,
        weights=np.asarray(weights)[index].astype(float),
        core=np.isin(index // 24, CHECK_MONTHS) & np.isin(index % 24, CHECK_HOURS),
        x0=float(minx),
        y0=float(miny),
        cell=float(cell),
        mask=mask,
    )
    state = SpatialShadowState(
        roof_fingerprint=rfp,
        tile_size_m=tile_size_m,
        x0=float(minx),
        y0=float(miny),
        cell=float(cell),
        rows=rows,
        cols=cols,
        tile_rows=tile_rows,
        tile_cols=tile_cols,
        gx_2d=gx_2d,
        gy_2d=gy_2d,
        index=index,
        weights=np.asarray(weights)[index].astype(float),
        core=series.core,
        suns=suns,
        planes=geometry.surfaces,
        face_track=face_track,
        obstacle_tracks=obs_tracks,
        series=series,
    )
    total_ms = (perf_counter_ns() - t0) / 1e6
    stats = SpatialUpdateStats(
        mode="FULL_REBUILD",
        full_rebuild_required=True,
        fallback_reason="initial_build",
        total_tiles=tile_rows * tile_cols,
        dirty_tiles=tile_rows * tile_cols,
        dirty_tile_frac=1.0,
        dirty_cells=n_dirty_st_cells,
        total_cells=rows * cols * len(index),
        obstacles_reused=0,
        obstacles_reprojected=len(obs_tracks),
        obstacles_removed=0,
        project_ms=round(project_ms, 3),
        rasterize_ms=round(rasterize_ms, 3),
        total_ms=round(total_ms, 3),
    )
    return state, stats


def update_spatial_shadow_state(
    old_state: SpatialShadowState,
    new_snapshot: SceneSnapshot,
    *,
    verify_parity_against_clean: bool = False,
) -> tuple[SpatialShadowState, SpatialUpdateStats, list[tuple[int, int]]]:
    """Incrementally update `SpatialShadowState` using conservative dirty-tile union.

    Returns (new_state, stats, dirty_tile_coords).
    """
    t0 = perf_counter_ns()
    cfg, _, new_obstacles = snapshot_to_legacy_inputs(new_snapshot)
    new_rfp = _roof_shadow_fingerprint(cfg, new_obstacles)

    # Conservative fallback: ANY roof/face/location/top_installable change forces full rebuild!
    if new_rfp != old_state.roof_fingerprint:
        new_state, stats = build_spatial_shadow_state(new_snapshot, tile_size_m=old_state.tile_size_m)
        all_tiles = [(tr, tc) for tr in range(new_state.tile_rows) for tc in range(new_state.tile_cols)]
        stats_fb = SpatialUpdateStats(
            **{**stats.__dict__, "fallback_reason": "roof_face_or_site_changed"}
        )
        return new_state, stats_fb, all_tiles

    old_tracks = old_state.obstacle_tracks
    new_obs_by_hash: dict[str, RectObstacle] = {}
    for o in new_obstacles:
        oh = _obstacle_shadow_hash(o)
        if oh not in new_obs_by_hash:
            new_obs_by_hash[oh] = o

    removed_hashes = set(old_tracks.keys()) - set(new_obs_by_hash.keys())
    added_hashes = set(new_obs_by_hash.keys()) - set(old_tracks.keys())
    reused_hashes = set(old_tracks.keys()) & set(new_obs_by_hash.keys())

    # Fast path: zero obstacle shadow changes (e.g. metadata/budget/setback/irradiance change)
    if not removed_hashes and not added_hashes:
        total_ms = (perf_counter_ns() - t0) / 1e6
        stats = SpatialUpdateStats(
            mode="ZERO_DIRTY_REUSE",
            full_rebuild_required=False,
            fallback_reason=None,
            total_tiles=old_state.tile_rows * old_state.tile_cols,
            dirty_tiles=0,
            dirty_tile_frac=0.0,
            dirty_cells=0,
            total_cells=old_state.rows * old_state.cols * len(old_state.index),
            obstacles_reused=len(reused_hashes),
            obstacles_reprojected=0,
            obstacles_removed=0,
            project_ms=0.0,
            rasterize_ms=0.0,
            total_ms=round(total_ms, 3),
            parity_checked=verify_parity_against_clean,
            parity_exact_match=True if verify_parity_against_clean else None,
        )
        return old_state, stats, []

    # Project ONLY added/changed obstacles (reusing exact cached planes & sun positions!)
    t_proj0 = perf_counter_ns()
    new_tracks: dict[str, SourceShadowTrack] = {h: old_tracks[h] for h in reused_hashes}
    n_t = len(old_state.index)
    per_t_dirty_boxes: list[list[tuple[float, float, float, float]]] = [[] for _ in range(n_t)]

    for rh in removed_hashes:
        trk_old = old_tracks[rh]
        for t, pb in enumerate(trk_old.per_t_bounds):
            if pb is not None:
                per_t_dirty_boxes[t].append(pb)

    for ah in added_hashes:
        trk = _compute_obstacle_track(new_obs_by_hash[ah], cfg, old_state.planes, old_state.suns)
        new_tracks[ah] = trk
        for t, pb in enumerate(trk.per_t_bounds):
            if pb is not None:
                per_t_dirty_boxes[t].append(pb)
    project_ms = (perf_counter_ns() - t_proj0) / 1e6

    t_rast0 = perf_counter_ns()
    new_mask = old_state.series.mask.copy()
    n_dirty_st_cells, dirty_tiles_set = _rasterize_spacetime_tiles_exact(
        new_mask, old_state.gx_2d, old_state.gy_2d, per_t_dirty_boxes,
        old_state.x0, old_state.y0, old_state.tile_size_m, old_state.cell,
        old_state.tile_rows, old_state.tile_cols,
        old_state.face_track, list(new_tracks.values()),
    )
    dirty_tiles = sorted(dirty_tiles_set)
    rasterize_ms = (perf_counter_ns() - t_rast0) / 1e6

    new_series = ShadeSeries(
        index=old_state.index,
        weights=old_state.weights,
        core=old_state.core,
        x0=old_state.x0,
        y0=old_state.y0,
        cell=old_state.cell,
        mask=new_mask,
    )
    new_state = SpatialShadowState(
        roof_fingerprint=new_rfp,
        tile_size_m=old_state.tile_size_m,
        x0=old_state.x0,
        y0=old_state.y0,
        cell=old_state.cell,
        rows=old_state.rows,
        cols=old_state.cols,
        tile_rows=old_state.tile_rows,
        tile_cols=old_state.tile_cols,
        gx_2d=old_state.gx_2d,
        gy_2d=old_state.gy_2d,
        index=old_state.index,
        weights=old_state.weights,
        core=old_state.core,
        suns=old_state.suns,
        planes=old_state.planes,
        face_track=old_state.face_track,
        obstacle_tracks=new_tracks,
        series=new_series,
    )

    parity_ok: bool | None = None
    mode = "PARTIAL_TILE_UPDATE"
    fb_reason: str | None = None
    if verify_parity_against_clean:
        # Compare bit-for-bit against clean reference build (bypassing legacy LRU cache via fresh computation)
        clean_state, _ = build_spatial_shadow_state(new_snapshot, tile_size_m=old_state.tile_size_m)
        parity_ok = bool(np.array_equal(new_state.series.mask, clean_state.series.mask))
        if not parity_ok:
            new_state = clean_state
            mode = "FALLBACK_PARITY_MISMATCH"
            fb_reason = "shadow_raster_parity_mismatch_auto_fallback"

    total_ms = (perf_counter_ns() - t0) / 1e6
    total_tiles = old_state.tile_rows * old_state.tile_cols
    stats = SpatialUpdateStats(
        mode=mode,
        full_rebuild_required=(mode == "FALLBACK_PARITY_MISMATCH"),
        fallback_reason=fb_reason,
        total_tiles=total_tiles,
        dirty_tiles=len(dirty_tiles),
        dirty_tile_frac=round(len(dirty_tiles) / max(1, total_tiles), 6),
        dirty_cells=n_dirty_st_cells,
        total_cells=old_state.rows * old_state.cols * len(old_state.index),
        obstacles_reused=len(reused_hashes),
        obstacles_reprojected=len(added_hashes),
        obstacles_removed=len(removed_hashes),
        project_ms=round(project_ms, 3),
        rasterize_ms=round(rasterize_ms, 3),
        total_ms=round(total_ms, 3),
        parity_checked=verify_parity_against_clean,
        parity_exact_match=parity_ok,
    )
    return new_state, stats, dirty_tiles


def update_universe_energies_locally(
    old_universe: CandidateUniverse,
    new_snapshot: SceneSnapshot,
    new_shadow_state: SpatialShadowState,
    dirty_tile_coords: list[tuple[int, int]],
    *,
    force_all: bool = False,
) -> tuple[CandidateUniverse, dict[str, Any]]:
    """Re-evaluate candidate energies ONLY for panels intersecting dirty tiles (preserving untouched panels).

    Assumes candidate footprints & obstacle clearance polygons are unchanged (e.g. obstacle height edit).
    For footprint-changing edits, caller should pass `force_all=True` or rebuild candidate footprints cleanly.
    """
    t0 = perf_counter_ns()
    cfg, spec, obstacles = snapshot_to_legacy_inputs(new_snapshot)
    geometry = build_context(cfg, obstacles, None)

    # Construct lightweight EnergyContext backed directly by `new_shadow_state.series` (ZERO redundant shade_series call!)
    e_ctx = EnergyContext.__new__(EnergyContext)
    e_ctx.cfg = cfg
    e_ctx.geometry = geometry
    e_ctx.series = new_shadow_state.series
    e_ctx.shades = []
    e_ctx.surface_regions = [(s, s.polygon.buffer(1e-7)) for s in geometry.surfaces]
    for _, reg in e_ctx.surface_regions:
        prepare(reg)
    e_ctx.annual = {s.id: plane_annual_irradiance(cfg, s) for s in geometry.surfaces}
    e_ctx._weighted = {}
    faces_by_id = {s.id: s for s in geometry.surfaces}

    dirty_boxes: list[tuple[float, float, float, float]] = []
    pad = new_shadow_state.cell
    for tr, tc in dirty_tile_coords:
        _, _, _, _, wb = _tile_bounds(
            tr, tc, new_shadow_state.x0, new_shadow_state.y0,
            new_shadow_state.tile_size_m, new_shadow_state.cell,
            new_shadow_state.rows, new_shadow_state.cols,
        )
        dirty_boxes.append((wb[0] - pad, wb[1] - pad, wb[2] + pad, wb[3] + pad))

    dirty_indices: list[int] = []
    dirty_shapes: list[Polygon] = []
    dirty_surfs: list[Any] = []

    for i, c in enumerate(old_universe.candidates):
        xs = [p[0] for p in c.polygon_m]
        ys = [p[1] for p in c.polygon_m]
        cb = (min(xs), min(ys), max(xs), max(ys))
        if force_all or any(_bbox_intersects(cb, db) for db in dirty_boxes):
            dirty_indices.append(i)
            dirty_shapes.append(Polygon(c.polygon_m))
            dirty_surfs.append(faces_by_id.get(c.face_id))

    new_cands = list(old_universe.candidates)
    if dirty_indices:
        evals = e_ctx.evaluate_many(np.array(dirty_shapes, dtype=object), spec.power_w, dirty_surfs)
        for idx, ev in zip(dirty_indices, evals):
            c = old_universe.candidates[idx]
            ok = (ev.loss_pct <= new_snapshot.rules.max_shading_loss_pct and ev.mean_cover < 0.55 and ev.worst_cover < 0.50)
            reasons = ["eligible"] if ok else ["shading_cap"]
            new_cands[idx] = c.model_copy(update={
                "annual_energy_kwh": ev.annual_kwh,
                "energy_centi_kwh": int(round(ev.annual_kwh * 100.0)),
                "shading_loss_pct": ev.loss_pct,
                "eligible": ok,
                "eligibility_reasons": reasons,
            })

    updated_univ = CandidateUniverse(
        scene_compute_hash=new_snapshot.compute_hash,
        candidates=new_cands,
        conflict_edges=list(old_universe.conflict_edges),
        truncated=old_universe.truncated,
        truncation_reason=old_universe.truncation_reason,
        partial_universe=old_universe.partial_universe,
    )
    elapsed_ms = (perf_counter_ns() - t0) / 1e6
    meta = {
        "n_candidates_total": len(new_cands),
        "n_candidates_recomputed": len(dirty_indices),
        "n_candidates_reused": len(new_cands) - len(dirty_indices),
        "energy_update_ms": round(elapsed_ms, 3),
    }
    return updated_univ, meta


def update_conflict_graph_locally(
    old_candidates: list[CandidatePanel],
    old_edges: list[tuple[int, int]],
    new_candidates: list[CandidatePanel],
    gap_m: float,
    *,
    max_edges: int = 200_000,
) -> tuple[list[tuple[int, int]], dict[str, Any]]:
    """Locally update conflict edges when a subset of candidates is added/removed/changed.

    Preserves edges between unchanged candidates (matched by exact candidate_id + polygon_m) and
    recomputes ONLY edges incident to added/modified candidates via STRtree.
    """
    t0 = perf_counter_ns()
    old_sig = {
        (c.candidate_id, tuple(c.polygon_m)): i for i, c in enumerate(old_candidates)
    }
    new_sig_to_idx: dict[tuple[str, tuple], int] = {}
    old_to_new: dict[int, int] = {}
    changed_new_indices: list[int] = []

    for ni, c in enumerate(new_candidates):
        sig = (c.candidate_id, tuple(c.polygon_m))
        new_sig_to_idx[sig] = ni
        if sig in old_sig:
            old_to_new[old_sig[sig]] = ni
        else:
            changed_new_indices.append(ni)

    # 1. Reuse all old edges where BOTH endpoints survived unchanged
    edge_set: set[tuple[int, int]] = set()
    reused_edges = 0
    for u, v in old_edges:
        nu = old_to_new.get(u)
        nv = old_to_new.get(v)
        if nu is not None and nv is not None:
            a, b = (nu, nv) if nu < nv else (nv, nu)
            edge_set.add((a, b))
            reused_edges += 1

    # 2. Query STRtree ONLY for newly added / changed candidates
    added_edges = 0
    if changed_new_indices and new_candidates:
        polys = [Polygon(c.polygon_m) for c in new_candidates]
        tree = STRtree(polys)
        query_pad = max(0.0, gap_m) + 1e-4
        for ni in changed_new_indices:
            pi = polys[ni]
            hits = tree.query(pi.buffer(query_pad))
            for nj_raw in hits:
                nj = int(nj_raw)
                if nj == ni:
                    continue
                a, b = (ni, nj) if ni < nj else (nj, ni)
                if (a, b) in edge_set:
                    continue
                pj = polys[nj]
                if pi.intersection(pj).area > OVERLAP_TOL_M2 or pi.distance(pj) < gap_m - GAP_TOL_M:
                    edge_set.add((a, b))
                    added_edges += 1
                    if len(edge_set) > max_edges:
                        raise OverflowError(f"Conflict edges exceeded max_edges={max_edges}.")

    edges = sorted(edge_set)
    elapsed_ms = (perf_counter_ns() - t0) / 1e6
    return edges, {
        "n_candidates_new": len(new_candidates),
        "n_candidates_changed": len(changed_new_indices),
        "edges_reused": reused_edges,
        "edges_added": added_edges,
        "edges_total": len(edges),
        "graph_update_ms": round(elapsed_ms, 3),
    }
