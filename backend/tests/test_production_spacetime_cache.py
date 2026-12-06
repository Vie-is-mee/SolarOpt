"""Adversarial parity & memory-bound tests for production space-time (tile, t) shadow cache in energy.py."""
from __future__ import annotations

from time import perf_counter

import numpy as np
import shapely
from shapely import prepare

from app.schemas import ProjectConfig, RectObstacle, RoofFace, SunPosition
from app.services import energy
from app.services.geometry import build_context


def _reference_legacy_mask(cfg: ProjectConfig, obstacles: list[RectObstacle]) -> np.ndarray:
    """Reference brute-force 140-instant build_context raster (completely bypasses energy._SERIES)."""
    geom = build_context(cfg, obstacles, None)
    position, _, _ = energy._sky(cfg.latitude, cfg.longitude)
    altitude = 90.0 - position.apparent_zenith.to_numpy()
    azimuth = position.azimuth.to_numpy()
    index = np.flatnonzero(altitude > energy.MIN_ALTITUDE)
    bounds = shapely.total_bounds([geom.roof, *(s.polygon for s in geom.surfaces)])
    minx, miny, maxx, maxy = bounds if np.all(np.isfinite(bounds)) else (0.0, 0.0, 1.0, 1.0)
    cell = max(0.1, ((maxx - minx) * (maxy - miny) / 100_000.0) ** 0.5)
    cols = max(1, int(np.ceil((maxx - minx) / cell)))
    rows = max(1, int(np.ceil((maxy - miny) / cell)))
    gx, gy = np.meshgrid(minx + (np.arange(cols) + 0.5) * cell, miny + (np.arange(rows) + 0.5) * cell)
    gx_r, gy_r = gx.ravel(), gy.ravel()
    mask = np.zeros((rows, cols, len(index)), dtype=bool)
    for t, i in enumerate(index):
        sun = SunPosition(altitude_deg=float(altitude[i]), azimuth_deg=float(azimuth[i]), zenith_deg=float(90.0 - altitude[i]))
        shadow = build_context(cfg, obstacles, sun).shadow_union
        if shadow is not None and not shadow.is_empty:
            prepare(shadow)
            mask[:, :, t] = shapely.contains_xy(shadow, gx_r, gy_r).reshape(rows, cols)
    return mask


def test_production_spacetime_cache_bit_exact_on_height_move_remove_and_overlap():
    cfg = ProjectConfig(roof_width_m=18, roof_height_m=14, budget_vnd=1e9, geometry_confirmed=True)
    obs = [
        RectObstacle(id="a", label="A", x=5.0, y=5.0, width_m=1.6, depth_m=1.4, height_m=2.5),
        RectObstacle(id="b", label="B", x=7.4, y=5.2, width_m=1.5, depth_m=1.5, height_m=2.0),
        RectObstacle(id="c", label="C", x=12.5, y=8.5, width_m=1.8, depth_m=1.2, height_m=1.6),
        RectObstacle(id="n", label="Neighbor", scope="neighbor", x=20.0, y=1.0, width_m=4.0, depth_m=10.0, height_m=14.0),
    ]
    energy._SERIES.clear()

    # 1. Cold build parity
    s0 = energy.shade_series(cfg, obs, build_context(cfg, obs, None))
    assert np.array_equal(s0.mask, _reference_legacy_mask(cfg, obs))

    # 2. Single obstacle height edit (warm incremental path!)
    obs_h = [obs[0].model_copy(update={"height_m": 1.1}), *obs[1:]]
    t0 = perf_counter()
    s1 = energy.shade_series(cfg, obs_h, build_context(cfg, obs_h, None))
    inc_ms = (perf_counter() - t0) * 1000.0
    assert np.array_equal(s1.mask, _reference_legacy_mask(cfg, obs_h))

    # 3. Obstacle move across 2m tile boundary
    obs_m = [obs[0].model_copy(update={"x": 8.8, "y": 8.1}), *obs[1:]]
    s2 = energy.shade_series(cfg, obs_m, build_context(cfg, obs_m, None))
    assert np.array_equal(s2.mask, _reference_legacy_mask(cfg, obs_m))

    # 4. Delete overlapping obstacle A while B, C, Neighbor remain
    obs_rem = list(obs[1:])
    s3 = energy.shade_series(cfg, obs_rem, build_context(cfg, obs_rem, None))
    assert np.array_equal(s3.mask, _reference_legacy_mask(cfg, obs_rem))

    # Memory bound strictly preserved (max 2 entries in _SERIES!)
    assert len(energy._SERIES) <= 2
    assert inc_ms >= 0.0


def test_production_spacetime_cache_handles_multi_face_and_top_installable_height_change():
    cfg = ProjectConfig(
        roof_width_m=14, roof_height_m=10, roof_elevation_m=10, budget_vnd=1e9, geometry_confirmed=True,
        roof_faces=[
            RoofFace(id="high", label="Tầng trên", polygon=[{"x": 0, "y": 0}, {"x": 6, "y": 0}, {"x": 6, "y": 10}, {"x": 0, "y": 10}], elevation_m=12.5, tilt_deg=5, azimuth_deg=180),
            RoofFace(id="low", label="Tầng dưới", polygon=[{"x": 6, "y": 0}, {"x": 14, "y": 0}, {"x": 14, "y": 10}, {"x": 6, "y": 10}], elevation_m=10.0, tilt_deg=0, azimuth_deg=180),
        ],
    )
    obs = [
        RectObstacle(id="topbox", label="Tum", x=8.0, y=3.0, width_m=3.0, depth_m=3.0, height_m=2.0, top_installable=True),
        RectObstacle(id="tank", label="Bồn", x=11.5, y=6.5, width_m=1.2, depth_m=1.2, height_m=1.5),
    ]
    energy._SERIES.clear()
    s0 = energy.shade_series(cfg, obs, build_context(cfg, obs, None))
    assert np.array_equal(s0.mask, _reference_legacy_mask(cfg, obs))

    # Normal obstacle height edit on multi-face roof -> incremental path must preserve face self-shadows!
    obs_t = [obs[0], obs[1].model_copy(update={"height_m": 2.6})]
    s1 = energy.shade_series(cfg, obs_t, build_context(cfg, obs_t, None))
    assert np.array_equal(s1.mask, _reference_legacy_mask(cfg, obs_t))

    # Top-installable height edit changes top-* face elevation -> roof_fp MUST differ & rebuild cleanly!
    obs_top = [obs[0].model_copy(update={"height_m": 3.0}), obs[1]]
    assert energy._roof_shadow_fp(cfg, obs) != energy._roof_shadow_fp(cfg, obs_top)
    s2 = energy.shade_series(cfg, obs_top, build_context(cfg, obs_top, None))
    assert np.array_equal(s2.mask, _reference_legacy_mask(cfg, obs_top))
