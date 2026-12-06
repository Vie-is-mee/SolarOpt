"""T10 tests: Conservative spatial shadow invalidation, overlapping shadows, tile boundaries, fallback, and local graph."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from app.research.contracts import ObstacleSpec, SceneSnapshot
from app.research.incremental.spatial import (
    build_spatial_shadow_state,
    update_conflict_graph_locally,
    update_spatial_shadow_state,
    update_universe_energies_locally,
)
from app.research.incremental.spatial_benchmark import run_e10_spatial_invalidation_benchmark
from app.research.layout.universe import build_candidate_universe, build_conflict_graph, snapshot_to_legacy_inputs
from app.services.energy import _SERIES, _SERIES_LOCK, shade_series
from app.services.geometry import build_context

pytestmark = pytest.mark.research


def _load_sample_obstacle_snap() -> SceneSnapshot:
    manifest = Path(__file__).resolve().parents[3] / "data" / "research" / "roofsim_v1" / "manifest.jsonl"
    recs = [json.loads(ln) for ln in manifest.read_text(encoding="utf-8").splitlines() if ln.strip()]
    rec = next(r for r in recs if r.get("stratum") == "obstacle_dense")
    return SceneSnapshot.model_validate_json((manifest.parent / rec["geometry_ref"]).read_text(encoding="utf-8"))


def _clean_legacy_mask(snap: SceneSnapshot) -> np.ndarray:
    with _SERIES_LOCK:
        _SERIES.clear()
    cfg, _, obs = snapshot_to_legacy_inputs(snap)
    geom = build_context(cfg, obs, None)
    return shade_series(cfg, obs, geom).mask


def test_overlapping_shadows_removal_and_height_edit_exact_bit_parity():
    """Adversarial overlap test: two adjacent obstacles cast overlapping shadows; deleting/lowering one
    MUST preserve the second obstacle's shadow 100% bit-for-bit identical to clean legacy shade_series."""
    base_snap = _load_sample_obstacle_snap()
    # Place two tall obstacles right next to each other (1.0 m apart) so their shadows overlap heavily
    o_a = ObstacleSpec(
        obstacle_id="overlap_a", label="Tank A", scope="roof",
        footprint_m=[(6.0, 5.0), (7.5, 5.0), (7.5, 6.5), (6.0, 6.5)], height_m=2.8,
    )
    o_b = ObstacleSpec(
        obstacle_id="overlap_b", label="Tank B", scope="roof",
        footprint_m=[(8.2, 5.0), (9.7, 5.0), (9.7, 6.5), (8.2, 6.5)], height_m=2.2,
    )
    snap_ab = base_snap.with_updates(
        revision=2, previous_revision=1,
        geometry=base_snap.geometry.model_copy(update={"obstacles": [o_a, o_b]}),
    )
    state_ab, _ = build_spatial_shadow_state(snap_ab, tile_size_m=2.0)
    assert np.array_equal(state_ab.series.mask, _clean_legacy_mask(snap_ab))

    # Edit 1: Lower Tank A height from 2.8m -> 0.9m while Tank B stays untouched
    o_a_low = o_a.model_copy(update={"height_m": 0.9})
    snap_low = snap_ab.with_updates(
        revision=3, previous_revision=2,
        geometry=snap_ab.geometry.model_copy(update={"obstacles": [o_a_low, o_b]}),
    )
    state_low, st_low, dirty_low = update_spatial_shadow_state(state_ab, snap_low, verify_parity_against_clean=True)
    assert st_low.mode == "PARTIAL_TILE_UPDATE"
    assert st_low.parity_exact_match is True
    assert st_low.obstacles_reused == 1 and st_low.obstacles_reprojected == 1
    assert np.array_equal(state_low.series.mask, _clean_legacy_mask(snap_low))

    # Edit 2: Remove Tank A completely -> Tank B's shadow in the formerly overlapping cells MUST remain intact!
    snap_only_b = snap_ab.with_updates(
        revision=4, previous_revision=2,
        geometry=snap_ab.geometry.model_copy(update={"obstacles": [o_b]}),
    )
    state_b, st_b, _ = update_spatial_shadow_state(state_ab, snap_only_b, verify_parity_against_clean=True)
    assert st_b.mode == "PARTIAL_TILE_UPDATE"
    assert st_b.parity_exact_match is True
    assert np.array_equal(state_b.series.mask, _clean_legacy_mask(snap_only_b))


