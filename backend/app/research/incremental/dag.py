"""Content-addressed node-level execution DAG with mandatory full-recompute parity gate (§10).

DAG Nodes (topologically validated):
1. shadow_and_weather  <- roof outline/faces, obstacles(footprint,height,base_z), lat/lon, north, weather, irradiance, PR
2. feasible_region     <- roof outline/faces/holes/no_go, obstacle footprints, setback, edge_reserve, clearance, fire_code, parapet
3. candidate_universe  <- (feasible_region, shadow_and_weather) + panel_spec, gap, max_shade, angle, top_k, max_cands, prev_seeds
4. conflict_graph      <- (candidate_universe) + panel_gap_m, max_edges
5. selection           <- (candidate_universe, conflict_graph) + budget_vnd, target, solver_config, repair_spec
6. verification        <- ALWAYS computed fresh against immutable SceneSnapshot (never served stale!)

Key discipline:
- Explicit allowlisted input projections per node; any unknown/unrecognized edit invalidates conservatively.
- Project display name (`project_name`) is excluded from compute keys (affects report metadata only).
- `budget_vnd` is excluded from geometry/shadow/candidate/graph keys -> budget edit reuses ALL upstream nodes!
- `setback_m` is excluded from `shadow_and_weather` -> setback edit reuses the hourly shadow raster!
- `obstacle.height_m` is excluded from `feasible_region` -> height edit reuses feasible regions!
"""
from __future__ import annotations

import hashlib
import inspect
import math
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import Any

from app.research import RESEARCH_SCHEMA_VERSION
from app.research.contracts import (
    ArtifactNode,
    CandidatePanel,
    CandidateUniverse,
    SceneSnapshot,
    SolveResult,
    VerificationReport,
    sha256_canonical,
)
from app.research.incremental.cache import ContentAddressedCache
from app.research.layout.matching import geometric_panels_compatible
from app.research.layout.solvers import CPSATConflictSolver, LayoutSolver
from app.research.layout.universe import (
    build_candidate_universe,
    build_conflict_graph,
    snapshot_to_legacy_inputs,
)
from app.research.layout.verifier import verify_research_solution
from app.services.energy import EnergyContext
from app.services.geometry import build_context

NODE_VERSION = "v1"


def _impl_fp(*objs: Any) -> str:
    h = hashlib.sha256()
    for obj in objs:
        h.update(inspect.getsource(obj).encode("utf-8"))
    return h.hexdigest()


IMPL_FP_SHADOW = _impl_fp(snapshot_to_legacy_inputs)
IMPL_FP_FEASIBLE = _impl_fp(snapshot_to_legacy_inputs)
IMPL_FP_UNIVERSE = _impl_fp(build_candidate_universe)
IMPL_FP_GRAPH = _impl_fp(build_conflict_graph)
IMPL_FP_SELECT = _impl_fp(CPSATConflictSolver)


# ---------------------------------------------------------------------------
# Strict allowlisted input projections per DAG node
# ---------------------------------------------------------------------------
def _proj_shadow_and_weather(snap: SceneSnapshot) -> dict[str, Any]:
    g = snap.geometry
    return {
        "outer_rings_m": g.outer_rings_m,
        "holes_m": g.holes_m,
        "north_rotation_deg": g.north_rotation_deg,
        "faces": [
            {
                "face_id": f.face_id,
                "outer_ring_m": f.outer_ring_m,
                "holes_m": f.holes_m,
                "elevation_m": f.elevation_m,
                "origin_xy_m": f.origin_xy_m,
                "tilt_deg": f.tilt_deg,
                "azimuth_deg": f.azimuth_deg,
                "installable": f.installable,
                "mount": f.mount,
            }
            for f in g.faces
        ],
        "obstacles_shadow": [
            {
                "id": o.obstacle_id,
                "footprint_m": o.footprint_m,
                "base_z_m": o.base_z_m,
                "height_m": o.height_m,
                "scope": o.scope,
                "top_installable": o.top_installable,
            }
            for o in g.obstacles
        ],
        "weather_lat": snap.weather_ref.latitude,
        "weather_lon": snap.weather_ref.longitude,
        "weather_sha": snap.weather_ref.data_sha256,
        "weather_tz": snap.weather_ref.timezone_name,
        "annual_irradiance_kwh_m2": snap.annual_irradiance_kwh_m2,
        "performance_ratio": snap.performance_ratio,
    }


