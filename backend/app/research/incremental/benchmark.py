"""E06 (incremental DAG cache parity & wall-time vs warm/cold legacy) and E07 (minimal repair trade-off) runners."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from time import perf_counter_ns
from typing import Any

import numpy as np

from app.research.contracts import (
    EditEvent,
    RunManifest,
    SceneSnapshot,
    canonical_json,
    sha256_bytes,
    sha256_canonical,
    utc_now,
)
from app.research.incremental.cache import ContentAddressedCache
from app.research.incremental.dag import (
    ResearchDAGExecutor,
    check_incremental_parity,
)
from app.research.incremental.repair import apply_edit_event, evaluate_minimal_repair
from app.research.layout.benchmark import PeakRSSSampler
from app.research.layout.solvers import CPSATConflictSolver
from app.research.layout.universe import snapshot_to_legacy_inputs
from app.research.registry import load_manifest_jsonl, safe_resolve_under
from app.schemas import DesignRequest, VerifyRequest
from app.services import energy as legacy_energy, layout_search as legacy_ls
from app.services.optimizer import generate_design
from app.services.verifier import verify_design


def _write_csv_atomic(path: Path, rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)
    return sha256_bytes(path.read_bytes())


def _clear_legacy_caches() -> None:
    with legacy_energy._SERIES_LOCK:
        legacy_energy._SERIES.clear()
    with legacy_ls._GRID_LOCK:
        legacy_ls._GRID_CACHE.clear()


def _run_legacy_once(snap: SceneSnapshot) -> tuple[float, int, float, bool]:
    """Run production generate_design + verify_design verbatim and return (ms, panels, energy, valid)."""
    cfg, spec, obstacles = snapshot_to_legacy_inputs(snap)
    t0 = perf_counter_ns()
    design = generate_design(DesignRequest(config=cfg, panel=spec, obstacles=obstacles, objective="max_energy"))
    ver = verify_design(VerifyRequest(config=cfg, panel=spec, obstacles=obstacles, design=design))
    elapsed_ms = (perf_counter_ns() - t0) / 1e6
    return elapsed_ms, design.metrics.panel_count, design.metrics.annual_energy_kwh, ver.valid


def build_edit_for_class(snap: SceneSnapshot, edit_class: str) -> EditEvent | None:
    """Construct a deterministic EditEvent for the requested edit_class (or None if inapplicable)."""
    if edit_class == "metadata_only":
        return EditEvent(
            edit_id=f"{snap.project_scope}_meta",
            base_revision=snap.revision,
            base_compute_hash=snap.compute_hash,
            field_path="project_name",
            old_value_hash=sha256_canonical(snap.project_name),
            new_value=snap.project_name + " (Renamed)",
            reason="Metadata-only display rename",
        )
    if edit_class == "budget_change":
        new_budget = max(snap.panel_spec.price_vnd * 2, int(round(snap.rules.budget_vnd * 0.72)))
        if new_budget == snap.rules.budget_vnd:
            new_budget = snap.rules.budget_vnd + snap.panel_spec.price_vnd * 2
        return EditEvent(
            edit_id=f"{snap.project_scope}_budget",
            base_revision=snap.revision,
            base_compute_hash=snap.compute_hash,
            field_path="rules.budget_vnd",
            old_value_hash=sha256_canonical(snap.rules.budget_vnd),
            new_value=new_budget,
            reason="Budget adjustment (-28%)",
        )
    if edit_class == "setback_change":
        new_setback = round(snap.rules.setback_m + 0.25, 3)
        return EditEvent(
            edit_id=f"{snap.project_scope}_setback",
            base_revision=snap.revision,
            base_compute_hash=snap.compute_hash,
            field_path="rules.setback_m",
            old_value_hash=sha256_canonical(snap.rules.setback_m),
            new_value=new_setback,
            reason="Setback increased +0.25 m",
        )
    if edit_class == "obstacle_height":
        if not snap.geometry.obstacles:
            return None
        obs0 = snap.geometry.obstacles[0]
        new_h = round(obs0.height_m + 1.2, 3)
        return EditEvent(
            edit_id=f"{snap.project_scope}_obs_h",
            base_revision=snap.revision,
            base_compute_hash=snap.compute_hash,
            field_path="obstacles.0.height_m",
            old_value_hash=sha256_canonical(obs0.height_m),
            new_value=new_h,
            reason="Obstacle height increased +1.2 m",
        )
    if edit_class == "roof_geometry":
        return EditEvent(
            edit_id=f"{snap.project_scope}_geom",
            base_revision=snap.revision,
            base_compute_hash=snap.compute_hash,
            field_path="geometry.scale_outer_xy",
            old_value_hash=sha256_canonical(snap.geometry.outer_rings_m),
            new_value=0.96,
            reason="Roof boundary shrunk 4% about centroid",
        )
    raise ValueError(f"Unknown edit_class: {edit_class}")


def _select_benchmark_snapshots(
    manifest_path: Path,
    splits: tuple[str, ...],
    max_cases: int,
) -> tuple[list[tuple[Any, SceneSnapshot]], str]:
    """Select stratified feasible families across all geometry strata and splits (deterministic)."""
    records, dataset_sha = load_manifest_jsonl(manifest_path)
    data_root = manifest_path.parent
    d1_recs = [
        r for r in records
        if r.dataset_id == "D1_RoofSimBench" and r.eligible and r.split in splits
        and r.stratum != "edge_budget_infeasible"
    ]
    by_stratum: dict[str, list[tuple[Any, SceneSnapshot]]] = {}
    for rec in d1_recs:
        snap = SceneSnapshot.model_validate(
            json.loads(safe_resolve_under(data_root, rec.geometry_ref).read_text(encoding="utf-8"))
        )
        snap = snap.with_updates(
            solver_config=snap.solver_config.model_copy(update={
                "objective": "max_energy", "top_k_grids": 2, "solver_time_s": 1.5, "threads": 1
            }),
        )
        by_stratum.setdefault(rec.stratum, []).append((rec, snap))

    # Round-robin across strata (preferring obstacle-bearing cases first within each stratum for obstacle_height coverage)
    for k in by_stratum:
        by_stratum[k].sort(key=lambda pair: (0 if pair[1].geometry.obstacles else 1, pair[0].split != "test_id", pair[0].case_id))

    selected: list[tuple[Any, SceneSnapshot]] = []
    strata_order = sorted(by_stratum.keys())
    idx = 0
    while len(selected) < max_cases:
        added_any = False
        for st in strata_order:
            bucket = by_stratum[st]
            if idx < len(bucket) and len(selected) < max_cases:
                selected.append(bucket[idx])
                added_any = True
        if not added_any:
            break
        idx += 1
    return selected, dataset_sha


def run_e06_incremental_cache_benchmark(
    manifest_path: Path,
    out_dir: Path,
    *,
    splits: tuple[str, ...] = ("dev", "test_id", "test_ood"),
    max_cases: int = 8,
    edit_classes: tuple[str, ...] = ("metadata_only", "budget_change", "setback_change", "obstacle_height", "roof_geometry"),
    repeats: int = 3,
    warmup: int = 1,
    seed: int = 20261206,
    code_sha: str = "research-local",
    env_hash: str | None = None,
) -> dict[str, Any]:
    """E06: Cold legacy vs Warm legacy vs Same-algorithm Full vs Node-Level Incremental DAG + Parity Gate."""
    started = utc_now()
    out_dir.mkdir(parents=True, exist_ok=True)
    selected, dataset_sha = _select_benchmark_snapshots(manifest_path, splits, max_cases)

    rows: list[dict[str, Any]] = []
    parity_failures: list[str] = []

    with PeakRSSSampler() as rss:
        for rec, snap_v1 in selected:
            for edit_class in edit_classes:
                event = build_edit_for_class(snap_v1, edit_class)
                if event is None:
                    continue
                snap_v2 = apply_edit_event(snap_v1, event)

                # Arm 1: cold_legacy (explicitly clear legacy _SERIES and _GRID_CACHE before rev 2)
                cold_leg_ms = []
                for rep in range(warmup + repeats):
                    _clear_legacy_caches()
                    ms, _, _, _ = _run_legacy_once(snap_v2)
                    if rep >= warmup:
                        cold_leg_ms.append(ms)

                # Arm 2: warm_legacy (keep legacy _SERIES and _GRID_CACHE ENABLED, primed on rev 1!)
                warm_leg_ms = []
                for rep in range(warmup + repeats):
                    _clear_legacy_caches()
                    _run_legacy_once(snap_v1)  # prime legacy caches on rev 1
                    ms, _, _, _ = _run_legacy_once(snap_v2)
                    if rep >= warmup:
                        warm_leg_ms.append(ms)

                # Arm 3: same_algo_full (cold DAG + cleared legacy caches for honest cold same-algo baseline)
                full_ms = []
                full_ref = None
                exec_full = ResearchDAGExecutor(cache=ContentAddressedCache(), solver=CPSATConflictSolver())
                for rep in range(warmup + repeats):
                    res_full = exec_full.run(snap_v2, use_cache=False, clear_legacy_caches_if_cold=True)
                    if rep >= warmup:
                        full_ms.append(res_full.total_wall_ms)
                        full_ref = res_full

                # Arm 4: node_incremental (primed on rev 1, then run rev 2 with content-addressed cache)
                inc_ms = []
                inc_last = None
                for rep in range(warmup + repeats):
                    _clear_legacy_caches()
                    exec_inc = ResearchDAGExecutor(cache=ContentAddressedCache(), solver=CPSATConflictSolver())
                    exec_inc.run(snap_v1, use_cache=True, edit_class=edit_class)  # prime rev 1
                    res_inc = exec_inc.run(snap_v2, use_cache=True, edit_class=edit_class)
                    if rep >= warmup:
                        inc_ms.append(res_inc.total_wall_ms)
                        inc_last = res_inc

                assert full_ref is not None and inc_last is not None
                parity_ok, p_issues = check_incremental_parity(inc_last, full_ref)
                if not parity_ok:
                    parity_failures.append(f"{rec.case_id}:{edit_class} -> {p_issues}")

                med_cold_leg = float(np.median(cold_leg_ms))
                med_warm_leg = float(np.median(warm_leg_ms))
                med_full = float(np.median(full_ms))
                med_inc = float(np.median(inc_ms))

                rows.append({
                    "case_id": rec.case_id,
                    "family_id": rec.family_id,
                    "split": rec.split,
                    "stratum": rec.stratum,
                    "edit_class": edit_class,
                    "parity_ok": parity_ok,
                    "parity_issues": ";".join(p_issues),
                    "valid_in_scope": inc_last.verification.valid_in_scope,
                    "nodes_total": len(inc_last.nodes),
                    "nodes_hit": len(inc_last.hit_node_ids),
                    "nodes_executed": len(inc_last.executed_node_ids),
                    "hit_node_ids": "|".join(inc_last.hit_node_ids),
                    "executed_node_ids": "|".join(inc_last.executed_node_ids),
                    "actual_recompute_ratio": inc_last.actual_recompute_ratio,
                    "cold_legacy_ms_median": round(med_cold_leg, 3),
                    "warm_legacy_ms_median": round(med_warm_leg, 3),
                    "same_algo_full_ms_median": round(med_full, 3),
                    "same_algo_full_ms_p95": round(float(np.percentile(full_ms, 95)), 3),
                    "node_incremental_ms_median": round(med_inc, 3),
                    "node_incremental_ms_p95": round(float(np.percentile(inc_ms, 95)), 3),
                    "speedup_inc_vs_same_full": round(med_full / max(1e-6, med_inc), 3),
                    "speedup_inc_vs_warm_legacy": round(med_warm_leg / max(1e-6, med_inc), 3),
                    "time_saved_vs_same_full_ms": round(med_full - med_inc, 3),
                    "energy_kwh_year": inc_last.verification.recomputed_annual_energy_kwh,
                    "panel_count": inc_last.verification.recomputed_panel_count,
                })

    by_edit: dict[str, Any] = {}
    for ec in edit_classes:
        sub = [r for r in rows if r["edit_class"] == ec]
        if not sub:
            continue
        full_m = [r["same_algo_full_ms_median"] for r in sub]
        inc_m = [r["node_incremental_ms_median"] for r in sub]
        warm_m = [r["warm_legacy_ms_median"] for r in sub]
        cold_m = [r["cold_legacy_ms_median"] for r in sub]
        pair_ratios = [r["speedup_inc_vs_same_full"] for r in sub]
        by_edit[ec] = {
            "n_cases": len(sub),
            "parity_pass_count": sum(1 for r in sub if r["parity_ok"]),
            "all_verified_valid": all(r["valid_in_scope"] for r in sub),
            "mean_nodes_hit": round(float(np.mean([r["nodes_hit"] for r in sub])), 2),
            "mean_actual_recompute_ratio": round(float(np.mean([r["actual_recompute_ratio"] for r in sub])), 4),
            "cold_legacy_ms_median": round(float(np.median(cold_m)), 3),
            "warm_legacy_ms_median": round(float(np.median(warm_m)), 3),
            "same_algo_full_ms_median": round(float(np.median(full_m)), 3),
            "node_incremental_ms_median": round(float(np.median(inc_m)), 3),
            "node_incremental_ms_p95": round(float(np.percentile(inc_m, 95)), 3),
            "ratio_of_medians_full_over_inc": round(float(np.median(full_m)) / max(1e-6, float(np.median(inc_m))), 3),
            "median_of_paired_speedups": round(float(np.median(pair_ratios)), 3),
            "median_abs_saved_ms": round(float(np.median([r["time_saved_vs_same_full_ms"] for r in sub])), 3),
        }

    csv_sha = _write_csv_atomic(out_dir / "rows.csv", rows)
    summary = {
        "experiment": "E06",
        "splits": list(splits),
        "evidence_kind": "SYNTHETIC_REAL_ALGORITHM",
        "dataset_sha256": dataset_sha,
        "n_cases_selected": len(selected),
        "n_edit_evaluations": len(rows),
        "parity_failures": parity_failures,
        "parity_pass_rate": round(sum(1 for r in rows if r["parity_ok"]) / max(1, len(rows)), 6),
        "by_edit_class": by_edit,
        "peak_rss_mib": rss.peak_mib,
        "caveats": [
            "actual_recompute_ratio (node count fraction) is reported separately from measured wall-clock speedup; node ratios are NOT wall-time savings.",
            "warm_legacy preserves existing _GRID_CACHE and _SERIES enabled (never disabled to inflate incremental gains).",
            "verification always runs fresh against the immutable SceneSnapshot.",
        ],
    }
    sum_bytes = (json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    (out_dir / "summary.json").write_bytes(sum_bytes)

    manifest = RunManifest(
        run_id=f"e06_{'_'.join(splits)}_{seed}",
        experiment="E06",
        split=",".join(splits),
        started_at_utc=started,
        ended_at_utc=utc_now(),
        code_sha=code_sha,
        env_hash=env_hash or sha256_canonical({"e06": "runtime"}),
        config_hash=sha256_canonical({"splits": list(splits), "max_cases": max_cases, "repeats": repeats, "seed": seed}),
        dataset_sha=dataset_sha,
        arms=["cold_legacy", "warm_legacy", "same_algo_full", "node_incremental"],
        seeds=[seed],
        actual_backend="dag_content_cache+ortools_cpsat_cpu",
        evidence_kind="SYNTHETIC_REAL_ALGORITHM",
        rights_status="APPROVED_SYNTHETIC",
        status="SUCCESS" if not parity_failures else "FAILED",
        n_requested=len(rows),
        n_excluded_predeclared=0,
        n_eligible=len(rows),
        n_completed=len(rows),
        n_failed=len(parity_failures),
        n_scored=len(rows),
        resource_measurements={"peak_rss_mib": rss.peak_mib, "rss_samples": rss.samples, "threads": 1},
        output_hashes={"summary.json": sha256_bytes(sum_bytes), "rows.csv": csv_sha},
    )
    (out_dir / "run_manifest.json").write_text(canonical_json(manifest.model_dump(mode="python")), encoding="utf-8")
    return summary


def run_e07_minimal_repair_benchmark(
    manifest_path: Path,
    out_dir: Path,
    *,
    splits: tuple[str, ...] = ("dev", "test_id", "test_ood"),
    max_cases: int = 8,
    edit_classes: tuple[str, ...] = ("budget_change", "setback_change", "obstacle_height"),
    deltas: tuple[float, ...] = (0.0, 0.01, 0.03, 0.05),
    seed: int = 20261206,
    code_sha: str = "research-local",
    env_hash: str | None = None,
) -> dict[str, Any]:
    """E07: Retention vs nominal energy regret trade-off (no-preserve vs full & incremental epsilon-repair)."""
    started = utc_now()
    out_dir.mkdir(parents=True, exist_ok=True)
    selected, dataset_sha = _select_benchmark_snapshots(manifest_path, splits, max_cases)

    rows: list[dict[str, Any]] = []
    parity_mismatches: list[str] = []

    with PeakRSSSampler() as rss:
        for rec, snap_v1 in selected:
            # Solve rev 1 to establish the verified prior layout
            base_exec = ResearchDAGExecutor(cache=ContentAddressedCache(), solver=CPSATConflictSolver())
            res_v1 = base_exec.run(snap_v1, use_cache=True)
            by_id_v1 = {c.candidate_id: c for c in res_v1.universe.candidates}
            old_panels = [by_id_v1[cid] for cid in res_v1.solution.chosen_ids if cid in by_id_v1]
            if not old_panels:
                continue

            for edit_class in edit_classes:
                event = build_edit_for_class(snap_v1, edit_class)
                if event is None:
                    continue
                snap_v2 = apply_edit_event(snap_v1, event)

                # Arm 1: full_no_preserve (delta=None)
                exec_no_pres = ResearchDAGExecutor(cache=ContentAddressedCache(), solver=CPSATConflictSolver())
                r_np, m_np, _ = evaluate_minimal_repair(
                    exec_no_pres, snap_v1, old_panels, snap_v2, delta=None, use_cache=False, edit_class=edit_class
                )
                ref_e_ckwh = r_np.verification.recomputed_energy_centi_kwh
                rows.append({
                    "case_id": rec.case_id,
                    "family_id": rec.family_id,
                    "split": rec.split,
                    "edit_class": edit_class,
                    "arm_id": "full_no_preserve",
                    "delta": None,
                    "valid_in_scope": r_np.verification.valid_in_scope,
                    "hard_failures": r_np.verification.hard_failure_count,
                    "old_panels": m_np.old_count,
                    "still_eligible_old": m_np.still_eligible_old_count,
                    "new_panels": m_np.new_count,
                    "matched_1to1": m_np.matched_count,
                    "removed_count": len(m_np.removed_old_ids),
                    "added_count": len(m_np.added_new_ids),
                    "total_operations": m_np.total_operations,
                    "retention_all_old": round(m_np.retention_all_old, 5) if m_np.retention_all_old is not None else None,
                    "retention_eligible_old": round(m_np.retention_eligible_old, 5) if m_np.retention_eligible_old is not None else None,
                    "jaccard": round(m_np.jaccard, 5) if m_np.jaccard is not None else None,
                    "energy_kwh_year": r_np.verification.recomputed_annual_energy_kwh,
                    "energy_regret_pct": 0.0,
                    "floor_satisfied": True,
                    "wall_ms": r_np.total_wall_ms,
                })

                # Arms 2 & 3: full_epsilon_repair vs inc_epsilon_repair across delta in {0, 1%, 3%, 5%}
                for delta in deltas:
                    exec_full = ResearchDAGExecutor(cache=ContentAddressedCache(), solver=CPSATConflictSolver())
                    r_f, m_f, reg_f = evaluate_minimal_repair(
                        exec_full, snap_v1, old_panels, snap_v2, delta=delta, use_cache=False, edit_class=edit_class
                    )
                    # Incremental executor primed on rev 1
                    exec_inc = ResearchDAGExecutor(cache=ContentAddressedCache(), solver=CPSATConflictSolver())
                    exec_inc.run(snap_v1, use_cache=True, edit_class=edit_class)
                    r_i, m_i, reg_i = evaluate_minimal_repair(
                        exec_inc, snap_v1, old_panels, snap_v2, delta=delta, use_cache=True, edit_class=edit_class
                    )

                    # Verify parity between full_epsilon_repair and inc_epsilon_repair!
                    p_ok, p_iss = check_incremental_parity(r_i, r_f)
                    if not p_ok or m_i.matched_count != m_f.matched_count:
                        parity_mismatches.append(
                            f"{rec.case_id}:{edit_class}:d={delta} -> issues={p_iss}, matched {m_i.matched_count} vs {m_f.matched_count}"
                        )

                    for arm_name, r_arm, m_arm, reg_arm in (
                        ("full_epsilon_repair", r_f, m_f, reg_f),
                        ("inc_epsilon_repair", r_i, m_i, reg_i),
                    ):
                        floor_ok = (
                            r_arm.energy_floor_centi_kwh is None
                            or r_arm.verification.recomputed_energy_centi_kwh >= r_arm.energy_floor_centi_kwh
                        )
                        rows.append({
                            "case_id": rec.case_id,
                            "family_id": rec.family_id,
                            "split": rec.split,
                            "edit_class": edit_class,
                            "arm_id": arm_name,
                            "delta": delta,
                            "valid_in_scope": r_arm.verification.valid_in_scope,
                            "hard_failures": r_arm.verification.hard_failure_count,
                            "old_panels": m_arm.old_count,
                            "still_eligible_old": m_arm.still_eligible_old_count,
                            "new_panels": m_arm.new_count,
                            "matched_1to1": m_arm.matched_count,
                            "removed_count": len(m_arm.removed_old_ids),
                            "added_count": len(m_arm.added_new_ids),
                            "total_operations": m_arm.total_operations,
                            "retention_all_old": round(m_arm.retention_all_old, 5) if m_arm.retention_all_old is not None else None,
                            "retention_eligible_old": round(m_arm.retention_eligible_old, 5) if m_arm.retention_eligible_old is not None else None,
                            "jaccard": round(m_arm.jaccard, 5) if m_arm.jaccard is not None else None,
                            "energy_kwh_year": r_arm.verification.recomputed_annual_energy_kwh,
                            "energy_regret_pct": reg_arm,
                            "floor_satisfied": floor_ok,
                            "wall_ms": r_arm.total_wall_ms,
                        })

    # Pareto summary table across (arm_id, delta)
    pareto: list[dict[str, Any]] = []
    keys = [("full_no_preserve", None)] + [(a, d) for d in deltas for a in ("full_epsilon_repair", "inc_epsilon_repair")]
    for arm_id, d in keys:
        sub = [r for r in rows if r["arm_id"] == arm_id and r["delta"] == d]
        if not sub:
            continue
        ret_all = [r["retention_all_old"] for r in sub if r["retention_all_old"] is not None]
        ret_elig = [r["retention_eligible_old"] for r in sub if r["retention_eligible_old"] is not None]
        regs = [r["energy_regret_pct"] for r in sub if r["energy_regret_pct"] is not None]
        ops = [r["total_operations"] for r in sub]
        pareto.append({
            "arm_id": arm_id,
            "delta": d,
            "n_evals": len(sub),
            "all_verified_valid": all(r["valid_in_scope"] for r in sub),
            "all_floors_satisfied": all(r["floor_satisfied"] for r in sub),
            "mean_retention_all_old": round(float(np.mean(ret_all)), 4) if ret_all else None,
            "mean_retention_eligible_old": round(float(np.mean(ret_elig)), 4) if ret_elig else None,
            "mean_energy_regret_pct": round(float(np.mean(regs)), 4) if regs else None,
            "max_energy_regret_pct": round(float(np.max(regs)), 4) if regs else None,
            "mean_total_operations": round(float(np.mean(ops)), 2),
            "median_wall_ms": round(float(np.median([r["wall_ms"] for r in sub])), 3),
        })

    csv_sha = _write_csv_atomic(out_dir / "rows.csv", rows)
    all_valid = all(r["valid_in_scope"] and r["floor_satisfied"] for r in rows)
    summary = {
        "experiment": "E07",
        "splits": list(splits),
        "evidence_kind": "SYNTHETIC_REAL_ALGORITHM",
        "dataset_sha256": dataset_sha,
        "n_rows_scored": len(rows),
        "all_verified_valid_and_floor_met": all_valid,
        "full_vs_inc_repair_parity_mismatches": parity_mismatches,
        "pareto_frontier": pareto,
        "peak_rss_mib": rss.peak_mib,
        "caveats": [
            "Retention measured strictly by 1-1 geometric maximum-cardinality matching (2 cm center, 0.01 deg mod 180, face lineage), NOT panel ID intersection.",
            "Operations count (#removed + #added) is a structural churn proxy, NOT a monetary relocation cost.",
        ],
    }
    sum_bytes = (json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    (out_dir / "summary.json").write_bytes(sum_bytes)

    manifest = RunManifest(
        run_id=f"e07_{'_'.join(splits)}_{seed}",
        experiment="E07",
        split=",".join(splits),
        started_at_utc=started,
        ended_at_utc=utc_now(),
        code_sha=code_sha,
        env_hash=env_hash or sha256_canonical({"e07": "runtime"}),
        config_hash=sha256_canonical({"splits": list(splits), "deltas": list(deltas), "seed": seed}),
        dataset_sha=dataset_sha,
        arms=["full_no_preserve", "full_epsilon_repair", "inc_epsilon_repair"],
        seeds=[seed],
        actual_backend="dag_content_cache+ortools_cpsat_cpu",
        evidence_kind="SYNTHETIC_REAL_ALGORITHM",
        rights_status="APPROVED_SYNTHETIC",
        status="SUCCESS" if (all_valid and not parity_mismatches) else "FAILED",
        n_requested=len(rows),
        n_excluded_predeclared=0,
        n_eligible=len(rows),
        n_completed=len(rows),
        n_failed=len(parity_mismatches),
        n_scored=len(rows),
        resource_measurements={"peak_rss_mib": rss.peak_mib, "rss_samples": rss.samples, "threads": 1},
        output_hashes={"summary.json": sha256_bytes(sum_bytes), "rows.csv": csv_sha},
    )
    (out_dir / "run_manifest.json").write_text(canonical_json(manifest.model_dump(mode="python")), encoding="utf-8")
    return summary
