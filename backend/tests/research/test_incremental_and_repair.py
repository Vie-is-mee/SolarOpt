"""T06 tests: bounded content-addressed cache, corruption rejection, DAG parity across 5 edit classes,
fallback-on-mismatch, stale edit rejection, and minimal repair with verified energy floor."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.research.contracts import (
    Calibration,
    DesignRules,
    EditEvent,
    ObstacleSpec,
    ResearchPanelSpec,
    RoofFaceSpec,
    RoofGeometry,
    SceneSnapshot,
    SolverConfig,
    WeatherRef,
    sha256_canonical,
)
from app.research.incremental.cache import ContentAddressedCache
from app.research.incremental.dag import (
    ResearchDAGExecutor,
    check_incremental_parity,
    run_with_parity_fallback,
)
from app.research.incremental.repair import apply_edit_event, evaluate_minimal_repair
from app.research.incremental.benchmark import build_edit_for_class
from app.research.layout.solvers import CPSATConflictSolver

pytestmark = pytest.mark.research


def _make_scene(*, confirmation_state: str = "SYNTHETIC_GROUND_TRUTH") -> SceneSnapshot:
    outer = [(0.0, 0.0), (12.0, 0.0), (12.0, 9.0), (0.0, 9.0)]
    cal_conf = confirmation_state
    return SceneSnapshot(
        project_scope="test_t06_proj",
        project_name="Demo Roof",
        revision=1,
        geometry=RoofGeometry(
            geometry_id="g_t06",
            calibration=Calibration(
                calibration_id="c_t06", mode="ORTHO_AFFINE", scale_m_per_px=0.05,
                confirmation_state=cal_conf, source="SYNTHETIC_ORACLE",
            ),
            outer_rings_m=[outer],
            faces=[RoofFaceSpec(face_id="base", outer_ring_m=outer, confirmed=True)],
            obstacles=[
                ObstacleSpec(
                    obstacle_id="obs_0",
                    footprint_m=[(5.0, 3.5), (6.4, 3.5), (6.4, 4.9), (5.0, 4.9)],
                    height_m=1.5,
                    source="SYNTHETIC_ORACLE",
                    confirmed=True,
                )
            ],
            confirmation_state=confirmation_state,
            needs_review=False,
        ),
        panel_spec=ResearchPanelSpec(
            spec_revision="sp1", width_m=1.134, height_m=2.278, power_w=580.0, price_vnd=2_650_000
        ),
        rules=DesignRules(setback_m=0.35, panel_gap_m=0.08, obstacle_clearance_m=0.25, budget_vnd=45_000_000),
        weather_ref=WeatherRef(
            weather_id="w_hcmc", latitude=10.7769, longitude=106.7009,
            timezone_name="Asia/Ho_Chi_Minh", utc_offset_hours=7.0,
            source="PVGIS", source_version="v5.3", radiation_db="PVGIS-ERA5",
            data_sha256="a" * 64, period_label="2005-2023", rights_status="APPROVED_LOCAL_OFFLINE",
        ),
        solver_config=SolverConfig(objective="max_energy", top_k_grids=2, solver_time_s=1.5, threads=1, seed=20261206),
    )


def test_content_cache_lru_mutation_isolation_disk_corruption_and_no_error_caching(tmp_path: Path):
    cache = ContentAddressedCache(max_memory_bytes=2048, max_entries=4, disk_dir=tmp_path / "cache")
    fp = "a" * 64
    k1 = "1" * 64

    calls = 0

    def compute_dict():
        nonlocal calls
        calls += 1
        return {"items": [1, 2, 3]}

    v1, n1 = cache.get_or_compute(
        node_id="n", node_version="v1", impl_fingerprint=fp, parent_hashes={},
        input_projection_hash=fp, cache_key=k1, scope="s", compute_fn=compute_dict, serialize_for_disk=True,
    )
    assert n1.cache_status == "MISS_COMPUTED" and calls == 1

    # Mutation isolation: mutating returned dict MUST NOT corrupt cached copy
    v1["items"].append(999)
    v2, n2 = cache.get_or_compute(
        node_id="n", node_version="v1", impl_fingerprint=fp, parent_hashes={},
        input_projection_hash=fp, cache_key=k1, scope="s", compute_fn=compute_dict, serialize_for_disk=True,
    )
    assert n2.cache_status == "HIT_MEM" and calls == 1 and v2["items"] == [1, 2, 3]

    # Disk hit after memory clear
    cache.clear()
    v3, n3 = cache.get_or_compute(
        node_id="n", node_version="v1", impl_fingerprint=fp, parent_hashes={},
        input_projection_hash=fp, cache_key=k1, scope="s", compute_fn=compute_dict, serialize_for_disk=True,
    )
    assert n3.cache_status == "HIT_DISK" and calls == 1 and v3["items"] == [1, 2, 3]

    # Corrupt disk file -> rejected cleanly and recomputed (never returns corrupt bytes!)
    cache.clear()
    (tmp_path / "cache" / f"{k1}.bin").write_bytes(b"CORRUPTED_BYTES")
    v4, n4 = cache.get_or_compute(
        node_id="n", node_version="v1", impl_fingerprint=fp, parent_hashes={},
        input_projection_hash=fp, cache_key=k1, scope="s", compute_fn=compute_dict, serialize_for_disk=True,
    )
    assert n4.cache_status == "MISS_COMPUTED" and calls == 2 and cache.stats["corrupt_disk_rejections"] == 1

    # Capacity bypass: oversized single object returns valid result without failing
    big_val, n_big = cache.get_or_compute(
        node_id="big", node_version="v1", impl_fingerprint=fp, parent_hashes={},
        input_projection_hash=fp, cache_key="2" * 64, scope="s",
        compute_fn=lambda: b"x" * 4096, size_fn=lambda b: len(b),
    )
    assert n_big.cache_status == "BYPASSED_CAPACITY" and len(big_val) == 4096

    # Exceptions MUST NEVER be cached
    fail_count = 0

    def fail_once():
        nonlocal fail_count
        fail_count += 1
        if fail_count == 1:
            raise RuntimeError("transient error")
        return {"ok": True}

    with pytest.raises(RuntimeError):
        cache.get_or_compute(
            node_id="err", node_version="v1", impl_fingerprint=fp, parent_hashes={},
            input_projection_hash=fp, cache_key="3" * 64, scope="s", compute_fn=fail_once,
        )
    ok_val, ok_node = cache.get_or_compute(
        node_id="err", node_version="v1", impl_fingerprint=fp, parent_hashes={},
        input_projection_hash=fp, cache_key="3" * 64, scope="s", compute_fn=fail_once,
    )
    assert ok_val == {"ok": True} and ok_node.cache_status == "MISS_COMPUTED" and fail_count == 2


@pytest.mark.parametrize(
    "edit_class,expected_hits",
    [
        ("metadata_only", {"shadow_and_weather", "feasible_region", "candidate_universe", "conflict_graph", "selection"}),
        ("budget_change", {"shadow_and_weather", "feasible_region", "candidate_universe", "conflict_graph"}),
        ("setback_change", {"shadow_and_weather"}),
        ("obstacle_height", {"feasible_region"}),
        ("roof_geometry", set()),
    ],
)
def test_dag_node_hit_expectations_and_full_recompute_parity(edit_class: str, expected_hits: set[str]):
    snap_v1 = _make_scene()
    event = build_edit_for_class(snap_v1, edit_class)
    assert event is not None
    snap_v2 = apply_edit_event(snap_v1, event)

    executor = ResearchDAGExecutor(cache=ContentAddressedCache(), solver=CPSATConflictSolver())
    executor.run(snap_v1, use_cache=True, edit_class=edit_class)
    inc, full, issues = run_with_parity_fallback(executor, snap_v2, edit_class=edit_class, verify_against_full=True)

    assert not issues and not inc.parity_fallback_triggered
    assert set(inc.hit_node_ids) == expected_hits
    assert "verification" in inc.executed_node_ids  # verification NEVER served from cache!
    assert inc.verification.valid_in_scope is True
    assert inc.universe.universe_sha == full.universe.universe_sha
    assert inc.verification.recomputed_energy_centi_kwh == full.verification.recomputed_energy_centi_kwh


def test_stale_edit_rejection_and_confirmation_reset_on_real_geometry_edit():
    snap = _make_scene(confirmation_state="ENGINEER_CONFIRMED")
    # Wrong base_revision rejected
    bad_rev = EditEvent(
        edit_id="e1", base_revision=99, base_compute_hash=snap.compute_hash,
        field_path="rules.budget_vnd", old_value_hash=sha256_canonical(snap.rules.budget_vnd), new_value=20_000_000,
    )
    with pytest.raises(ValueError, match="Stale edit"):
        apply_edit_event(snap, bad_rev)

    # Wrong old_value_hash rejected
    bad_old = EditEvent(
        edit_id="e2", base_revision=1, base_compute_hash=snap.compute_hash,
        field_path="rules.budget_vnd", old_value_hash="0" * 64, new_value=20_000_000,
    )
    with pytest.raises(ValueError, match="old_value_hash"):
        apply_edit_event(snap, bad_old)

    # Geometry edit on ENGINEER_CONFIRMED scene MUST reset confirmation_state -> UNCONFIRMED_DRAFT
    geom_event = build_edit_for_class(snap, "roof_geometry")
    snap2 = apply_edit_event(snap, geom_event)
    assert snap2.revision == 2 and snap2.previous_revision == 1
    assert snap2.geometry.confirmation_state == "UNCONFIRMED_DRAFT" and snap2.geometry.needs_review is True


def test_minimal_repair_preserves_verified_panels_within_energy_floor_and_matches_full():
    snap_v1 = _make_scene()
    exec1 = ResearchDAGExecutor(cache=ContentAddressedCache(), solver=CPSATConflictSolver())
    r1 = exec1.run(snap_v1, use_cache=True)
    by_id1 = {c.candidate_id: c for c in r1.universe.candidates}
    old_panels = [by_id1[cid] for cid in r1.solution.chosen_ids]
    assert len(old_panels) >= 5

    ev = build_edit_for_class(snap_v1, "budget_change")
    snap_v2 = apply_edit_event(snap_v1, ev)

    # Run full vs incremental epsilon-repair at delta=0.03
    r_full, m_full, reg_full = evaluate_minimal_repair(
        ResearchDAGExecutor(cache=ContentAddressedCache(), solver=CPSATConflictSolver()),
        snap_v1, old_panels, snap_v2, delta=0.03, use_cache=False, edit_class="budget_change",
    )
    r_inc, m_inc, reg_inc = evaluate_minimal_repair(
        exec1, snap_v1, old_panels, snap_v2, delta=0.03, use_cache=True, edit_class="budget_change",
    )

    ok, issues = check_incremental_parity(r_inc, r_full)
    assert ok and not issues
    assert r_inc.verification.valid_in_scope is True
    assert r_inc.verification.recomputed_energy_centi_kwh >= r_inc.energy_floor_centi_kwh
    assert reg_inc is not None and reg_inc <= 3.0001
    assert m_inc.matched_count == m_full.matched_count
    assert m_inc.matched_count >= 1


def test_parity_mismatch_triggers_full_fallback_and_disables_edit_class():
    """Cold-eyed fault injection: tamper an in-memory cache entry -> parity gate MUST catch it,
    fall back to clean full recomputation, and disable caching for that edit class."""
    snap_v1 = _make_scene()
    ev = build_edit_for_class(snap_v1, "metadata_only")
    snap_v2 = apply_edit_event(snap_v1, ev)

    cache = ContentAddressedCache()
    executor = ResearchDAGExecutor(cache=cache, solver=CPSATConflictSolver())
    r1 = executor.run(snap_v1, use_cache=True, edit_class="metadata_only")

    # Tamper cached selection entry in-place to simulate stale/corrupt selection
    sel_node = next(n for n in r1.nodes if n.node_id == "selection")
    corrupt_sol = r1.solution.model_copy(update={"chosen_ids": [], "panel_count": 0, "energy_centi_kwh": 0, "annual_energy_kwh": 0.0, "panel_only_cost_vnd": 0})
    cache._mem[sel_node.cache_key].value = {"solution": corrupt_sol, "ref_e": None, "e_floor": None}

    fallback, full, issues = run_with_parity_fallback(executor, snap_v2, edit_class="metadata_only", verify_against_full=True)
    assert fallback.parity_fallback_triggered is True
    assert len(issues) >= 1
    assert "metadata_only" in executor.disabled_edit_classes
    assert fallback.verification.valid_in_scope is True
    assert fallback.verification.recomputed_energy_centi_kwh == full.verification.recomputed_energy_centi_kwh
    assert fallback.solution.panel_count == full.solution.panel_count > 0