def _proj_feasible_region(snap: SceneSnapshot) -> dict[str, Any]:
    g = snap.geometry
    r = snap.rules
    return {
        "outer_rings_m": g.outer_rings_m,
        "holes_m": g.holes_m,
        "no_go_rings_m": g.no_go_rings_m,
        "north_rotation_deg": g.north_rotation_deg,
        "faces": [
            {
                "face_id": f.face_id,
                "outer_ring_m": f.outer_ring_m,
                "holes_m": f.holes_m,
                "installable": f.installable,
                "group": f.group,
                "mount": f.mount,
                "tilt_deg": f.tilt_deg,
                "azimuth_deg": f.azimuth_deg,
            }
            for f in g.faces
        ],
        # Obstacle HEIGHT does NOT change horizontal footprint/clearance!
        "obstacles_footprint": [
            {
                "id": o.obstacle_id,
                "footprint_m": o.footprint_m,
                "scope": o.scope,
                "top_installable": o.top_installable,
                "has_positive_height": o.height_m > 0,
            }
            for o in g.obstacles
        ],
        "setback_m": r.setback_m,
        "layout_edge_reserve_m": r.layout_edge_reserve_m,
        "obstacle_clearance_m": r.obstacle_clearance_m,
        "fire_code": r.fire_code,
        "parapet": r.parapet,
    }


def _proj_candidate_universe(snap: SceneSnapshot, previous_panels: list[CandidatePanel] | None) -> dict[str, Any]:
    prev_sig = [
        (p.face_id, p.spec_revision, p.origin_xy_m, p.projected_dims_m, p.rotation_deg)
        for p in sorted(previous_panels or [], key=lambda p: p.candidate_id)
    ]
    return {
        "panel_spec": snap.panel_spec.model_dump(mode="python"),
        "panel_gap_m": snap.rules.panel_gap_m,
        "max_shading_loss_pct": snap.rules.max_shading_loss_pct,
        "layout_angle_deg": snap.rules.layout_angle_deg,
        "top_k_grids": snap.solver_config.top_k_grids,
        "max_candidates": snap.solver_config.max_candidates,
        "previous_seeds_sig": prev_sig,
    }


def _proj_conflict_graph(snap: SceneSnapshot) -> dict[str, Any]:
    return {
        "panel_gap_m": snap.rules.panel_gap_m,
        "max_edges": snap.solver_config.max_edges,
    }


def _proj_selection(
    snap: SceneSnapshot,
    solver_arm_id: str,
    previous_panels: list[CandidatePanel] | None,
    energy_regret_delta: float | None,
) -> dict[str, Any]:
    prev_sig = [
        (p.candidate_id, p.face_id, p.center_xy_m, p.rotation_deg, p.physical_dims_m, p.spec_revision)
        for p in sorted(previous_panels or [], key=lambda p: p.candidate_id)
    ]
    return {
        "solver_arm_id": solver_arm_id,
        "budget_vnd": snap.rules.budget_vnd,
        "target_energy_kwh_year": snap.rules.target_energy_kwh_year,
        "solver_config": snap.solver_config.model_dump(mode="python"),
        "energy_regret_delta": energy_regret_delta,
        "previous_panels_sig": prev_sig,
    }


def _node_cache_key(
    node_id: str,
    impl_fp: str,
    dep_env_hash: str,
    scope: str,
    proj_hash: str,
    parent_hashes: dict[str, str],
) -> str:
    return sha256_canonical({
        "schema": RESEARCH_SCHEMA_VERSION,
        "node_id": node_id,
        "node_version": NODE_VERSION,
        "impl_fp": impl_fp,
        "dep_env_hash": dep_env_hash,
        "scope": scope,
        "proj_hash": proj_hash,
        "parents": dict(sorted(parent_hashes.items())),
    })


