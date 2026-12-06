"""T01 & T02 contract, registry, topology, and geospatial transform tests."""
from __future__ import annotations

import io
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageOps
from pydantic import ValidationError

from app.research.contracts import (
    AssetRef,
    Calibration,
    CandidatePanel,
    CandidateUniverse,
    CheckItem,
    ControlPointPair,
    DesignRules,
    MaskResult,
    ObstacleSpec,
    PixelFrame,
    PromptPoint,
    PromptSpec,
    ResearchPanelSpec,
    RoofFaceSpec,
    RoofGeometry,
    RunManifest,
    SceneSnapshot,
    SolveResult,
    VerificationReport,
    WeatherRef,
    canonical_candidate_id,
    canonical_json,
    sha256_canonical,
)
from app.research.cv.transforms import (
    apply_affine,
    apply_homography,
    compose_affine,
    crop_affine,
    exif_orientation_affine,
    fit_measured_similarity,
    fit_planar_homography,
    frame_model_to_raw,
    frame_raw_to_model,
    geotiff_pixel_to_geo_affine,
    invert_affine,
    letterbox_affine,
    pixel_centers_to_edges,
    pixel_edges_to_index,
    plane_slopes,
    plane_z,
    read_geotiff_frame,
    safe_decode_image_bytes,
)
from app.research.registry import (
    DatasetRecord,
    load_manifest_jsonl,
    run_doctor,
    safe_resolve_under,
    verify_manifest,
    write_manifest_jsonl,
)

pytestmark = pytest.mark.research


def _sample_calibration(mode="ORTHO_AFFINE", confirmation_state="SYNTHETIC_GROUND_TRUTH") -> Calibration:
    if mode == "UNSCALED":
        return Calibration(calibration_id="cal_u", mode="UNSCALED", confirmation_state=confirmation_state)
    return Calibration(
        calibration_id="cal_1",
        mode=mode,
        scale_m_per_px=0.1,
        confirmation_state=confirmation_state,
        source="SYNTHETIC_ORACLE",
    )


def _sample_weather() -> WeatherRef:
    return WeatherRef(
        weather_id="w_hcmc",
        latitude=10.7769,
        longitude=106.7009,
        timezone_name="Asia/Ho_Chi_Minh",
        utc_offset_hours=7.0,
        source="PVGIS TMY",
        source_version="v5.3",
        radiation_db="PVGIS-ERA5",
        data_sha256="a" * 64,
        period_label="2005-2023",
        rights_status="APPROVED_LOCAL_OFFLINE",
    )


def _sample_geometry(calibration: Calibration | None = None, confirmation_state="SYNTHETIC_GROUND_TRUTH") -> RoofGeometry:
    cal = calibration or _sample_calibration()
    outer = [(0.0, 0.0), (12.0, 0.0), (12.0, 8.0), (0.0, 8.0)]
    return RoofGeometry(
        geometry_id="geom_1",
        calibration=cal,
        outer_rings_m=[outer],
        faces=[RoofFaceSpec(face_id="base", outer_ring_m=outer, confirmed=True)],
        confirmation_state=confirmation_state,
    )


# ---------------------------------------------------------------------------
# Canonical JSON, Hashing, Strict Contract Tests
# ---------------------------------------------------------------------------
def test_canonical_json_normalizes_negative_zero_and_forbids_nonfinite():
    assert canonical_json({"b": -0.0, "a": 1.0}) == '{"a":1.0,"b":0.0}'
    assert sha256_canonical({"x": -0.0}) == sha256_canonical({"x": 0.0})
    with pytest.raises(ValueError, match="Non-finite"):
        canonical_json({"x": float("nan")})
    with pytest.raises(ValueError, match="Non-finite"):
        canonical_json({"x": float("inf")})
    with pytest.raises(ValueError, match="timezone-aware"):
        canonical_json({"ts": datetime(2026, 12, 6, 12, 0, 0)})


def test_contracts_reject_unknown_fields_and_nonfinite_values():
    with pytest.raises(ValidationError):
        DesignRules(budget_vnd=10_000_000, unknown_field=123)
    with pytest.raises(ValidationError):
        DesignRules(budget_vnd=10_000_000, setback_m=float("nan"))
    with pytest.raises(ValidationError):
        ResearchPanelSpec(spec_revision="r1", width_m=1.1, height_m=2.2, power_w=580, price_vnd=0)


