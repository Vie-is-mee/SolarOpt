"""T11 tests: Independent 3D ray/AABB slab physics vs analytical formulas, timezone bug check, ModelChain & E11 smoke."""
from __future__ import annotations

import ast
import math
from pathlib import Path

import numpy as np
import pytest

from app.research.physics.reference import (
    Box3D,
    ReceiverPlane3D,
    ray_hits_boxes_3d,
    run_e11_physics_fidelity_benchmark,
    simulate_hourly_vs_12day_site,
    sun_direction_vector,
)

pytestmark = pytest.mark.research


def test_ray_slab_engine_has_zero_legacy_prism_projection_imports():
    """AST guard: reference.py MUST NOT import or call `_project_prism` or `shadow_polygon`."""
    src_path = Path(__file__).resolve().parents[2] / "app" / "research" / "physics" / "reference.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    forbidden = {"_project_prism", "shadow_polygon"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                assert alias.name not in forbidden, f"Forbidden import {alias.name} in reference.py"
        elif isinstance(node, ast.Name):
            assert node.id not in forbidden, f"Forbidden symbol reference {node.id} in reference.py"
        elif isinstance(node, ast.Attribute):
            assert node.attr not in forbidden, f"Forbidden attribute access {node.attr} in reference.py"


def test_ray3d_matches_exact_analytical_box_shadow_length_and_direction():
    """Analytical physics check: 2m-tall box at sun altitude 45° due south (az=180°) casts exact 2.0m shadow northward."""
    box = Box3D(x0=4.0, y0=4.0, x1=6.0, y1=6.0, z0=0.0, z1=2.0)
    # Sun at altitude=45°, azimuth=180° (due south) -> ray toward sun has dy = -cos(45°), dz = +sin(45°)
    # So shadow extends from y=6.0 to y=6.0 + 2.0/tan(45°) = 8.0 for x in [4.0, 6.0]!
    dvec = sun_direction_vector(45.0, 180.0, north_rotation_deg=0.0)
    assert math.isclose(dvec[0], 0.0, abs_tol=1e-12)
    assert math.isclose(dvec[1], -math.sqrt(0.5), rel_tol=1e-9)
    assert math.isclose(dvec[2], math.sqrt(0.5), rel_tol=1e-9)

    xs = np.array([5.0, 5.0, 5.0, 5.0, 3.5, 6.5])
    ys = np.array([6.5, 7.95, 8.05, 3.0, 7.0, 7.0])
    zs = np.zeros_like(xs)
    hits = ray_hits_boxes_3d(xs, ys, zs, dvec, [box])
    assert hits.tolist() == [True, True, False, False, False, False]

    # Tilted receiver plane check: south-facing slope at 15° (rises toward +y north) shortens northward shadow!
    plane = ReceiverPlane3D(z0=0.0, tilt_deg=15.0, azimuth_deg=180.0, north_rotation_deg=0.0, origin_x=5.0, origin_y=6.0)
    # At y=6+L, plane z = L * tan(15°); box top at y=6 is z=2.0; ray hits top edge when (2.0 - L*tan15)/L = tan45 = 1
    # => L = 2.0 / (1 + tan(15°)) = 1.57735... m -> y_edge = 7.57735 m!
    y_edge = 6.0 + 2.0 / (1.0 + math.tan(math.radians(15.0)))
    test_y = np.array([y_edge - 0.02, y_edge + 0.02])
    test_x = np.array([5.0, 5.0])
    test_z = plane.z_at(test_x, test_y)
    hits_slope = ray_hits_boxes_3d(test_x, test_y, test_z, dvec, [box])
    assert hits_slope.tolist() == [True, False]


def test_explicit_timezone_fixes_exeter_check_hours_and_modelchain_poa_matches_reference():
    weather_path = Path(__file__).resolve().parents[1] / "fixtures" / "weather_hcmc.json"
    # 1. HCMC with pinned PVGIS TMY: ModelChain POA must match our 8760h transposition within <0.2%, no double PR!
    hcmc = simulate_hourly_vs_12day_site(
        site_id="hcmc_unit", latitude=10.7769, longitude=106.7009, timezone_name="Asia/Ho_Chi_Minh",
        tilt_deg=15.0, azimuth_deg=180.0, pinned_weather_json=weather_path,
    )
    assert hcmc["evidence_kind"] == "SIMULATED_REFERENCE"
    # Matched isotropic transposition between ModelChain and our 8760h reference must agree to < 0.01%!
    assert abs(hcmc["modelchain_vs_ref_poa_rel_err_pct"]) < 0.01
    assert 0.60 < hcmc["modelchain_effective_pr"] < 0.95
    assert hcmc["check_hours_dark_bug_count_legacy_tz"] == 0

    # 2. Exeter UK: after F14 longitude-derived timezone fix, energy._sky uses UTC+0 so CHECK_HOURS
    #    match Europe/London standard time with 0 dark-instant bugs and < 0.01° altitude MAE!
    exeter = simulate_hourly_vs_12day_site(
        site_id="exeter_unit", latitude=50.7184, longitude=-3.5339, timezone_name="Europe/London",
        tilt_deg=30.0, azimuth_deg=180.0, pinned_weather_json=None,
    )
    assert exeter["check_hours_altitude_mae_deg_legacy_tz"] < 0.01
    assert exeter["check_hours_dark_bug_count_legacy_tz"] == 0

    # 3. Verify site_timezone_name & site_utc_offset_hours across Vietnam + global sites
    from app.services.energy import site_timezone_name, site_utc_offset_hours
    assert site_utc_offset_hours(106.7009) == 7 and site_timezone_name(106.7009) == "Etc/GMT-7"
    assert site_utc_offset_hours(105.85) == 7
    assert site_utc_offset_hours(-3.5339) == 0 and site_timezone_name(-3.5339) == "UTC"
    assert site_utc_offset_hours(139.69) == 9 and site_timezone_name(139.69) == "Etc/GMT-9"
    assert site_utc_offset_hours(-122.42) == -8 and site_timezone_name(-122.42) == "Etc/GMT+8"


def test_e11_physics_fidelity_benchmark_runs_offline_and_persists_artifacts(tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[3]
    out_dir = tmp_path / "e11_smoke"
    summary = run_e11_physics_fidelity_benchmark(repo_root, out_dir, resolutions_m=(0.10, 0.20))
    assert summary["reference_scope"] == "SIMULATED_REFERENCE_NOT_FIELD_METERED"
    assert (out_dir / "rows.csv").exists()
    assert (out_dir / "temporal_rows.csv").exists()
    assert (out_dir / "summary.json").exists()
    assert (out_dir / "run_manifest.json").exists()
    # 10 cm raster MAE against 3D ray-slab reference should be small (< 2.5 percentage points of loss)
    assert summary["shadow_resolution_vs_ray3d_summary"]["by_resolution"]["10cm"]["mae_loss_pct_pts"] < 2.5