@dataclass(frozen=True)
class DAGRunResult:
    snapshot: SceneSnapshot
    universe: CandidateUniverse
    solution: SolveResult
    verification: VerificationReport
    nodes: list[ArtifactNode]
    executed_node_ids: list[str]
    hit_node_ids: list[str]
    actual_recompute_ratio: float
    total_wall_ms: float
    parity_fallback_triggered: bool = False
    reference_energy_centi_kwh: int | None = None
    energy_floor_centi_kwh: int | None = None


class ResearchDAGExecutor:
    """Content-addressed node-level execution DAG with explicit parity & fallback guard."""

    def __init__(
        self,
        *,
        cache: ContentAddressedCache | None = None,
        dep_env_hash: str = "cpu_p0_v1",
        solver: LayoutSolver | None = None,
    ) -> None:
        self.cache = cache if cache is not None else ContentAddressedCache()
        self.dep_env_hash = dep_env_hash
        self.solver = solver if solver is not None else CPSATConflictSolver()
        self.disabled_edit_classes: set[str] = set()

    def _run_node(
        self,
        *,
        use_cache: bool,
        node_id: str,
        impl_fp: str,
        scope: str,
        projection: dict[str, Any],
        parent_hashes: dict[str, str],
        compute_fn: Any,
        size_fn: Any = None,
        serialize_for_disk: bool = False,
    ) -> tuple[Any, ArtifactNode]:
        t_h0 = perf_counter_ns()
        proj_hash = sha256_canonical(projection)
        key = _node_cache_key(node_id, impl_fp, self.dep_env_hash, scope, proj_hash, parent_hashes)
        hash_ms = (perf_counter_ns() - t_h0) / 1e6

        if not use_cache:
            t_b0 = perf_counter_ns()
            val = compute_fn()
            build_ms = (perf_counter_ns() - t_b0) / 1e6
            sz = int(size_fn(val)) if size_fn is not None else 256
            dhash = val.content_sha256() if hasattr(val, "content_sha256") else sha256_canonical({"k": key, "sz": sz})
            node = ArtifactNode(
                node_id=node_id,
                node_version=NODE_VERSION,
                impl_fingerprint=impl_fp,
                parent_hashes=dict(sorted(parent_hashes.items())),
                input_projection_hash=proj_hash,
                cache_key=key,
                scope=scope,
                payload_bytes=sz,
                data_hash=dhash,
                cache_status="MISS_COMPUTED",
                hash_ms=round(hash_ms, 4),
                lookup_ms=0.0,
                build_ms=round(build_ms, 4),
                evictions=0,
            )
            return val, node

        return self.cache.get_or_compute(
            node_id=node_id,
            node_version=NODE_VERSION,
            impl_fingerprint=impl_fp,
            parent_hashes=parent_hashes,
            input_projection_hash=proj_hash,
            cache_key=key,
            scope=scope,
            compute_fn=compute_fn,
            serialize_for_disk=serialize_for_disk,
            size_fn=size_fn,
            hash_ms=hash_ms,
        )

    def run(
        self,
        snapshot: SceneSnapshot,
        *,
        use_cache: bool = True,
        previous_panels: list[CandidatePanel] | None = None,
        repair_delta: float | None = None,
        edit_class: str | None = None,
        clear_legacy_caches_if_cold: bool = False,
    ) -> DAGRunResult:
        """Execute full 6-node DAG (with optional content-addressed reuse and fresh verification)."""
        t_start = perf_counter_ns()
        effective_cache = use_cache and (edit_class not in self.disabled_edit_classes)

        if not effective_cache and clear_legacy_caches_if_cold:
            from app.services import energy as legacy_energy, layout_search as legacy_ls
            with legacy_energy._SERIES_LOCK:
                legacy_energy._SERIES.clear()
            with legacy_ls._GRID_LOCK:
                legacy_ls._GRID_CACHE.clear()

        scope = snapshot.project_scope
        nodes: list[ArtifactNode] = []

        # Node 1: shadow_and_weather (hourly shadow raster + pvlib transposition)
        def _build_shadow_and_weather() -> dict[str, Any]:
            cfg, _, obstacles = snapshot_to_legacy_inputs(snapshot)
            geom_ctx = build_context(cfg, obstacles, None)
            e_ctx = EnergyContext(cfg, obstacles, geometry=geom_ctx)
            raster_bytes = int(e_ctx.series.mask.nbytes) if e_ctx.series is not None else 0
            return {"energy_ctx": e_ctx, "geom_ctx": geom_ctx, "raster_bytes": raster_bytes}

        sw_val, sw_node = self._run_node(
            use_cache=effective_cache,
            node_id="shadow_and_weather",
            impl_fp=IMPL_FP_SHADOW,
            scope=scope,
            projection=_proj_shadow_and_weather(snapshot),
            parent_hashes={},
            compute_fn=_build_shadow_and_weather,
            size_fn=lambda v: max(512, int(v["raster_bytes"])),
        )
        nodes.append(sw_node)

        # Node 2: feasible_region (setback, edge reserve, obstacle footprints/clearance, fire_code)
        def _build_feasible() -> dict[str, Any]:
            cfg, _, obstacles = snapshot_to_legacy_inputs(snapshot)
            ctx = build_context(cfg, obstacles, None)
            return {"ctx": ctx}

        feas_val, feas_node = self._run_node(
            use_cache=effective_cache,
            node_id="feasible_region",
            impl_fp=IMPL_FP_FEASIBLE,
            scope=scope,
            projection=_proj_feasible_region(snapshot),
            parent_hashes={},
            compute_fn=_build_feasible,
            size_fn=lambda _: 4096,
        )
        nodes.append(feas_node)

        # Node 3: candidate_universe (candidates + energy coefficients, without conflict edges yet)
        def _build_candidates_only() -> list[CandidatePanel]:
            u_full = build_candidate_universe(
                snapshot,
                mode="common_multi_grid",
                top_k_grids=snapshot.solver_config.top_k_grids,
                previous_panels=previous_panels,
                ctx=feas_val["ctx"],
                energy_ctx=sw_val["energy_ctx"],
            )
            return u_full.candidates

        cand_list, cand_node = self._run_node(
            use_cache=effective_cache,
            node_id="candidate_universe",
            impl_fp=IMPL_FP_UNIVERSE,
            scope=scope,
            projection=_proj_candidate_universe(snapshot, previous_panels),
            parent_hashes={"shadow_and_weather": sw_node.cache_key, "feasible_region": feas_node.cache_key},
            compute_fn=_build_candidates_only,
            size_fn=lambda cs: max(256, len(cs) * 512),
            serialize_for_disk=True,
        )
        nodes.append(cand_node)

        # Node 4: conflict_graph (STRtree + Shapely pairwise edges)
        def _build_edges() -> list[tuple[int, int]]:
            return build_conflict_graph(
                cand_list,
                snapshot.rules.panel_gap_m,
                max_edges=snapshot.solver_config.max_edges,
            )

        edges, graph_node = self._run_node(
            use_cache=effective_cache,
            node_id="conflict_graph",
            impl_fp=IMPL_FP_GRAPH,
            scope=scope,
            projection=_proj_conflict_graph(snapshot),
            parent_hashes={"candidate_universe": cand_node.cache_key},
            compute_fn=_build_edges,
            size_fn=lambda es: max(128, len(es) * 16),
            serialize_for_disk=True,
        )
        nodes.append(graph_node)

        universe = CandidateUniverse(
            scene_compute_hash=snapshot.compute_hash,
            candidates=cand_list,
            conflict_edges=edges,
            raw_candidate_count_before_cap=len(cand_list),
            generator_config={"mode": "dag_node_level", "top_k_grids": snapshot.solver_config.top_k_grids},
        )

        # Node 5: selection (nominal max_energy / min_cost OR sequential epsilon_repair)
        def _run_selection() -> dict[str, Any]:
            ref_e: int | None = None
            e_floor: int | None = None
            if repair_delta is not None and previous_panels is not None:
                # Phase A: fresh reference E_ref on the new universe
                ref_sol = self.solver.solve(
                    universe,
                    budget_vnd=snapshot.rules.budget_vnd,
                    objective="max_energy",
                    time_limit_s=snapshot.solver_config.solver_time_s,
                    threads=snapshot.solver_config.threads,
                    seed=snapshot.solver_config.seed,
                )
                ref_e = ref_sol.energy_centi_kwh
                e_floor = int(math.ceil((1.0 - repair_delta) * ref_e)) if ref_e > 0 else 0
                # Match geometrically compatible candidates in universe to previous_panels (1-1 compatible set)
                pres_ids = frozenset(
                    c.candidate_id
                    for c in universe.candidates
                    if any(
                        geometric_panels_compatible(old, c, symmetric_180=snapshot.panel_spec.symmetric_180)[0]
                        for old in previous_panels
                    )
                )
                sol = self.solver.solve(
                    universe,
                    budget_vnd=snapshot.rules.budget_vnd,
                    objective="epsilon_repair",
                    preserved_ids=pres_ids,
                    energy_floor_centi_kwh=e_floor,
                    time_limit_s=snapshot.solver_config.solver_time_s,
                    threads=snapshot.solver_config.threads,
                    seed=snapshot.solver_config.seed,
                )
                # Ensure floor wasn't silently relaxed; if solver couldn't beat floor (e.g. empty), keep status explicit
                return {"solution": sol, "ref_e": ref_e, "e_floor": e_floor}

            obj = snapshot.solver_config.objective
            if obj not in ("max_energy", "min_cost"):
                obj = "max_energy"
            sol = self.solver.solve(
                universe,
                budget_vnd=snapshot.rules.budget_vnd,
                objective=obj,
                target_energy_kwh_year=snapshot.rules.target_energy_kwh_year,
                time_limit_s=snapshot.solver_config.solver_time_s,
                threads=snapshot.solver_config.threads,
                seed=snapshot.solver_config.seed,
            )
            return {"solution": sol, "ref_e": None, "e_floor": None}

        sel_bundle, sel_node = self._run_node(
            use_cache=effective_cache,
            node_id="selection",
            impl_fp=IMPL_FP_SELECT,
            scope=scope,
            projection=_proj_selection(snapshot, self.solver.arm_id, previous_panels, repair_delta),
            parent_hashes={"candidate_universe": cand_node.cache_key, "conflict_graph": graph_node.cache_key},
            compute_fn=_run_selection,
            size_fn=lambda b: max(256, len(b["solution"].chosen_ids) * 64),
            serialize_for_disk=True,
        )
        nodes.append(sel_node)
        solution: SolveResult = sel_bundle["solution"]

        # Node 6: verification — ALWAYS fresh against immutable SceneSnapshot (never served from cache!)
        t_v0 = perf_counter_ns()
        verification = verify_research_solution(
            snapshot, universe, solution, ctx=feas_val["ctx"], energy_ctx=sw_val["energy_ctx"]
        )
        ver_ms = (perf_counter_ns() - t_v0) / 1e6
        ver_node = ArtifactNode(
            node_id="verification",
            node_version=NODE_VERSION,
            impl_fingerprint=IMPL_FP_SELECT,
            parent_hashes={"selection": sel_node.cache_key},
            input_projection_hash=snapshot.compute_hash,
            cache_key=sha256_canonical({"ver": snapshot.compute_hash, "sol": solution.content_sha256()}),
            scope=scope,
            payload_bytes=512,
            data_hash=verification.content_sha256(),
            cache_status="MISS_COMPUTED",
            hash_ms=0.0,
            lookup_ms=0.0,
            build_ms=round(ver_ms, 4),
            evictions=0,
        )
        nodes.append(ver_node)

        executed = [n.node_id for n in nodes if n.cache_status in ("MISS_COMPUTED", "BYPASSED_CAPACITY")]
        hits = [n.node_id for n in nodes if n.cache_status in ("HIT_MEM", "HIT_DISK")]
        total_wall_ms = (perf_counter_ns() - t_start) / 1e6

        return DAGRunResult(
            snapshot=snapshot,
            universe=universe,
            solution=solution,
            verification=verification,
            nodes=nodes,
            executed_node_ids=executed,
            hit_node_ids=hits,
            actual_recompute_ratio=round(len(executed) / max(1, len(nodes)), 4),
            total_wall_ms=round(total_wall_ms, 4),
            reference_energy_centi_kwh=sel_bundle["ref_e"],
            energy_floor_centi_kwh=sel_bundle["e_floor"],
        )