def test_unknown_scale_cannot_become_confirmed_metric_geometry():
    with pytest.raises(ValidationError, match="UNSCALED"):
        Calibration(calibration_id="c", mode="UNSCALED", confirmation_state="ENGINEER_CONFIRMED")
    with pytest.raises(ValidationError, match="UNSCALED"):
        Calibration(calibration_id="c", mode="UNSCALED", scale_m_per_px=0.05)
    unscaled = Calibration(calibration_id="c", mode="UNSCALED", confirmation_state="UNCONFIRMED_DRAFT")
    with pytest.raises(ValidationError, match="calibrated"):
        _sample_geometry(calibration=unscaled, confirmation_state="UNCONFIRMED_DRAFT")
    unconfirmed_cal = _sample_calibration(confirmation_state="UNCONFIRMED_DRAFT")
    with pytest.raises(ValidationError, match="ENGINEER_CONFIRMED"):
        _sample_geometry(calibration=unconfirmed_cal, confirmation_state="ENGINEER_CONFIRMED")


def test_roof_geometry_rejects_invalid_topology_holes_and_unconfirmed_tops():
    cal = _sample_calibration()
    # Self-intersecting bowtie outer ring
    with pytest.raises(ValidationError, match="topologically invalid"):
        RoofGeometry(
            geometry_id="bad_bowtie",
            calibration=cal,
            outer_rings_m=[[(0, 0), (10, 10), (10, 0), (0, 10)]],
            faces=[RoofFaceSpec(face_id="f0", outer_ring_m=[(0, 0), (10, 0), (10, 10), (0, 10)])],
        )
    # Hole outside outer ring
    outer = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    with pytest.raises(ValidationError, match="inside"):
        RoofGeometry(
            geometry_id="bad_hole",
            calibration=cal,
            outer_rings_m=[outer],
            holes_m=[[(11.0, 1.0), (13.0, 1.0), (13.0, 3.0), (11.0, 3.0)]],
            faces=[RoofFaceSpec(face_id="f0", outer_ring_m=outer)],
        )
    # Overlapping holes
    with pytest.raises(ValidationError, match="overlaps"):
        RoofGeometry(
            geometry_id="overlap_holes",
            calibration=cal,
            outer_rings_m=[outer],
            holes_m=[
                [(2.0, 2.0), (5.0, 2.0), (5.0, 5.0), (2.0, 5.0)],
                [(4.0, 4.0), (7.0, 4.0), (7.0, 7.0), (4.0, 7.0)],
            ],
            faces=[RoofFaceSpec(face_id="f0", outer_ring_m=outer)],
        )
    # Unconfirmed top_installable obstacle from non-synthetic source
    with pytest.raises(ValidationError, match="top_confirmed"):
        ObstacleSpec(
            obstacle_id="obs1",
            footprint_m=[(1.0, 1.0), (3.0, 1.0), (3.0, 3.0), (1.0, 3.0)],
            height_m=2.0,
            top_installable=True,
            top_confirmed=False,
            source="ASSUMED",
        )


def test_scene_snapshot_monotonic_revision_and_hash_separation():
    geom = _sample_geometry()
    panel = ResearchPanelSpec(spec_revision="p1", width_m=1.134, height_m=2.278, power_w=580, price_vnd=2_650_000)
    rules = DesignRules(budget_vnd=50_000_000)
    w = _sample_weather()

    s1 = SceneSnapshot(project_scope="proj1", project_name="Name A", revision=1, geometry=geom, panel_spec=panel, rules=rules, weather_ref=w)
    s2 = SceneSnapshot(project_scope="proj1", project_name="Name B", revision=2, previous_revision=1, geometry=geom, panel_spec=panel, rules=rules, weather_ref=w)
    assert s1.identity_hash != s2.identity_hash
    assert s1.compute_hash == s2.compute_hash  # display name change does not alter compute hash

    # Stale / non-monotonic revision rejected
    with pytest.raises(ValidationError, match="monotonically"):
        SceneSnapshot(project_scope="proj1", revision=2, previous_revision=2, geometry=geom, panel_spec=panel, rules=rules, weather_ref=w)


