"""Deterministic synthetic dataset generators for D1 RoofSimBench and D2 GeoRoof-PromptBench.

- Seeded with numpy PCG64; two runs with identical seed produce byte-identical manifests.
- D1 RoofSimBench (P0): 48 families across 6 strata (8 each), stratified family-disjoint splits
  (8 train_smoke + 16 dev = 24 dev, 16 test_id, 8 test_ood), plus 12 exact integer-mm oracle cases
  (n <= 18) and an intentional hard-negative invalid-geometry suite.
- D2 GeoRoof-PromptBench (P0): 24 synthetic image families (8 dev, 12 test_id, 4 test_ood) with
  independent analytical gold masks, separate frozen prompt files (GT_BOX, JITTER_BOX), and
  negative no-roof controls.
- Refuses to overwrite existing non-empty output directories unless resume=True with matching manifest.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from app.research.contracts import (
    Calibration,
    DesignRules,
    ObstacleSpec,
    ResearchPanelSpec,
    RoofFaceSpec,
    RoofGeometry,
    SceneSnapshot,
    SolverConfig,
    WeatherRef,
    canonical_json,
    sha256_bytes,
    sha256_canonical,
)
from app.research.cv.synth_renderer import (
    render_negative_no_roof_case,
    render_synthetic_roof_image,
)
from app.research.evaluation.oracle import (
    IntRect,
    OracleCandidate,
    OracleScene,
    build_hand_solved_controls,
    solve_exact_bitmask,
)
from app.research.registry import DatasetRecord, verify_manifest, write_manifest_jsonl

DEFAULT_WEATHER_SHA = "ad9d3812167695d8a1e75fd90f779e05a46d08d03c749fba05bd694e425bf817"


def _synthetic_weather(lat: float = 10.7769, lon: float = 106.7009) -> WeatherRef:
    return WeatherRef(
        weather_id="synth_hcmc_tmy_ref",
        latitude=lat,
        longitude=lon,
        timezone_name="Asia/Ho_Chi_Minh",
        utc_offset_hours=7.0,
        source="PVGIS TMY Fixture (HCMC)",
        source_version="v5.3",
        radiation_db="PVGIS-ERA5",
        data_sha256=DEFAULT_WEATHER_SHA,
        period_label="2005-2023",
        rights_status="APPROVED_LOCAL_OFFLINE",
        is_measured_field_data=False,
    )


def _synth_calibration(cal_id: str, gsd: float = 0.05) -> Calibration:
    return Calibration(
        calibration_id=cal_id,
        mode="ORTHO_AFFINE",
        scale_m_per_px=gsd,
        control_residual_rmse_m=0.0,
        check_residual_rmse_m=0.0,
        scale_uncertainty_rel=0.0,
        confirmation_state="SYNTHETIC_GROUND_TRUTH",
        source="SYNTHETIC_ORACLE",
    )


def _rot_ring_mm(pts_mm: list[tuple[int, int]], angle_deg: float) -> list[tuple[float, float]]:
    """Rotate polygon around its centroid and shift so min x,y >= 0.5 m (exact mm quantization)."""
    arr = np.asarray(pts_mm, dtype=np.float64) / 1000.0
    if abs(angle_deg) > 1e-9:
        c = arr.mean(axis=0)
        rad = math.radians(angle_deg)
        rm = np.array([[math.cos(rad), -math.sin(rad)], [math.sin(rad), math.cos(rad)]])
        arr = (arr - c) @ rm.T + c
    min_xy = arr.min(axis=0)
    arr = arr - min_xy + np.array([0.5, 0.5])
    return [(round(float(x), 3), round(float(y), 3)) for x, y in arr]


def _make_rect_ring(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    return [
        (round(x0, 3), round(y0, 3)),
        (round(x1, 3), round(y0, 3)),
        (round(x1, 3), round(y1, 3)),
        (round(x0, 3), round(y1, 3)),
    ]


def _split_for_stratum_idx(idx_in_stratum: int) -> tuple[str, str]:
    """Stratified deterministic split over 8 families per stratum:
    idx 0 -> train_smoke (1*6 = 6... wait: to get exact 8 train_smoke + 16 dev = 24 dev,
    we assign indices 0..3 -> dev/train_smoke (4*6=24), 4..5 -> test_id (2*6=12? no, need 16 test_id & 8 test_ood).
    """
    raise NotImplementedError  # replaced by exact 48-family allocation table below


def _allocate_48_splits() -> list[tuple[str, int, str, str]]:
    """Exact stratified allocation across 6 strata (8 each = 48 total):
    - 8 train_smoke + 16 dev = 24 dev (4 per stratum)
    - 16 test_id (2 or 3 per stratum)
    - 8 test_ood (1 or 2 per stratum)
    Every family belongs to exactly one split (zero leakage).
    """
    strata = [
        "rect_rotated_convex",
        "concave_l_u",
        "holes_multipart",
        "obstacle_dense",
        "mixed_faces_mounts",
        "edge_budget_infeasible",
    ]
    # Exact counts per stratum (dev_total=4 each -> 24; test_id=[3,3,3,3,2,2]=16; test_ood=[1,1,1,1,2,2]=8)
    # Within dev_total=4: train_smoke=[2,2,1,1,1,1]=8, dev=[2,2,3,3,3,3]=16
    plan = [
        (2, 2, 3, 1),
        (2, 2, 3, 1),
        (1, 3, 3, 1),
        (1, 3, 3, 1),
        (1, 3, 2, 2),
        (1, 3, 2, 2),
    ]
    alloc: list[tuple[str, int, str, str]] = []
    for stratum, (n_ts, n_dev, n_id, n_ood) in zip(strata, plan):
        splits = (
            [("train_smoke", "train")] * n_ts
            + [("dev", "dev")] * n_dev
            + [("test_id", "test")] * n_id
            + [("test_ood", "test")] * n_ood
        )
        assert len(splits) == 8
        for local_i, (sp, role) in enumerate(splits):
            alloc.append((stratum, local_i, sp, role))
    return alloc


def _build_roofsim_scene(
    *,
    case_id: str,
    stratum: str,
    local_idx: int,
    split: str,
    rng: np.random.Generator,
) -> tuple[SceneSnapshot, dict[str, Any]]:
    """Generate one deterministic SceneSnapshot + independent gold metadata for a D1 family."""
    is_ood = split == "test_ood"
    panel = ResearchPanelSpec(
        spec_revision="synth_panel_580w_v1",
        manufacturer="SyntheticPV",
        model="SPV-580M",
        width_m=1.134,
        height_m=2.278,
        power_w=580.0,
        price_vnd=2_650_000,
    )
    north_rot = float(rng.choice([0.0, 15.0, 45.0, 90.0, 180.0]))
    setback = float(rng.choice([0.3, 0.4, 0.5]))
    gap = float(rng.choice([0.04, 0.06, 0.08]))
    clearance = float(rng.choice([0.2, 0.3]))
    obstacles: list[ObstacleSpec] = []
    holes: list[list[tuple[float, float]]] = []
    no_gos: list[list[tuple[float, float]]] = []
    faces: list[RoofFaceSpec] = []
    budget_vnd = int(rng.integers(25, 95)) * 1_000_000
    target_kwh: float | None = None
    objective: str = "max_energy"
    expected_edge_behavior = "standard_feasible"

    if stratum == "rect_rotated_convex":
        w_m = round(float(rng.uniform(16.0, 22.0) if is_ood else rng.uniform(7.0, 15.0)), 2)
        h_m = round(float(rng.uniform(5.0, 6.2) if is_ood else rng.uniform(6.0, 13.0)), 2)
        rot_deg = float([0.0, 15.0, 37.0, 90.0, 0.0, 15.0, 37.0, 22.5][local_idx])
        outer = _rot_ring_mm([(0, 0), (int(w_m * 1000), 0), (int(w_m * 1000), int(h_m * 1000)), (0, int(h_m * 1000))], rot_deg)
        faces = [RoofFaceSpec(face_id="base", outer_ring_m=outer, elevation_m=6.0, tilt_deg=0.0, azimuth_deg=180.0, confirmed=True)]
        if local_idx % 2 == 1:
            # Place one small rooftop obstacle
            cx = sum(p[0] for p in outer) / len(outer)
            cy = sum(p[1] for p in outer) / len(outer)
            obstacles.append(ObstacleSpec(
                obstacle_id="obs_vent_1",
                label="Ventilation block",
                footprint_m=_make_rect_ring(cx - 0.6, cy - 0.6, cx + 0.6, cy + 0.6),
                height_m=round(float(rng.uniform(0.8, 2.2)), 2),
                source="SYNTHETIC_ORACLE",
                confirmed=True,
            ))

    elif stratum == "concave_l_u":
        if local_idx % 2 == 0 and not is_ood:
            # L-shape with notch
            w_m = round(float(rng.uniform(10.0, 16.0)), 2)
            h_m = round(float(rng.uniform(9.0, 14.0)), 2)
            nw = round(w_m * float(rng.uniform(0.35, 0.5)), 2)
            nh = round(h_m * float(rng.uniform(0.35, 0.5)), 2)
            outer = [(0.0, 0.0), (w_m, 0.0), (w_m, h_m - nh), (w_m - nw, h_m - nh), (w_m - nw, h_m), (0.0, h_m)]
        else:
            # U-shape (OOD uses asymmetric deep courtyard arms)
            w_m = round(float(rng.uniform(14.0, 19.0) if is_ood else rng.uniform(11.0, 16.0)), 2)
            h_m = round(float(rng.uniform(11.0, 15.0) if is_ood else rng.uniform(9.0, 13.0)), 2)
            arm_l = round(w_m * (0.28 if is_ood else 0.30), 2)
            arm_r = round(w_m * (0.36 if is_ood else 0.30), 2)
            notch_y = round(h_m * (0.35 if is_ood else 0.45), 2)
            outer = [
                (0.0, 0.0), (w_m, 0.0), (w_m, h_m), (w_m - arm_r, h_m),
                (w_m - arm_r, notch_y), (arm_l, notch_y), (arm_l, h_m), (0.0, h_m),
            ]
        faces = [RoofFaceSpec(face_id="base", outer_ring_m=outer, elevation_m=6.0, tilt_deg=0.0, azimuth_deg=180.0, confirmed=True)]

    elif stratum == "holes_multipart":
        w_m = round(float(rng.uniform(13.0, 18.0)), 2)
        h_m = round(float(rng.uniform(10.0, 14.0)), 2)
        outer = _make_rect_ring(0.0, 0.0, w_m, h_m)
        # Interior courtyard hole away from edges
        hx0, hy0 = round(w_m * 0.35, 2), round(h_m * 0.35, 2)
        hx1, hy1 = round(w_m * 0.60, 2), round(h_m * 0.65, 2)
        holes.append(_make_rect_ring(hx0, hy0, hx1, hy1))
        if is_ood:
            # Second smaller skylight opening in OOD
            holes.append(_make_rect_ring(round(w_m * 0.12, 2), round(h_m * 0.12, 2), round(w_m * 0.24, 2), round(h_m * 0.26, 2)))
        faces = [RoofFaceSpec(face_id="base", outer_ring_m=outer, holes_m=holes, elevation_m=6.0, confirmed=True)]

    elif stratum == "obstacle_dense":
        w_m = round(float(rng.uniform(12.0, 16.0)), 2)
        h_m = round(float(rng.uniform(10.0, 14.0)), 2)
        outer = _make_rect_ring(0.0, 0.0, w_m, h_m)
        faces = [RoofFaceSpec(face_id="base", outer_ring_m=outer, elevation_m=6.0, confirmed=True)]
        n_obs = 6 if is_ood else int(rng.integers(3, 6))
        for k in range(n_obs):
            ox = round(1.2 + (k % 3) * ((w_m - 3.6) / 2.5), 2)
            oy = round(1.2 + (k // 3) * ((h_m - 3.6) / 2.0), 2)
            ow = round(float(rng.uniform(0.8, 1.8)), 2)
            od = round(float(rng.uniform(0.8, 1.6)), 2)
            oh = round(float(rng.uniform(3.2, 4.8) if is_ood else rng.uniform(0.6, 2.8)), 2)
            obstacles.append(ObstacleSpec(
                obstacle_id=f"obs_{k}",
                label=f"Equip {k}",
                footprint_m=_make_rect_ring(ox, oy, min(w_m - 0.5, ox + ow), min(h_m - 0.5, oy + od)),
                height_m=oh,
                source="SYNTHETIC_ORACLE",
                confirmed=True,
            ))

    elif stratum == "mixed_faces_mounts":
        w_m = round(float(rng.uniform(12.0, 16.0)), 2)
        h_m = round(float(rng.uniform(10.0, 13.0)), 2)
        mid_y = round(h_m / 2.0, 2)
        outer = _make_rect_ring(0.0, 0.0, w_m, h_m)
        slope = 20.0 if is_ood else float(rng.choice([0.0, 10.0, 15.0]))
        mount_mode = "tilted_rack" if (slope == 0.0 and local_idx % 2 == 1) else "flush"
        f_south = RoofFaceSpec(
            face_id="face_south", label="South slope",
            outer_ring_m=_make_rect_ring(0.0, 0.0, w_m, mid_y),
            elevation_m=6.5, origin_xy_m=(w_m / 2.0, mid_y / 2.0),
            tilt_deg=slope, azimuth_deg=180.0, mount=mount_mode, confirmed=True,
        )
        f_north = RoofFaceSpec(
            face_id="face_north", label="North slope",
            outer_ring_m=_make_rect_ring(0.0, mid_y, w_m, h_m),
            elevation_m=6.5, origin_xy_m=(w_m / 2.0, (mid_y + h_m) / 2.0),
            tilt_deg=slope, azimuth_deg=0.0, mount=mount_mode, confirmed=True,
        )
        faces = [f_south, f_north]
        if is_ood:
            # Add a tall neighbor shading structure to the East
            obstacles.append(ObstacleSpec(
                obstacle_id="neighbor_east",
                label="Neighbor tower",
                footprint_m=_make_rect_ring(w_m + 1.0, 1.0, w_m + 4.0, h_m - 1.0),
                base_z_m=0.0,
                height_m=11.0,
                scope="neighbor",
                source="SYNTHETIC_ORACLE",
                confirmed=True,
            ))

    else:  # edge_budget_infeasible
        outer = _make_rect_ring(0.0, 0.0, 8.0, 6.0)
        faces = [RoofFaceSpec(face_id="base", outer_ring_m=outer, elevation_m=6.0, confirmed=True)]
        mode_i = local_idx % 8
        if mode_i == 0:
            # Budget zero -> mathematically EMPTY_FEASIBLE
            budget_vnd = 0
            expected_edge_behavior = "EMPTY_FEASIBLE"
        elif mode_i == 1:
            # Completely blocked by giant obstacle
            obstacles.append(ObstacleSpec(
                obstacle_id="obs_block_all",
                footprint_m=_make_rect_ring(0.5, 0.5, 7.5, 5.5),
                height_m=2.0,
                source="SYNTHETIC_ORACLE",
                confirmed=True,
            ))
            expected_edge_behavior = "NO_CANDIDATE_IN_SEARCH"
        elif mode_i == 2:
            # Impossible min_cost target energy
            objective = "min_cost"
            target_kwh = 500_000.0
            expected_edge_behavior = "INFEASIBLE_IN_UNIVERSE"
        elif mode_i == 3:
            # Tight budget: exactly 1 panel affordable
            budget_vnd = panel.price_vnd
            expected_edge_behavior = "EXACT_BUDGET_1"
        elif mode_i == 4:
            # Thin corridor roof (only 1.9 m wide after setback)
            setback = 0.3
            outer = _make_rect_ring(0.0, 0.0, 2.0, 9.0)
            faces = [RoofFaceSpec(face_id="base", outer_ring_m=outer, elevation_m=6.0, confirmed=True)]
            expected_edge_behavior = "THIN_CORRIDOR"
        elif mode_i == 5:
            # Exact-fit small roof (1 panel fits tightly)
            setback = 0.25
            outer = _make_rect_ring(0.0, 0.0, 1.7, 2.9)
            faces = [RoofFaceSpec(face_id="base", outer_ring_m=outer, elevation_m=6.0, confirmed=True)]
            expected_edge_behavior = "EXACT_FIT_SMALL"
        elif mode_i == 6:
            # OOD: Budget slightly below 2 panels (tests integer floor capacity)
            budget_vnd = panel.price_vnd * 2 - 1
            expected_edge_behavior = "OFF_BY_ONE_VND_BUDGET"
        else:
            # OOD: Feasible min_cost target
            objective = "min_cost"
            target_kwh = 3_000.0
            budget_vnd = 40_000_000
            expected_edge_behavior = "FEASIBLE_MIN_COST"

    geom = RoofGeometry(
        geometry_id=f"{case_id}_geom",
        calibration=_synth_calibration(f"{case_id}_cal"),
        north_rotation_deg=north_rot,
        outer_rings_m=[outer],
        holes_m=holes,
        no_go_rings_m=no_gos,
        faces=faces,
        obstacles=obstacles,
        confirmation_state="SYNTHETIC_GROUND_TRUTH",
        needs_review=False,
    )
    rules = DesignRules(
        setback_m=setback,
        layout_edge_reserve_m=0.0,
        panel_gap_m=gap,
        obstacle_clearance_m=clearance,
        budget_vnd=budget_vnd,
        target_energy_kwh_year=target_kwh,
    )
    snap = SceneSnapshot(
        project_scope=f"roofsim/{case_id}",
        project_name=f"RoofSim {case_id}",
        revision=1,
        geometry=geom,
        panel_spec=panel,
        rules=rules,
        weather_ref=_synthetic_weather(),
        solver_config=SolverConfig(objective=objective, seed=20261206),
    )
    gold_meta = {
        "case_id": case_id,
        "stratum": stratum,
        "split": split,
        "expected_edge_behavior": expected_edge_behavior,
        "has_holes": len(holes) > 0,
        "obstacle_count": len(obstacles),
        "face_count": len(faces),
        "budget_vnd": budget_vnd,
        "target_energy_kwh_year": target_kwh,
    }
    return snap, gold_meta


def _build_12_exact_oracle_cases(seed: int) -> list[tuple[OracleScene, dict[str, Any]]]:
    """Build 12 exact axis-aligned integer-mm oracle cases (n <= 18):
    3 hand-solved controls + 9 deterministic seeded multi-grid overlapping instances.
    """
    cases: list[tuple[OracleScene, dict[str, Any]]] = []
    for cid, (scene, notes) in build_hand_solved_controls().items():
        sol = solve_exact_bitmask(scene, objective="max_energy")
        cases.append((scene, {
            "case_id": cid,
            "kind": "hand_solved_control",
            "expected_notes": notes,
            "oracle_max_energy": {
                "status": sol.status,
                "chosen_ids": list(sol.chosen_ids),
                "panel_count": sol.panel_count,
                "energy_centi_kwh": sol.energy_centi_kwh,
                "cost_vnd": sol.cost_vnd,
                "eligible_indices": list(sol.eligible_indices),
                "conflict_edges": [list(e) for e in sol.conflict_edges],
            },
        }))

    rng = np.random.Generator(np.random.PCG64(seed + 999))
    for k in range(9):
        cid = f"oracle_small_{k + 4:02d}"
        w_mm = int(rng.integers(5500, 9000))
        h_mm = int(rng.integers(4500, 7500))
        gap_mm = int(rng.choice([50, 80, 100]))
        usable = (IntRect(300, 300, w_mm - 300, h_mm - 300),)
        forbidden: list[IntRect] = []
        if k % 3 == 1:
            # Add a central obstacle/hole
            cx, cy = w_mm // 2, h_mm // 2
            forbidden.append(IntRect(cx - 500, cy - 500, cx + 500, cy + 500))

        # Mix portrait (1000x1600) and landscape (1600x1000) overlapping candidates, n in [8..15]
        n_cands = int(rng.integers(9, 16))
        cands: list[OracleCandidate] = []
        for i in range(n_cands):
            portrait = (i % 2 == 0)
            pw, ph = (1000, 1600) if portrait else (1600, 1000)
            x0 = int(rng.integers(300, max(301, w_mm - 300 - pw)))
            y0 = int(rng.integers(300, max(301, h_mm - 300 - ph)))
            # Vary energy slightly by x/y position (simulating shading gradient)
            e_ckwh = int(rng.integers(52000, 92000))
            cost = 2_650_000 if k < 6 else int(rng.choice([2_200_000, 2_650_000, 3_100_000]))  # mixed cost on k>=6
            cands.append(OracleCandidate(f"C_{i:02d}", IntRect(x0, y0, x0 + pw, y0 + ph), e_ckwh, cost))

        budget_panels = int(rng.integers(3, 7))
        budget_vnd = budget_panels * 2_650_000
        scene = OracleScene(
            case_id=cid,
            usable_rects=usable,
            forbidden_rects=tuple(forbidden),
            gap_mm=gap_mm,
            budget_vnd=budget_vnd,
            candidates=tuple(cands),
        )
        sol = solve_exact_bitmask(scene, objective="max_energy")
        cases.append((scene, {
            "case_id": cid,
            "kind": "seeded_small_conflict_graph",
            "mixed_cost": k >= 6,
            "oracle_max_energy": {
                "status": sol.status,
                "chosen_ids": list(sol.chosen_ids),
                "panel_count": sol.panel_count,
                "energy_centi_kwh": sol.energy_centi_kwh,
                "cost_vnd": sol.cost_vnd,
                "eligible_indices": list(sol.eligible_indices),
                "conflict_edges": [list(e) for e in sol.conflict_edges],
                "subsets_evaluated": sol.subsets_evaluated,
            },
        }))
    return cases


def _serialize_oracle_scene(scene: OracleScene) -> dict[str, Any]:
    return {
        "case_id": scene.case_id,
        "usable_rects_mm": [[r.x0, r.y0, r.x1, r.y1] for r in scene.usable_rects],
        "forbidden_rects_mm": [[r.x0, r.y0, r.x1, r.y1] for r in scene.forbidden_rects],
        "gap_mm": scene.gap_mm,
        "budget_vnd": scene.budget_vnd,
        "target_energy_centi_kwh": scene.target_energy_centi_kwh,
        "candidates": [
            {
                "candidate_id": c.candidate_id,
                "rect_mm": [c.rect.x0, c.rect.y0, c.rect.x1, c.rect.y1],
                "energy_centi_kwh": c.energy_centi_kwh,
                "cost_vnd": c.cost_vnd,
                "face_id": c.face_id,
            }
            for c in scene.candidates
        ],
    }


def _check_out_dir(out_dir: Path, *, resume: bool) -> dict[str, Any] | None:
    manifest_path = out_dir / "manifest.jsonl"
    if out_dir.exists() and any(out_dir.iterdir()):
        if not resume:
            raise FileExistsError(
                f"Refusing to overwrite existing dataset directory {out_dir}. "
                "Choose a new versioned path or pass --resume to verify existing manifest."
            )
        if not manifest_path.exists():
            raise FileExistsError(f"--resume requested on {out_dir}, but manifest.jsonl is missing.")
        report = verify_manifest(manifest_path)
        if not report["valid"]:
            raise ValueError(f"Existing manifest at {manifest_path} failed verification: {report['errors']}")
        return report
    out_dir.mkdir(parents=True, exist_ok=True)
    return None


def generate_roofsim_dataset(
    out_dir: Path,
    *,
    seed: int = 20261206,
    version: str = "roofsim_v1",
    resume: bool = False,
) -> dict[str, Any]:
    """Generate frozen D1 RoofSimBench (48 families + 12 exact small oracle cases + hard negatives)."""
    existing = _check_out_dir(out_dir, resume=resume)
    if existing is not None:
        return {"resumed": True, **existing}

    rng = np.random.Generator(np.random.PCG64(seed))
    scenes_dir = out_dir / "scenes"
    gold_dir = out_dir / "gold"
    oracle_dir = out_dir / "oracle_small"
    neg_dir = out_dir / "hard_negatives"
    for d in (scenes_dir, gold_dir, oracle_dir, neg_dir):
        d.mkdir(parents=True, exist_ok=True)

    records: list[DatasetRecord] = []
    alloc = _allocate_48_splits()

    for idx, (stratum, local_i, split, role) in enumerate(alloc):
        case_id = f"rs_{idx + 1:03d}_{stratum[:6]}"
        family_id = f"rs_fam_{idx + 1:03d}"
        snap, gold_meta = _build_roofsim_scene(
            case_id=case_id, stratum=stratum, local_idx=local_i, split=split, rng=rng
        )
        scene_rel = f"scenes/{case_id}.json"
        gold_rel = f"gold/{case_id}.json"
        (out_dir / scene_rel).write_text(canonical_json(snap.model_dump(mode="python")), encoding="utf-8")
        (out_dir / gold_rel).write_text(canonical_json(gold_meta), encoding="utf-8")
        records.append(DatasetRecord(
            dataset_id="D1_RoofSimBench",
            version=version,
            case_id=case_id,
            family_id=family_id,
            source_group=f"roofsim_stratum_{stratum}",
            split=split,
            data_role=role,
            origin="synthetic",
            task="roof_geometry_opt",
            stratum=stratum,
            geometry_ref=scene_rel,
            gold_ref=gold_rel,
            license="MIT (Project-Owned Synthetic)",
            attribution="SolarOpt Research Edition Synthetic Generator",
            original_source_url="local://solaropt-research/roofsim",
            source_revision=f"{version}:seed={seed}",
            labels_origin="independent_latent_generator",
            rights_status="APPROVED_SYNTHETIC",
        ))

    # 12 exact integer small oracle cases (n <= 18)
    oracle_cases = _build_12_exact_oracle_cases(seed)
    for o_scene, o_gold in oracle_cases:
        s_rel = f"oracle_small/{o_scene.case_id}_scene.json"
        g_rel = f"oracle_small/{o_scene.case_id}_gold.json"
        (out_dir / s_rel).write_text(canonical_json(_serialize_oracle_scene(o_scene)), encoding="utf-8")
        (out_dir / g_rel).write_text(canonical_json(o_gold), encoding="utf-8")
        records.append(DatasetRecord(
            dataset_id="D5_OracleSmall",
            version=version,
            case_id=o_scene.case_id,
            family_id=f"oracle_fam_{o_scene.case_id}",
            source_group="oracle_small_exact",
            split="oracle_small",
            data_role="diagnostic",
            origin="synthetic",
            task="layout_stress",
            stratum=o_gold["kind"],
            geometry_ref=s_rel,
            gold_ref=g_rel,
            license="MIT (Project-Owned Synthetic)",
            attribution="SolarOpt Independent Integer Oracle",
            original_source_url="local://solaropt-research/oracle_small",
            source_revision=f"{version}:seed={seed}",
            labels_origin="independent_integer_bitmask_oracle",
            rights_status="APPROVED_SYNTHETIC",
        ))

    # Hard negative invalid-geometry suite (explicitly eligible=False so excluded from normal runs)
    hard_negs = {
        "neg_self_intersecting_bowtie": {
            "fault": "self_intersecting_outer_ring",
            "outer_ring_m": [[0, 0], [10, 10], [10, 0], [0, 10]],
        },
        "neg_hole_outside_roof": {
            "fault": "hole_outside_outer_ring",
            "outer_ring_m": [[0, 0], [10, 0], [10, 10], [0, 10]],
            "holes_m": [[[12, 1], [14, 1], [14, 3], [12, 3]]],
        },
        "neg_zero_cost_panel": {
            "fault": "non_positive_panel_price",
            "price_vnd": 0,
        },
        "neg_unscaled_confirmed": {
            "fault": "unscaled_marked_confirmed",
            "calibration": {"mode": "UNSCALED", "confirmation_state": "ENGINEER_CONFIRMED"},
        },
    }
    for nid, payload in hard_negs.items():
        n_rel = f"hard_negatives/{nid}.json"
        (out_dir / n_rel).write_text(canonical_json(payload), encoding="utf-8")
        records.append(DatasetRecord(
            dataset_id="D1_HardNegatives",
            version=version,
            case_id=nid,
            family_id=f"neg_fam_{nid}",
            source_group="hard_negatives",
            split="dev",
            data_role="diagnostic",
            origin="synthetic",
            task="roof_geometry_opt",
            stratum="hard_negative",
            geometry_ref=n_rel,
            license="MIT (Project-Owned Synthetic)",
            attribution="SolarOpt Research Fault-Injection Suite",
            original_source_url="local://solaropt-research/hard_negatives",
            source_revision=f"{version}:seed={seed}",
            labels_origin="intentional_invalid_fixture",
            rights_status="APPROVED_SYNTHETIC",
            eligible=False,
            exclusion_reason="intentional_hard_negative_validation",
        ))

    manifest_path = out_dir / "manifest.jsonl"
    manifest_sha = write_manifest_jsonl(manifest_path, records)
    report = verify_manifest(manifest_path)
    if not report["valid"]:
        raise RuntimeError(f"Generated RoofSimBench manifest failed verification: {report['errors']}")

    card = (
        f"# Data Card — D1 RoofSimBench ({version})\n\n"
        f"- **Manifest SHA-256:** `{manifest_sha}`\n"
        f"- **Seed:** `{seed}` (NumPy PCG64)\n"
        f"- **Origin:** 100% synthetic (NOT real surveyed rooftops; NEVER substitute for field measurements)\n"
        f"- **D1 Geometry Families:** 48 across 6 strata (8 each): `rect_rotated_convex`, `concave_l_u`, "
        f"`holes_multipart`, `obstacle_dense`, `mixed_faces_mounts`, `edge_budget_infeasible`.\n"
        f"- **Family-Disjoint Splits:** `train_smoke`=8, `dev`=16 (total dev=24), `test_id`=16, `test_ood`=8.\n"
        f"- **D5 Exact Small Oracle Cases (`n <= 18`):** 12 (3 hand-solved controls incl. A=9/B=6/C=6 counterexample + 9 seeded multi-grid overlapping instances).\n"
        f"- **Hard Negatives (`eligible=False`):** 4 intentional invalid-topology/contract fixtures.\n"
        f"- **Split Counts:** `{json.dumps(report['split_counts'], sort_keys=True)}`\n"
        f"- **Strata Counts:** `{json.dumps(report['strata_counts'], sort_keys=True)}`\n"
    )
    (out_dir / "DATA_CARD_ROOFSIM.md").write_text(card, encoding="utf-8")
    return {"resumed": False, **report}


def generate_promptbench_dataset(
    out_dir: Path,
    *,
    seed: int = 20261207,
    version: str = "georoof_promptbench_v1",
    resume: bool = False,
) -> dict[str, Any]:
    """Generate frozen D2 GeoRoof-PromptBench (24 synthetic image families + 2 negative controls)."""
    existing = _check_out_dir(out_dir, resume=resume)
    if existing is not None:
        return {"resumed": True, **existing}

    rng = np.random.Generator(np.random.PCG64(seed))
    for sub in ("images", "prompts", "transforms", "gold"):
        (out_dir / sub).mkdir(parents=True, exist_ok=True)

    # 24 families: 8 dev, 12 test_id, 4 test_ood (distinct shapes/contrasts/holes/rotations)
    split_schedule = (
        [("dev", "dev")] * 8
        + [("test_id", "test")] * 12
        + [("test_ood", "test")] * 4
    )
    records: list[DatasetRecord] = []

    for i, (split, role) in enumerate(split_schedule):
        case_id = f"gp_{i + 1:03d}"
        family_id = f"gp_fam_{i + 1:03d}"
        is_ood = split == "test_ood"
        shape_kind = ["rect", "rotated_rect", "l_shape", "courtyard_hole"][i % 4]

        holes_m: list[list[tuple[float, float]]] = []
        if shape_kind == "rect":
            w_m = round(float(rng.uniform(8.0, 14.0)), 2)
            h_m = round(float(rng.uniform(6.0, 11.0)), 2)
            outer_m = _make_rect_ring(0.0, 0.0, w_m, h_m)
        elif shape_kind == "rotated_rect":
            w_m = round(float(rng.uniform(9.0, 14.0)), 2)
            h_m = round(float(rng.uniform(6.0, 10.0)), 2)
            ang = float(rng.choice([18.0, 28.0, 37.0, 52.0] if is_ood else [12.0, 25.0, 35.0]))
            outer_m = _rot_ring_mm([(0, 0), (int(w_m * 1000), 0), (int(w_m * 1000), int(h_m * 1000)), (0, int(h_m * 1000))], ang)
        elif shape_kind == "l_shape":
            w_m = round(float(rng.uniform(10.0, 15.0)), 2)
            h_m = round(float(rng.uniform(9.0, 13.0)), 2)
            outer_m = [(0.0, 0.0), (w_m, 0.0), (w_m, h_m * 0.52), (w_m * 0.55, h_m * 0.52), (w_m * 0.55, h_m), (0.0, h_m)]
        else:  # courtyard_hole
            w_m = round(float(rng.uniform(11.0, 15.0)), 2)
            h_m = round(float(rng.uniform(9.0, 12.0)), 2)
            outer_m = _make_rect_ring(0.0, 0.0, w_m, h_m)
            holes_m.append(_make_rect_ring(w_m * 0.34, h_m * 0.34, w_m * 0.64, h_m * 0.64))

        gsd = float(rng.choice([0.05, 0.08, 0.10]))
        low_contrast = is_ood or (i % 5 == 4)
        blur = float(rng.choice([1.2, 1.8]) if is_ood else rng.choice([0.0, 0.0, 0.8]))
        jpeg_q = int(rng.choice([35, 55]) if is_ood else rng.choice([70, 85, 95]))
        tex = str(rng.choice(["corrugated", "tiled", "flat"]))

        rendered = render_synthetic_roof_image(
            case_id=case_id,
            family_id=family_id,
            split=split,
            stratum=shape_kind,
            outer_ring_m=outer_m,
            holes_m=holes_m,
            gsd_m_per_px=gsd,
            seed=seed + i * 31,
            low_contrast=low_contrast,
            add_neighbor_roof=True,
            add_shadow=True,
            blur_sigma=blur,
            jpeg_quality=jpeg_q,
            texture_kind=tex,
        )

        img_ext = ".png" if rendered.media_type == "image/png" else ".jpg"
        img_rel = f"images/{case_id}{img_ext}"
        prompt_rel = f"prompts/{case_id}.json"
        trans_rel = f"transforms/{case_id}.json"
        mask_rel = f"gold/{case_id}_mask.png"
        gold_rel = f"gold/{case_id}.json"

        (out_dir / img_rel).write_bytes(rendered.image_bytes)
        (out_dir / prompt_rel).write_text(
            canonical_json([p.model_dump(mode="python") for p in rendered.prompts]), encoding="utf-8"
        )
        (out_dir / trans_rel).write_text(canonical_json(rendered.frame.model_dump(mode="python")), encoding="utf-8")
        Image.fromarray((rendered.gold_mask * 255).astype(np.uint8), mode="L").save(out_dir / mask_rel)
        (out_dir / gold_rel).write_text(
            canonical_json({
                "case_id": case_id,
                "outer_px": rendered.gold_outer_px,
                "holes_px": rendered.gold_holes_px,
                "metadata": rendered.metadata,
            }),
            encoding="utf-8",
        )
        records.append(DatasetRecord(
            dataset_id="D2_GeoRoofPromptBench_Synthetic",
            version=version,
            case_id=case_id,
            family_id=family_id,
            source_group=f"synth_renderer_{shape_kind}",
            split=split,
            data_role=role,
            origin="synthetic",
            task="prompted_cv",
            stratum=shape_kind,
            image_sha=sha256_bytes(rendered.image_bytes),
            asset_path=img_rel,
            mask_ref=mask_rel,
            transform_ref=trans_rel,
            prompt_ref=prompt_rel,
            gold_ref=gold_rel,
            license="MIT (Project-Owned Synthetic)",
            attribution="SolarOpt Independent Synthetic Roof Renderer",
            original_source_url="local://solaropt-research/georoof_promptbench",
            source_revision=f"{version}:seed={seed}",
            labels_origin="analytical_vector_rasterization_before_photometry",
            rights_status="APPROVED_SYNTHETIC",
        ))

    # 2 negative no-roof control images (separate slice, eligible=False for positive roof mean)
    for k in range(2):
        cid = f"gp_neg_{k + 1:02d}"
        fid = f"gp_neg_fam_{k + 1:02d}"
        neg = render_negative_no_roof_case(case_id=cid, family_id=fid, split="dev", seed=seed + 500 + k)
        img_rel = f"images/{cid}.jpg"
        prompt_rel = f"prompts/{cid}.json"
        trans_rel = f"transforms/{cid}.json"
        mask_rel = f"gold/{cid}_mask.png"
        gold_rel = f"gold/{cid}.json"
        (out_dir / img_rel).write_bytes(neg.image_bytes)
        (out_dir / prompt_rel).write_text(
            canonical_json([p.model_dump(mode="python") for p in neg.prompts]), encoding="utf-8"
        )
        (out_dir / trans_rel).write_text(canonical_json(neg.frame.model_dump(mode="python")), encoding="utf-8")
        Image.fromarray(neg.gold_mask, mode="L").save(out_dir / mask_rel)
        (out_dir / gold_rel).write_text(canonical_json({"case_id": cid, "metadata": neg.metadata}), encoding="utf-8")
        records.append(DatasetRecord(
            dataset_id="D2_GeoRoofPromptBench_Negatives",
            version=version,
            case_id=cid,
            family_id=fid,
            source_group="synth_negative_no_roof",
            split="dev",
            data_role="diagnostic",
            origin="synthetic",
            task="prompted_cv",
            stratum="negative_no_roof",
            image_sha=sha256_bytes(neg.image_bytes),
            asset_path=img_rel,
            mask_ref=mask_rel,
            transform_ref=trans_rel,
            prompt_ref=prompt_rel,
            gold_ref=gold_rel,
            license="MIT (Project-Owned Synthetic)",
            attribution="SolarOpt Independent Synthetic Roof Renderer",
            original_source_url="local://solaropt-research/georoof_promptbench_neg",
            source_revision=f"{version}:seed={seed}",
            labels_origin="analytical_empty_mask",
            rights_status="APPROVED_SYNTHETIC",
            eligible=False,
            exclusion_reason="negative_no_roof_control_slice",
        ))

    manifest_path = out_dir / "manifest.jsonl"
    manifest_sha = write_manifest_jsonl(manifest_path, records)
    report = verify_manifest(manifest_path)
    if not report["valid"]:
        raise RuntimeError(f"Generated GeoRoof-PromptBench manifest failed verification: {report['errors']}")

    card = (
        f"# Data Card — D2 GeoRoof-PromptBench Synthetic ({version})\n\n"
        f"- **Manifest SHA-256:** `{manifest_sha}`\n"
        f"- **Seed:** `{seed}` (NumPy PCG64)\n"
        f"- **Origin:** Synthetic rendered overhead rooftops (NOT real drone/satellite imagery; NEVER aggregate into real accuracy claims)\n"
        f"- **Positive Image Families:** 24 (`dev`=8, `test_id`=12, `test_ood`=4) covering `rect`, `rotated_rect`, `l_shape`, `courtyard_hole`.\n"
        f"- **OOD Conditions:** low contrast, JPEG Q35–55, blur sigma 1.2–1.8 px, steeper rotations.\n"
        f"- **Prompt Protocols (frozen separately from gold):** `GT_BOX` (+3 px) and `JITTER_BOX` (mild & hard).\n"
        f"- **Negative Controls (`eligible=False` for positive IoU mean):** 2 no-roof ground/road images.\n"
        f"- **Split Counts:** `{json.dumps(report['split_counts'], sort_keys=True)}`\n"
        f"- **Strata Counts:** `{json.dumps(report['strata_counts'], sort_keys=True)}`\n"
    )
    (out_dir / "DATA_CARD_GEOROOF_PROMPTBENCH.md").write_text(card, encoding="utf-8")
    return {"resumed": False, **report}