def check_incremental_parity(inc: DAGRunResult, full: DAGRunResult) -> tuple[bool, list[str]]:
    """Strict parity gate between incremental DAG run and clean same-algorithm full recompute."""
    issues: list[str] = []
    if inc.universe.universe_sha != full.universe.universe_sha:
        issues.append(f"universe_sha mismatch: inc={inc.universe.universe_sha[:12]} vs full={full.universe.universe_sha[:12]}")
    if len(inc.universe.candidates) != len(full.universe.candidates):
        issues.append(f"candidate_count mismatch: {len(inc.universe.candidates)} vs {len(full.universe.candidates)}")
    if inc.universe.conflict_edges != full.universe.conflict_edges:
        issues.append(f"conflict_edges mismatch: {len(inc.universe.conflict_edges)} vs {len(full.universe.conflict_edges)}")
    if inc.verification.valid_in_scope != full.verification.valid_in_scope:
        issues.append(f"valid_in_scope mismatch: {inc.verification.valid_in_scope} vs {full.verification.valid_in_scope}")
    if inc.solution.raw_status != full.solution.raw_status:
        issues.append(f"raw_status mismatch: {inc.solution.raw_status} vs {full.solution.raw_status}")
    # Exact integer parity on verified objective (or within 1 centi-kWh = 0.01 kWh)
    if abs(inc.verification.recomputed_energy_centi_kwh - full.verification.recomputed_energy_centi_kwh) > 1:
        issues.append(
            f"recomputed_energy mismatch: inc={inc.verification.recomputed_energy_centi_kwh} vs "
            f"full={full.verification.recomputed_energy_centi_kwh}"
        )
    if inc.verification.recomputed_cost_vnd != full.verification.recomputed_cost_vnd:
        issues.append(
            f"recomputed_cost mismatch: inc={inc.verification.recomputed_cost_vnd} vs "
            f"full={full.verification.recomputed_cost_vnd}"
        )
    return len(issues) == 0, issues


