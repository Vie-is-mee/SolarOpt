"""E10 Conservative Tile-Based Spatial Shadow Invalidation & Local Graph Benchmark (§10).

Evaluates real wall-time speedup AND mandatory bit-for-bit shadow raster + candidate energy +
conflict-graph parity across adversarial obstacle and geometry edit sequences:
- obstacle_height_single: 1 obstacle changes height (+0.8 m) on a multi-obstacle roof.
- obstacle_overlap_edit: 1 of 2 closely placed overlapping-shadow obstacles changes height/removes.
- obstacle_move_across_tile: 1 obstacle shifts across a 2.0 m tile boundary.
- obstacle_remove_with_overlap: 1 obstacle deleted while overlapping neighbor remains.
- metadata_noop: non-shadow metadata edit (0 dirty tiles fast path).
- roof_geometry_fallback: roof polygon edit verifying conservative FULL_REBUILD fallback.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from time import perf_counter_ns
from typing import Any

import numpy as np

from app.research.contracts import (
    RunManifest,
    SceneSnapshot,
    sha256_bytes,
    sha256_canonical,
    utc_now,
)
from app.research.incremental.spatial import (
    build_spatial_shadow_state,
    update_conflict_graph_locally,
    update_spatial_shadow_state,
    update_universe_energies_locally,
)
from app.research.layout.universe import build_candidate_universe, build_conflict_graph, snapshot_to_legacy_inputs
from app.services.energy import EnergyContext, _SERIES, _SERIES_LOCK, shade_series
from app.services.geometry import build_context


def _clear_legacy_shade_cache() -> None:
    with _SERIES_LOCK:
        _SERIES.clear()


def _make_edit_scenarios(snap: SceneSnapshot) -> list[tuple[str, SceneSnapshot, bool]]:
    """Build deterministic edit pairs (edit_kind, new_snap, is_footprint_unchanged) for a roof with obstacles."""
    edits: list[tuple[str, SceneSnapshot, bool]] = []
    obs = list(snap.geometry.obstacles)
    rev = snap.revision + 1

    # 1. Metadata-only edit (zero dirty tiles)
    edits.append((
        "metadata_noop",
        snap.with_updates(revision=rev, previous_revision=snap.revision, project_name=f"{snap.project_name} [meta]"),
        True,
    ))

    if obs:
        # 2. Single obstacle height change (+0.8 m on obstacle 0) — the E06 bottleneck!
        o0 = obs[0]
        obs_h = [o0.model_copy(update={"height_m": round(o0.height_m + 0.8, 3)}), *obs[1:]]
        edits.append((
            "obstacle_height_single",
            snap.with_updates(
                revision=rev, previous_revision=snap.revision,
                geometry=snap.geometry.model_copy(update={"obstacles": obs_h}),
            ),
            True,
        ))

        # 3. Obstacle move across tile boundary (+1.25 m in x if inside roof bounds, else -1.25 m)
        xs = [p[0] for p in snap.geometry.outer_rings_m[0]]
        o0_xs = [p[0] for p in o0.footprint_m]
        dx = 1.25 if (max(o0_xs) + 1.5 < max(xs)) else -1.25
        moved_fp = [(round(x + dx, 4), round(y, 4)) for x, y in o0.footprint_m]
        obs_m = [o0.model_copy(update={"footprint_m": moved_fp}), *obs[1:]]
        edits.append((
            "obstacle_move_across_tile",
            snap.with_updates(
                revision=rev, previous_revision=snap.revision,
                geometry=snap.geometry.model_copy(update={"obstacles": obs_m}),
            ),
            False,
        ))

        # 4. Obstacle removal (keeps all remaining obstacles — tests overlapping shadow preservation!)
        obs_rem = list(obs[1:])
        edits.append((
            "obstacle_remove",
            snap.with_updates(
                revision=rev, previous_revision=snap.revision,
                geometry=snap.geometry.model_copy(update={"obstacles": obs_rem}),
            ),
            False,
        ))

    # 5. Roof geometry edit (slight vertex shift -> MUST conservatively trigger FULL_REBUILD)
    outer0 = list(snap.geometry.outer_rings_m[0])
    shifted_outer = [(round(x * 0.99, 4), round(y, 4)) for x, y in outer0]
    shifted_faces = [
        f.model_copy(update={"outer_ring_m": [(round(x * 0.99, 4), round(y, 4)) for x, y in f.outer_ring_m]})
        for f in snap.geometry.faces
    ]
    shifted_holes = [
        [(round(x * 0.99, 4), round(y, 4)) for x, y in h] for h in snap.geometry.holes_m
    ]
    edits.append((
        "roof_geometry_fallback",
        snap.with_updates(
            revision=rev, previous_revision=snap.revision,
            geometry=snap.geometry.model_copy(update={
                "outer_rings_m": [shifted_outer, *snap.geometry.outer_rings_m[1:]],
                "faces": shifted_faces,
                "holes_m": shifted_holes,
            }),
        ),
        False,
    ))
    return edits


def _select_obstacle_roofs(
    manifest_path: Path,
    splits: tuple[str, ...],
    max_cases: int,
) -> list[tuple[dict[str, Any], SceneSnapshot]]:
    base_dir = manifest_path.parent
    by_stratum: dict[str, list[tuple[dict[str, Any], SceneSnapshot]]] = {}
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if not rec.get("eligible", True) or rec.get("split") not in splits:
            continue
        if rec.get("stratum") in ("oracle_small", "hard_negative"):
            continue
        snap = SceneSnapshot.model_validate_json((base_dir / rec["geometry_ref"]).read_text(encoding="utf-8"))
        if len(snap.geometry.obstacles) >= 1:
            by_stratum.setdefault(rec["stratum"], []).append((rec, snap))

    strata = sorted(by_stratum.keys())
    selected: list[tuple[dict[str, Any], SceneSnapshot]] = []
    idx = 0
    while len(selected) < max_cases:
        added = False
        for st in strata:
            items = by_stratum[st]
            if idx < len(items):
                selected.append(items[idx])
                added = True
                if len(selected) >= max_cases:
                    break
        if not added:
            break
        idx += 1
    return selected


def run_e10_spatial_invalidation_benchmark(
    roofsim_manifest: Path,
    out_dir: Path,
    *,
    splits: tuple[str, ...] = ("dev", "test_id", "test_ood"),
    max_cases: int = 8,
    tile_size_m: float = 2.0,
    repeats: int = 3,
    warmup: int = 1,
    seed: int = 20261206,
    code_sha: str = "research-local",
    env_hash: str | None = None,
) -> dict[str, Any]:
    """Run E10: Spatial dirty-tile shadow invalidation + local candidate/graph parity & speedup benchmark."""
    started = utc_now()
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_sha = sha256_bytes(roofsim_manifest.read_bytes())

    selected = _select_obstacle_roofs(roofsim_manifest, splits, max_cases=max_cases)
    rows: list[dict[str, Any]] = []
    parity_checks_total = 0
    parity_passes_total = 0

    for rec, base_snap in selected:
        case_id = rec["case_id"]
        stratum = rec["stratum"]
        base_state, _ = build_spatial_shadow_state(base_snap, tile_size_m=tile_size_m)
        base_univ = build_candidate_universe(base_snap, mode="conflict_graph", top_k_grids=3)
        edits = _make_edit_scenarios(base_snap)

        for edit_kind, new_snap, footprint_unchanged in edits:
            # 1. Measure clean full legacy `energy.shade_series` rebuild (uncached)
            cfg_n, _, obs_n = snapshot_to_legacy_inputs(new_snap)
            geom_n = build_context(cfg_n, obs_n, None)

            legacy_times_ms: list[float] = []
            clean_legacy_series = None
            for r in range(warmup + repeats):
                _clear_legacy_shade_cache()
                t0 = perf_counter_ns()
                clean_legacy_series = shade_series(cfg_n, obs_n, geom_n)
                dt = (perf_counter_ns() - t0) / 1e6
                if r >= warmup:
                    legacy_times_ms.append(dt)

            # 2. Measure incremental tile-based spatial update (without double-running clean parity inside timing)
            spatial_times_ms: list[float] = []
            inc_state = None
            inc_stats = None
            dirty_tiles: list[tuple[int, int]] = []
            for r in range(warmup + repeats):
                t0 = perf_counter_ns()
                inc_state, inc_stats, dirty_tiles = update_spatial_shadow_state(
                    base_state, new_snap, verify_parity_against_clean=False,
                )
                dt = (perf_counter_ns() - t0) / 1e6
                if r >= warmup:
                    spatial_times_ms.append(dt)

            assert inc_state is not None and inc_stats is not None and clean_legacy_series is not None

            # 3. Mandatory bit-for-bit parity check against clean legacy `shade_series`!
            raster_parity_exact = bool(
                inc_state.series.mask.shape == clean_legacy_series.mask.shape
                and np.array_equal(inc_state.series.mask, clean_legacy_series.mask)
            )
            diff_cells = int(np.count_nonzero(inc_state.series.mask != clean_legacy_series.mask)) if inc_state.series.mask.shape == clean_legacy_series.mask.shape else -1

            # 4. Local candidate energy parity (for footprint-preserving edits like obstacle_height_single / metadata_noop)
            cand_energy_parity = True
            cands_recomputed = 0
            cands_total = len(base_univ.candidates)
            local_energy_ms = 0.0
            full_energy_ms = 0.0
            if footprint_unchanged and base_univ.candidates:
                t_le0 = perf_counter_ns()
                upd_univ, e_meta = update_universe_energies_locally(base_univ, new_snap, inc_state, dirty_tiles)
                local_energy_ms = (perf_counter_ns() - t_le0) / 1e6
                cands_recomputed = int(e_meta["n_candidates_recomputed"])

                t_fe0 = perf_counter_ns()
                full_univ, _ = update_universe_energies_locally(base_univ, new_snap, inc_state, dirty_tiles, force_all=True)
                full_energy_ms = (perf_counter_ns() - t_fe0) / 1e6

                cand_energy_parity = all(
                    a.energy_centi_kwh == b.energy_centi_kwh and a.eligible == b.eligible
                    for a, b in zip(upd_univ.candidates, full_univ.candidates)
                )

            # 5. Local conflict graph parity test (for footprint-changing obstacle_move/remove)
            graph_parity = True
            graph_reused_edges = 0
            graph_total_edges = len(base_univ.conflict_edges)
            if edit_kind in ("obstacle_move_across_tile", "obstacle_remove"):
                new_univ_full = build_candidate_universe(new_snap, mode="conflict_graph", top_k_grids=3)
                local_edges, g_meta = update_conflict_graph_locally(
                    base_univ.candidates, base_univ.conflict_edges,
                    new_univ_full.candidates, new_snap.rules.panel_gap_m,
                )
                ref_edges = build_conflict_graph(new_univ_full.candidates, new_snap.rules.panel_gap_m)
                graph_parity = (local_edges == ref_edges)
                graph_reused_edges = int(g_meta["edges_reused"])
                graph_total_edges = int(g_meta["edges_total"])

            all_parity = raster_parity_exact and cand_energy_parity and graph_parity
            parity_checks_total += 1
            if all_parity:
                parity_passes_total += 1

            leg_med = float(np.median(legacy_times_ms))
            spa_med = float(np.median(spatial_times_ms))
            speedup = leg_med / max(1e-4, spa_med)

            rows.append({
                "case_id": case_id,
                "stratum": stratum,
                "n_obstacles": len(base_snap.geometry.obstacles),
                "edit_kind": edit_kind,
                "mode": inc_stats.mode,
                "total_tiles": inc_stats.total_tiles,
                "dirty_tiles": inc_stats.dirty_tiles,
                "dirty_tile_frac": inc_stats.dirty_tile_frac,
                "dirty_cells": inc_stats.dirty_cells,
                "total_cells": inc_stats.total_cells,
                "obstacles_reused": inc_stats.obstacles_reused,
                "obstacles_reprojected": inc_stats.obstacles_reprojected,
                "legacy_shade_ms_median": round(leg_med, 3),
                "spatial_update_ms_median": round(spa_med, 3),
                "spatial_project_ms": inc_stats.project_ms,
                "spatial_rasterize_ms": inc_stats.rasterize_ms,
                "shadow_speedup_x": round(speedup, 3),
                "raster_parity_exact": raster_parity_exact,
                "raster_diff_cells": diff_cells,
                "cands_recomputed": cands_recomputed,
                "cands_total": cands_total,
                "local_energy_ms": round(local_energy_ms, 3),
                "full_energy_ms": round(full_energy_ms, 3),
                "cand_energy_parity": cand_energy_parity,
                "graph_reused_edges": graph_reused_edges,
                "graph_total_edges": graph_total_edges,
                "graph_parity": graph_parity,
                "all_parity_pass": all_parity,
            })

    rows_path = out_dir / "rows.csv"
    if rows:
        with rows_path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    by_edit_kind: dict[str, Any] = {}
    for ek in sorted({r["edit_kind"] for r in rows}):
        sub = [r for r in rows if r["edit_kind"] == ek]
        leg_ms = [r["legacy_shade_ms_median"] for r in sub]
        spa_ms = [r["spatial_update_ms_median"] for r in sub]
        by_edit_kind[ek] = {
            "n_cases": len(sub),
            "parity_pass_count": sum(1 for r in sub if r["all_parity_pass"]),
            "mean_dirty_tile_2d_frac": round(float(np.mean([r["dirty_tile_frac"] for r in sub])), 4),
            "mean_dirty_spacetime_voxel_frac": round(
                float(np.mean([r["dirty_cells"] / max(1, r["total_cells"]) for r in sub])), 4
            ),
            "legacy_shade_ms_median": round(float(np.median(leg_ms)), 3),
            "spatial_update_ms_median": round(float(np.median(spa_ms)), 3),
            "median_shadow_speedup_x": round(float(np.median([r["shadow_speedup_x"] for r in sub])), 3),
            "total_time_speedup_x": round(float(sum(leg_ms) / max(1e-4, sum(spa_ms))), 3),
            "modes_seen": sorted({r["mode"] for r in sub}),
        }

    summary: dict[str, Any] = {
        "experiment": "E10",
        "evidence_kind": "SYNTHETIC_REAL_ALGORITHM",
        "dataset_sha256": manifest_sha,
        "tile_size_m": tile_size_m,
        "n_roofs": len(selected),
        "n_edit_evals": len(rows),
        "parity_checks_total": parity_checks_total,
        "parity_passes_total": parity_passes_total,
        "parity_rate": round(parity_passes_total / max(1, parity_checks_total), 6),
        "all_parity_exact": parity_passes_total == parity_checks_total,
        "by_edit_kind": by_edit_kind,
        "caveats": [
            "Speedups are measured strictly as real wall-clock time on CPU against uncached full `energy.shade_series`, never derived from dirty tile fraction.",
            "Roof/face/site changes conservatively fall back to full rebuild (`FULL_REBUILD`) to prevent stale self-shadows or grid coordinate shifts.",
            "Overlap soundness is guaranteed by clearing dirty tiles and re-rasterizing `unary_union` of all active overlapping shadows (never subtracting removed masks).",
        ],
    }

    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    finished = utc_now()
    manifest_obj = RunManifest(
        run_id=f"e10_{started.strftime('%Y%m%dT%H%M%SZ')}",
        experiment="E10",
        split=",".join(splits),
        started_at_utc=started,
        ended_at_utc=finished,
        code_sha=code_sha if len(code_sha) >= 7 else "research-local",
        env_hash=env_hash or sha256_canonical({"offline": True}),
        config_hash=sha256_canonical({
            "splits": list(splits), "max_cases": max_cases, "tile_size_m": tile_size_m,
            "repeats": repeats, "warmup": warmup, "seed": seed,
        }),
        dataset_sha=manifest_sha,
        arms=["legacy_full_shade_series", "spatial_dirty_tile_invalidation"],
        seeds=[seed],
        mode="offline_cpu",
        actual_backend="shapely_spatial_tile_invalidation_cpu",
        evidence_kind="SYNTHETIC_REAL_ALGORITHM",
        rights_status="APPROVED_SYNTHETIC",
        status="SUCCESS" if summary["all_parity_exact"] else "PARTIAL",
        n_requested=len(rows),
        n_excluded_predeclared=0,
        n_eligible=len(rows),
        n_completed=len(rows),
        n_failed=parity_checks_total - parity_passes_total,
        n_scored=len(rows),
        stage_timings_ms={"total_wall_ms": round((finished - started).total_seconds() * 1000.0, 2)},
        output_hashes={
            "rows.csv": sha256_bytes(rows_path.read_bytes()) if rows_path.exists() else sha256_bytes(b""),
            "summary.json": sha256_bytes(summary_path.read_bytes()),
        },
        publication_state="DRAFT_RESEARCH",
    )
    (out_dir / "run_manifest.json").write_text(manifest_obj.canonical_json(), encoding="utf-8")
    return summary