def test_prompt_spec_full_tile_forbids_gt_box_and_computes_hash():
    with pytest.raises(ValidationError, match="FULL_TILE"):
        PromptSpec(
            case_id="c1", instance_id="i1", frame_id="f1", protocol="FULL_TILE",
            box_xyxy_px=(10.0, 10.0, 50.0, 50.0), generation_source="test", seed=1,
        )
    p = PromptSpec(
        case_id="c1", instance_id="i1", frame_id="f1", protocol="GT_BOX",
        box_xyxy_px=(10.0, 10.0, 50.0, 50.0), points=[PromptPoint(x_px=25.0, y_px=25.0, label=1)],
        generation_source="test", seed=1,
    )
    assert len(p.prompt_hash) == 64


def test_solver_and_verifier_contract_guards():
    with pytest.raises(ValidationError, match="gap=0"):
        SolveResult(
            arm_id="L2_greedy", raw_status="GREEDY_HEURISTIC", scope="FINITE_CONFLICT_UNIVERSE",
            chosen_ids=["c1"], panel_count=1, energy_centi_kwh=100, annual_energy_kwh=1.0,
            panel_only_cost_vnd=100, bound_kind="NONE", relative_gap=0.0,
            solver_backend="python", elapsed_wall_ms=1.0, universe_sha="a" * 64,
        )
    with pytest.raises(ValidationError, match="valid_in_scope"):
        VerificationReport(
            verifier_lane="independent_verifier", scene_compute_hash="a" * 64, revision=1,
            solver_scope="FINITE_CONFLICT_UNIVERSE", valid_in_scope=True, hard_failure_count=1,
            checks=[CheckItem(check_id="budget", status="FAIL", detail="over budget")],
            recomputed_panel_count=1, recomputed_energy_centi_kwh=100,
            recomputed_annual_energy_kwh=1.0, recomputed_cost_vnd=100,
        )


# ---------------------------------------------------------------------------
# Geospatial & Image Transform Roundtrip Tests (<= 1e-6 px)
# ---------------------------------------------------------------------------
def test_rectangular_crop_letterbox_affine_roundtrip_under_1e_6_px():
    w, h = 1920, 1080
    c_mat = crop_affine(137, 89)
    lb_mat, scale, pad_x, pad_y = letterbox_affine(720, 480, 1024, 1024)
    full = compose_affine(lb_mat, c_mat)
    inv = invert_affine(full)

    # Test 4 corners + interior pixel centers
    pts = np.array([
        [0.0, 0.0], [w, 0.0], [w, h], [0.0, h],
        [137.5, 89.5], [500.25, 310.75], [856.5, 568.5],
    ], dtype=np.float64)
    mapped = apply_affine(full, pts)
    back = apply_affine(inv, mapped)
    max_err = float(np.max(np.abs(back - pts)))
    assert max_err <= 1e-6


@pytest.mark.parametrize("orientation", [1, 2, 3, 4, 5, 6, 7, 8])
def test_all_exif_orientations_match_pil_transpose_and_roundtrip(orientation: int):
    # Create distinct asymmetric marker image (width=32, height=20)
    raw_w, raw_h = 32, 20
    arr = np.zeros((raw_h, raw_w, 3), dtype=np.uint8)
    # Put a single bright marker at raw pixel index (i=5, j=3) -> center (5.5, 3.5)
    arr[3, 5] = [255, 128, 64]
    img = Image.fromarray(arr, mode="RGB")
    exif = img.getexif()
    exif[274] = orientation
    buf = io.BytesIO()
    img.save(buf, format="PNG", exif=exif)

    decoded = safe_decode_image_bytes(buf.getvalue(), frame_id=f"exif_{orientation}")
    assert decoded.frame.exif_orientation_applied == orientation

    # Verify marker center maps to exact oriented pixel
    m_fwd = frame_raw_to_model(decoded.frame)
    m_inv = frame_model_to_raw(decoded.frame)
    raw_center = pixel_centers_to_edges(np.array([[5.0, 3.0]]))
    orient_center = apply_affine(m_fwd, raw_center)
    oi, oj = pixel_edges_to_index(orient_center)[0]
    assert tuple(decoded.rgb[oj, oi].tolist()) == (255, 128, 64)

    # Exact inverse roundtrip <= 1e-6 px
    back = apply_affine(m_inv, orient_center)
    assert float(np.max(np.abs(back - raw_center))) <= 1e-6