def test_move_across_tile_boundary_and_conservative_roof_fallback_and_parity_fault_recovery():
    base_snap = _load_sample_obstacle_snap()
    state0, _ = build_spatial_shadow_state(base_snap, tile_size_m=2.0)

    # 1. Move obstacle across tile boundary (+2.3 m)
    obs = list(base_snap.geometry.obstacles)
    moved = obs[0].model_copy(update={"footprint_m": [(x + 2.3, y + 0.5) for x, y in obs[0].footprint_m]})
    snap_moved = base_snap.with_updates(
        revision=2, previous_revision=1,
        geometry=base_snap.geometry.model_copy(update={"obstacles": [moved, *obs[1:]]}),
    )
    state_m, st_m, _ = update_spatial_shadow_state(state0, snap_moved)
    assert st_m.mode == "PARTIAL_TILE_UPDATE"
    assert np.array_equal(state_m.series.mask, _clean_legacy_mask(snap_moved))

    # 2. Metadata edit -> ZERO_DIRTY_REUSE (0 dirty tiles)
    snap_meta = base_snap.with_updates(revision=2, previous_revision=1, project_name="Renamed")
    _, st_meta, dirty_meta = update_spatial_shadow_state(state0, snap_meta)
    assert st_meta.mode == "ZERO_DIRTY_REUSE" and st_meta.dirty_tiles == 0 and dirty_meta == []

    # 3. Roof geometry change -> conservative FULL_REBUILD fallback
    outer_shrunk = [(round(x * 0.95, 4), y) for x, y in base_snap.geometry.outer_rings_m[0]]
    faces_shrunk = [
        f.model_copy(update={"outer_ring_m": [(round(x * 0.95, 4), y) for x, y in f.outer_ring_m]})
        for f in base_snap.geometry.faces
    ]
    snap_roof = base_snap.with_updates(
        revision=2, previous_revision=1,
        geometry=base_snap.geometry.model_copy(update={"outer_rings_m": [outer_shrunk], "faces": faces_shrunk}),
    )
    state_r, st_r, _ = update_spatial_shadow_state(state0, snap_roof)
    assert st_r.mode == "FULL_REBUILD" and st_r.full_rebuild_required is True
    assert np.array_equal(state_r.series.mask, _clean_legacy_mask(snap_roof))

    # 4. Fault injection: corrupt old_state.series.mask in a clean tile -> verify_parity_against_clean catches & falls back!
    state_corrupt, _ = build_spatial_shadow_state(base_snap, tile_size_m=2.0)
    state_corrupt.series.mask[0, 0, 0] = not state_corrupt.series.mask[0, 0, 0]
    o0_tall = obs[0].model_copy(update={"height_m": round(obs[0].height_m + 0.5, 3)})
    snap_h = base_snap.with_updates(
        revision=2, previous_revision=1,
        geometry=base_snap.geometry.model_copy(update={"obstacles": [o0_tall, *obs[1:]]}),
    )
    state_rec, st_rec, _ = update_spatial_shadow_state(state_corrupt, snap_h, verify_parity_against_clean=True)
    # Either (0,0) was inside dirty tiles (healed cleanly -> parity True) OR outside dirty tiles (caught & auto-fallback!)
    assert np.array_equal(state_rec.series.mask, _clean_legacy_mask(snap_h))
    if st_rec.mode == "FALLBACK_PARITY_MISMATCH":
        assert st_rec.parity_exact_match is False and st_rec.full_rebuild_required is True


def test_local_candidate_energy_and_local_conflict_graph_exact_parity():
    base_snap = _load_sample_obstacle_snap()
    base_state, _ = build_spatial_shadow_state(base_snap, tile_size_m=2.0)
    base_univ = build_candidate_universe(base_snap, mode="conflict_graph", top_k_grids=3)

    # Height edit -> local energy update MUST match full energy recompute bit-for-bit!
    obs = list(base_snap.geometry.obstacles)
    snap_h = base_snap.with_updates(
        revision=2, previous_revision=1,
        geometry=base_snap.geometry.model_copy(
            update={"obstacles": [obs[0].model_copy(update={"height_m": obs[0].height_m + 1.0}), *obs[1:]]}
        ),
    )
    new_state, _, dirty = update_spatial_shadow_state(base_state, snap_h)
    u_local, meta = update_universe_energies_locally(base_univ, snap_h, new_state, dirty)
    u_full, _ = update_universe_energies_locally(base_univ, snap_h, new_state, dirty, force_all=True)
    assert meta["n_candidates_recomputed"] <= meta["n_candidates_total"]
    assert [(c.energy_centi_kwh, c.eligible) for c in u_local.candidates] == [
        (c.energy_centi_kwh, c.eligible) for c in u_full.candidates
    ]

    # Footprint change -> local conflict graph edges MUST match full build_conflict_graph exactly!
    snap_rem = base_snap.with_updates(
        revision=3, previous_revision=1,
        geometry=base_snap.geometry.model_copy(update={"obstacles": obs[1:]}),
    )
    u_rem = build_candidate_universe(snap_rem, mode="conflict_graph", top_k_grids=3)
    local_edges, g_meta = update_conflict_graph_locally(
        base_univ.candidates, base_univ.conflict_edges, u_rem.candidates, snap_rem.rules.panel_gap_m,
    )
    ref_edges = build_conflict_graph(u_rem.candidates, snap_rem.rules.panel_gap_m)
    assert local_edges == ref_edges
    assert g_meta["edges_reused"] > 0


def test_e10_spatial_benchmark_smoke(tmp_path: Path):
    manifest = Path(__file__).resolve().parents[3] / "data" / "research" / "roofsim_v1" / "manifest.jsonl"
    summary = run_e10_spatial_invalidation_benchmark(
        manifest, tmp_path / "e10_smoke", splits=("dev",), max_cases=2, repeats=1, warmup=0,
    )
    assert summary["all_parity_exact"] is True
    assert summary["parity_rate"] == 1.0
    assert (tmp_path / "e10_smoke" / "rows.csv").exists()
    assert (tmp_path / "e10_smoke" / "summary.json").exists()
    assert (tmp_path / "e10_smoke" / "run_manifest.json").exists()