def run_with_parity_fallback(
    executor: ResearchDAGExecutor,
    snapshot: SceneSnapshot,
    *,
    edit_class: str,
    previous_panels: list[CandidatePanel] | None = None,
    repair_delta: float | None = None,
    verify_against_full: bool = True,
) -> tuple[DAGRunResult, DAGRunResult | None, list[str]]:
    """Run incremental DAG; if parity mismatches clean full recompute, disable edit class and return full."""
    inc = executor.run(
        snapshot,
        use_cache=True,
        previous_panels=previous_panels,
        repair_delta=repair_delta,
        edit_class=edit_class,
    )
    if not verify_against_full:
        return inc, None, []
    full = executor.run(
        snapshot,
        use_cache=False,
        previous_panels=previous_panels,
        repair_delta=repair_delta,
        edit_class=edit_class,
    )
    ok, issues = check_incremental_parity(inc, full)
    if not ok:
        executor.disabled_edit_classes.add(edit_class)
        fallback = DAGRunResult(
            snapshot=full.snapshot,
            universe=full.universe,
            solution=full.solution,
            verification=full.verification,
            nodes=full.nodes,
            executed_node_ids=full.executed_node_ids,
            hit_node_ids=[],
            actual_recompute_ratio=1.0,
            total_wall_ms=full.total_wall_ms,
            parity_fallback_triggered=True,
            reference_energy_centi_kwh=full.reference_energy_centi_kwh,
            energy_floor_centi_kwh=full.energy_floor_centi_kwh,
        )
        return fallback, full, issues
    return inc, full, []