def test_safe_decode_rejects_decompression_bomb_and_oversized_bytes():
    # Oversized bytes rejected before opening
    with pytest.raises(ValueError, match="exceeds limit"):
        safe_decode_image_bytes(b"x" * 1024, frame_id="too_big", max_bytes=512)
    # Pixel count exceeding cap rejected before full decode
    img = Image.new("RGB", (200, 200), color=(10, 20, 30))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    with pytest.raises(ValueError, match="decompression cap"):
        safe_decode_image_bytes(buf.getvalue(), frame_id="bomb", max_pixels=10_000)


def test_geotiff_rotated_and_standard_affine_roundtrip():
    # Rotated ModelTransformation (30° rotation, 0.2 m GSD)
    theta = math.radians(30.0)
    gsd = 0.2
    mt = np.array([
        [gsd * math.cos(theta), -gsd * math.sin(theta), 0.0, 500000.0],
        [gsd * math.sin(theta), gsd * math.cos(theta), 0.0, 1200000.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ])
    aff, epsg = geotiff_pixel_to_geo_affine({"ModelTransformation": mt.flatten().tolist(), "ProjectedCSTypeGeoKey": 32648})
    assert epsg == 32648
    inv = invert_affine(aff)
    pts = np.array([[0.0, 0.0], [100.5, 200.5], [1920.0, 1080.0]])
    geo = apply_affine(aff, pts)
    back = apply_affine(inv, geo)
    assert float(np.max(np.abs(back - pts))) <= 1e-6

    # Verify against actual pinned local Nacala GeoTIFF if present
    nacala_tif = Path(__file__).resolve().parents[3] / "data" / "public" / "nacala" / "01.tif"
    if nacala_tif.exists():
        frame = read_geotiff_frame(nacala_tif, frame_id="nacala_01")
        assert frame.crs_epsg == 4326
        assert frame.pixel_to_geo is not None
        inv_n = invert_affine(frame.pixel_to_geo)
        back_n = apply_affine(inv_n, apply_affine(frame.pixel_to_geo, pts))
        assert float(np.max(np.abs(back_n - pts))) <= 1e-6


def test_similarity_recovers_isotropic_transform_and_rejects_anisotropic_stretch():
    # True world = 0.05 m/px, rotated 25° CCW after y-flip + translation (10, 20)
    scale = 0.05
    ang = math.radians(25.0)
    rot = np.array([[math.cos(ang), -math.sin(ang)], [math.sin(ang), math.cos(ang)]])
    flip = np.array([[1.0, 0.0], [0.0, -1.0]])
    true_mat = np.hstack([scale * (rot @ flip), np.array([[10.0], [20.0]])])

    img_pts = np.array([[0.0, 0.0], [200.0, 0.0], [200.0, 100.0], [50.0, 80.0]])
    wld_pts = apply_affine(true_mat, img_pts)

    pairs = [
        ControlPointPair(image_xy_px=tuple(img_pts[i]), world_xy_m=tuple(wld_pts[i]), role="control" if i < 3 else "independent_check")
        for i in range(4)
    ]
    cal = fit_measured_similarity(pairs, calibration_id="sim_ok", max_check_rmse_m=1e-4)
    assert cal.scale_m_per_px == pytest.approx(scale, rel=1e-9)
    assert cal.check_residual_rmse_m <= 1e-9

    # Anisotropically stretched check point must be rejected!
    bad_pairs = list(pairs[:3]) + [
        ControlPointPair(image_xy_px=tuple(img_pts[3]), world_xy_m=(wld_pts[3, 0] + 1.5, wld_pts[3, 1]), role="independent_check")
    ]
    with pytest.raises(ValueError, match="Independent check residual"):
        fit_measured_similarity(bad_pairs, calibration_id="sim_bad", max_check_rmse_m=0.25)


def test_homography_roundtrip_and_rejects_collinear_or_offplane():
    true_h = np.array([
        [0.04, 0.005, 1.0],
        [-0.003, -0.045, 12.0],
        [0.0002, -0.0001, 1.0],
    ])
    img_pts = np.array([[10.0, 10.0], [310.0, 20.0], [290.0, 220.0], [20.0, 210.0], [150.0, 110.0]])
    wld_pts = apply_homography(true_h, img_pts)
    pairs = [
        ControlPointPair(image_xy_px=tuple(img_pts[i]), world_xy_m=tuple(wld_pts[i]), role="control" if i < 4 else "independent_check")
        for i in range(5)
    ]
    cal = fit_planar_homography(pairs, calibration_id="hom_ok", max_check_rmse_m=1e-4)
    assert cal.check_residual_rmse_m <= 1e-8

    # Collinear control points rejected
    collinear = [
        ControlPointPair(image_xy_px=(float(i * 10), float(i * 10)), world_xy_m=(float(i), float(i)), role="control")
        for i in range(4)
    ] + [ControlPointPair(image_xy_px=(5.0, 20.0), world_xy_m=(1.0, 4.0), role="independent_check")]
    with pytest.raises(ValueError, match="collinear"):
        fit_planar_homography(collinear, calibration_id="hom_collinear")

    # Off-plane holdout rejected
    bad_holdout = list(pairs[:4]) + [
        ControlPointPair(image_xy_px=(150.0, 110.0), world_xy_m=(wld_pts[4, 0] + 2.0, wld_pts[4, 1]), role="independent_check")
    ]
    with pytest.raises(ValueError, match="holdout residual"):
        fit_planar_homography(bad_holdout, calibration_id="hom_offplane", max_check_rmse_m=0.25)


def test_3d_plane_math_matches_legacy_geometry_service():
    from app.schemas import ProjectConfig
    from app.services.geometry import Surface, surface_z
    from shapely.geometry import box

    for tilt, az, north in [(0.0, 180.0, 0.0), (15.0, 180.0, 0.0), (20.0, 135.0, 30.0), (25.0, 310.0, 90.0)]:
        cfg = ProjectConfig(roof_width_m=12, roof_height_m=8, roof_elevation_m=6.0, roof_tilt_deg=tilt, roof_azimuth_deg=az, north_rotation_deg=north)
        surf = Surface("s", "s", box(0, 0, 12, 8), 6.0, tilt, az, origin_x=2.0, origin_y=3.0)
        for x, y in [(0.0, 0.0), (5.5, 4.2), (11.0, 7.5)]:
            expected = surface_z(surf, x, y, cfg)
            actual = plane_z(x, y, z0=6.0, x0=2.0, y0=3.0, tilt_deg=tilt, azimuth_deg=az, north_rotation_deg=north)
            assert actual == pytest.approx(expected, abs=1e-12)


# ---------------------------------------------------------------------------
# Registry, Path Security, Split-Leakage & Doctor Tests
# ---------------------------------------------------------------------------
def test_registry_denies_traversal_split_leakage_and_unapproved_rights(tmp_path: Path):
    with pytest.raises(ValueError, match="Unsafe relative path"):
        safe_resolve_under(tmp_path, "../outside.json")
    with pytest.raises(ValueError, match="Unsafe relative path"):
        safe_resolve_under(tmp_path, "/etc/passwd")

    (tmp_path / "g1.json").write_text("{}", encoding="utf-8")
    r1 = DatasetRecord(
        dataset_id="d1", version="v1", case_id="c1", family_id="fam_01", source_group="synth",
        split="dev", data_role="dev", origin="synthetic", task="roof_geometry_opt",
        geometry_ref="g1.json", gold_ref="g1.json", license="MIT", attribution="test",
        original_source_url="local://synthetic", source_revision="v1", labels_origin="oracle",
        rights_status="APPROVED_SYNTHETIC",
    )
    # Strip labels removes gold_ref/mask_ref
    stripped = r1.strip_labels_for_inference()
    assert stripped["gold_ref"] is None and stripped["mask_ref"] is None

    # Same family across two splits must fail verify_manifest
    r2 = r1.model_copy(update={"case_id": "c2", "split": "test_id", "data_role": "test"})
    manifest = tmp_path / "manifest.jsonl"
    write_manifest_jsonl(manifest, [r1, r2])
    report = verify_manifest(manifest)
    assert not report["valid"]
    assert any("Family split leakage" in e for e in report["errors"])


def test_offline_doctor_reports_cpu_ready_without_network():
    repo_root = Path(__file__).resolve().parents[3]
    info = run_doctor(repo_root, offline=True)
    assert info["offline"] is True
    assert info["p0_cpu_ready"] is True
    assert info["core_packages"]["cv2"] is not None
    assert info["core_packages"]["ortools"] is not None
    assert info["core_packages"]["shapely"] is not None
    assert info["core_packages"]["pvlib"] is not None
    assert info["local_assets"]["d0_exeter_osm"]["ready"] is True
    assert info["local_assets"]["d4_weather_hcmc"]["ready"] is True
