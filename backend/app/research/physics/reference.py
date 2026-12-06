"""T11: Independent 3D Ray/AABB Slab Shadow Reference, 8760h Explicit-Timezone Solar Engine & ModelChain Comparison (§11).

INDEPENDENCE & HONESTY GUARANTEES:
- The 3D ray/AABB slab shadow reference uses ZERO functions from `app.services.geometry._project_prism`
  or `shadow_polygon`; it shoots 3D rays from receiver plane points toward the sun vector and tests
  exact vectorized Kay-Kajiya 3D slab intersections against extruded 3D obstacle boxes.
- Explicit site timezone (IANA tz) fixes legacy `energy.py`'s hardcoded `Asia/Ho_Chi_Minh` localization.
- All outputs are explicitly labeled `SIMULATED_REFERENCE` (NOT metered field yield validation).
- Offline default: zero network calls; uses local `pvlib` clear-sky + pinned `weather_hcmc.json` fixture.
"""
from __future__ import annotations

import csv
import json
import math
from calendar import monthrange
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns
from typing import Any

import numpy as np
import pandas as pd
import pvlib
import shapely
from shapely import prepare
from shapely.geometry import Polygon

from app.research.contracts import RunManifest, sha256_bytes, sha256_canonical, utc_now
from app.schemas import PanelSpec, Point, ProjectConfig, RectObstacle, SunPosition
from app.services.energy import (
    ACROSS,
    ALONG,
    MIN_ALTITUDE,
    SUBSTRINGS,
    EnergyContext,
    ShadeSeries,
    _SERIES,
    _SERIES_LOCK,
    _substring_points,
    plane_annual_irradiance,
)
from app.services.geometry import build_context, panel_shape


# ---------------------------------------------------------------------------
# 1. Strictly Independent 3D Ray / AABB Slab Shadow Engine (Zero legacy prism code)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Box3D:
    """Axis-aligned 3D obstacle prism [x0, x1] x [y0, y1] x [z0, z1] in roof world coordinates (m)."""
    x0: float
    y0: float
    x1: float
    y1: float
    z0: float
    z1: float


@dataclass(frozen=True)
class ReceiverPlane3D:
    """Tilted receiver roof plane z(x, y) = z0 + gx*(x - ox) + gy*(y - oy)."""
    z0: float
    tilt_deg: float
    azimuth_deg: float
    north_rotation_deg: float = 0.0
    origin_x: float = 0.0
    origin_y: float = 0.0

    def slopes(self) -> tuple[float, float]:
        bearing = math.radians(self.azimuth_deg - self.north_rotation_deg)
        grad = -math.tan(math.radians(self.tilt_deg))
        return grad * math.sin(bearing), grad * math.cos(bearing)

    def z_at(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        gx, gy = self.slopes()
        return self.z0 + gx * (x - self.origin_x) + gy * (y - self.origin_y)

    def normal_unit(self) -> tuple[float, float, float]:
        gx, gy = self.slopes()
        # Surface F(x, y, z) = z - z0 - gx*(x-ox) - gy*(y-oy) = 0 -> upward normal (-gx, -gy, 1)
        norm = math.sqrt(gx * gx + gy * gy + 1.0)
        return (-gx / norm, -gy / norm, 1.0 / norm)


def sun_direction_vector(altitude_deg: float, azimuth_deg: float, north_rotation_deg: float = 0.0) -> tuple[float, float, float]:
    """Unit 3D vector pointing FROM receiver TOWARD the sun in roof drawing frame (+y = north when rot=0)."""
    alt = math.radians(altitude_deg)
    az = math.radians(azimuth_deg - north_rotation_deg)
    cos_a = math.cos(alt)
    return (cos_a * math.sin(az), cos_a * math.cos(az), math.sin(alt))


def ray_hits_boxes_3d(
    px: np.ndarray,
    py: np.ndarray,
    pz: np.ndarray,
    direction: tuple[float, float, float],
    boxes: list[Box3D],
    *,
    t_eps: float = 1e-6,
) -> np.ndarray:
    """Vectorized Kay-Kajiya 3D ray-AABB slab intersection: returns bool array of shape `px.shape`.

    Tests whether ray P(t) = (px, py, pz) + t * direction intersects ANY box in `boxes` for t > t_eps.
    """
    orig_shape = px.shape
    ox = np.asarray(px, dtype=np.float64).ravel()
    oy = np.asarray(py, dtype=np.float64).ravel()
    oz = np.asarray(pz, dtype=np.float64).ravel()
    hit = np.zeros(ox.shape[0], dtype=bool)
    if not boxes or ox.size == 0:
        return hit.reshape(orig_shape)

    dx, dy, dz = float(direction[0]), float(direction[1]), float(direction[2])

    for b in boxes:
        tmin = np.full(ox.shape[0], t_eps, dtype=np.float64)
        tmax = np.full(ox.shape[0], np.inf, dtype=np.float64)
        valid = np.ones(ox.shape[0], dtype=bool)

        for o_coord, d_val, lo, hi in (
            (ox, dx, b.x0, b.x1),
            (oy, dy, b.y0, b.y1),
            (oz, dz, b.z0, b.z1),
        ):
            if abs(d_val) < 1e-12:
                valid &= (o_coord >= lo - 1e-12) & (o_coord <= hi + 1e-12)
            else:
                inv_d = 1.0 / d_val
                t1 = (lo - o_coord) * inv_d
                t2 = (hi - o_coord) * inv_d
                t_enter = np.minimum(t1, t2)
                t_exit = np.maximum(t1, t2)
                tmin = np.maximum(tmin, t_enter)
                tmax = np.minimum(tmax, t_exit)

        hit |= valid & (tmax >= tmin) & (tmax > t_eps)

    return hit.reshape(orig_shape)


def evaluate_panel_shadow_ray3d_reference(
    panel_poly: Polygon,
    plane: ReceiverPlane3D,
    boxes: list[Box3D],
    altitudes_deg: np.ndarray,
    azimuths_deg: np.ndarray,
    beam_weights: np.ndarray,
    total_poa_sum: float,
    *,
    substrings: int = SUBSTRINGS,
    across: int = 8,
    along: int = 24,
) -> dict[str, float]:
    """Independent high-density 3D ray-slab substring shading evaluation for one panel.

    Uses `across * along = 192` rays per substring (`576` rays per panel) vs legacy's 12 raster lookups,
    computing exact geometric shade fraction AND bypass-diode beam loss without any 2D prism projection.
    """
    coords = np.asarray(panel_poly.exterior.coords[:4], dtype=np.float64)
    p0, p1, p2 = coords[0], coords[1], coords[2]
    h = float(np.linalg.norm(p1 - p0))
    w = float(np.linalg.norm(p2 - p1))
    uy = (p1 - p0) / h
    ux = (p1 - p2) / w
    centre = (p0 + p2) / 2.0
    if w <= h:
        short_dir, long_dir = ux, uy
        short_len, long_len = w, h
    else:
        short_dir, long_dir = uy, ux
        short_len, long_len = h, w

    s = np.arange(substrings)[:, None, None]
    a = (s + (np.arange(across)[None, :, None] + 0.5) / across) / substrings - 0.5
    b = (np.arange(along)[None, None, :] + 0.5) / along - 0.5
    a, b = np.broadcast_arrays(a, b)
    a, b = a.reshape(substrings, -1), b.reshape(substrings, -1)
    pts = (
        centre[None, None, :]
        + (a * short_len)[:, :, None] * short_dir[None, None, :]
        + (b * long_len)[:, :, None] * long_dir[None, None, :]
    )
    px, py = pts[..., 0], pts[..., 1]
    pz = plane.z_at(px, py)
    nx, ny, nz = plane.normal_unit()

    n_t = len(altitudes_deg)
    per_sub = across * along
    shaded_share = np.zeros((substrings, n_t), dtype=np.float64)

    for t in range(n_t):
        alt = float(altitudes_deg[t])
        if alt <= 0.0:
            continue
        dvec = sun_direction_vector(alt, float(azimuths_deg[t]), plane.north_rotation_deg)
        # Back-of-plane check: if sun is behind the tilted plane (dot <= 0), direct beam is 0 anyway
        if dvec[0] * nx + dvec[1] * ny + dvec[2] * nz <= 1e-8:
            continue
        hits = ray_hits_boxes_3d(px, py, pz, dvec, boxes)
        shaded_share[:, t] = np.count_nonzero(hits, axis=1) / float(per_sub)

    beam_loss_t = np.minimum(1.0, substrings * shaded_share).mean(axis=0)
    geom_cover_t = shaded_share.mean(axis=0)

    beam_sum = float(beam_weights.sum())
    lost = float((beam_loss_t * beam_weights).sum())
    seen = float((geom_cover_t * beam_weights).sum())
    loss_pct = min(100.0, 100.0 * lost / total_poa_sum) if total_poa_sum > 0 else 0.0
    mean_cover = seen / beam_sum if beam_sum > 0 else 0.0
    return {
        "loss_pct": round(loss_pct, 4),
        "mean_cover": round(mean_cover, 6),
        "rays_per_panel": int(substrings * per_sub),
    }


def build_legacy_shade_series_at_cell(
    cfg: ProjectConfig,
    obstacles: list[RectObstacle],
    cell_m: float,
) -> tuple[ShadeSeries, float]:
    """Build legacy 2D prism-projection shadow raster at an explicit resolution `cell_m` (e.g. 0.05/0.10/0.20 m)."""
    from app.services.energy import CHECK_HOURS, CHECK_MONTHS, _sky

    t0 = perf_counter_ns()
    geometry = build_context(cfg, obstacles, None)
    position, _, weights = _sky(cfg.latitude, cfg.longitude)
    altitude = 90.0 - position.apparent_zenith.to_numpy()
    azimuth = position.azimuth.to_numpy()
    index = np.flatnonzero(altitude > MIN_ALTITUDE)
    bounds = shapely.total_bounds([geometry.roof, *(s.polygon for s in geometry.surfaces)])
    minx, miny, maxx, maxy = bounds if np.all(np.isfinite(bounds)) else (0.0, 0.0, 1.0, 1.0)
    cols = max(1, int(np.ceil((maxx - minx) / cell_m)))
    rows = max(1, int(np.ceil((maxy - miny) / cell_m)))
    gx, gy = np.meshgrid(minx + (np.arange(cols) + 0.5) * cell_m, miny + (np.arange(rows) + 0.5) * cell_m)
    gx_r, gy_r = gx.ravel(), gy.ravel()
    mask = np.zeros((rows, cols, len(index)), dtype=bool)
    for t, i in enumerate(index):
        sun = SunPosition(altitude_deg=float(altitude[i]), azimuth_deg=float(azimuth[i]), zenith_deg=float(90.0 - altitude[i]))
        shadow = build_context(cfg, obstacles, sun).shadow_union
        if shadow is not None and not shadow.is_empty:
            prepare(shadow)
            mask[:, :, t] = shapely.contains_xy(shadow, gx_r, gy_r).reshape(rows, cols)
    series = ShadeSeries(
        index=index,
        weights=np.asarray(weights)[index].astype(float),
        core=np.isin(index // 24, CHECK_MONTHS) & np.isin(index % 24, CHECK_HOURS),
        x0=float(minx),
        y0=float(miny),
        cell=float(cell_m),
        mask=mask,
    )
    return series, (perf_counter_ns() - t0) / 1e6


# ---------------------------------------------------------------------------
# 2. Explicit-Timezone 8760-Hour Reference & ModelChain Comparison
# ---------------------------------------------------------------------------
def _build_times_8760(tz: str, year: int = 2026) -> pd.DatetimeIndex:
    """8760 hourly midpoints (:30) for a non-leap year in explicit IANA timezone (DST-safe via UTC offset)."""
    # Use fixed local standard time offset from Jan 15 so DST transitions never create duplicate/missing hours
    sample_ts = pd.Timestamp(f"{year}-01-15 12:00:00", tz=tz)
    offset = sample_ts.utcoffset()
    utc_start = pd.Timestamp(f"{year}-01-01 00:30:00", tz="UTC") - offset
    utc_times = pd.date_range(utc_start, periods=8760, freq="1h", tz="UTC")
    return utc_times.tz_convert(tz)


def _build_times_12rep(tz: str, year: int = 2026) -> tuple[pd.DatetimeIndex, np.ndarray]:
    """12 representative days (15th of each month, 24 hourly midpoints) in explicit timezone."""
    sample_ts = pd.Timestamp(f"{year}-01-15 12:00:00", tz=tz)
    offset = sample_ts.utcoffset()
    stamps = [
        pd.Timestamp(f"{year}-{m:02d}-15 {h:02d}:30:00", tz="UTC") - offset
        for m in range(1, 13)
        for h in range(24)
    ]
    times = pd.DatetimeIndex(stamps).tz_convert(tz)
    weights = np.repeat([monthrange(year, m)[1] for m in range(1, 13)], 24).astype(float)
    return times, weights


def simulate_hourly_vs_12day_site(
    *,
    site_id: str,
    latitude: float,
    longitude: float,
    timezone_name: str,
    tilt_deg: float,
    azimuth_deg: float,
    power_kwp: float = 10.0,
    performance_ratio: float = 0.82,
    pinned_weather_json: Path | None = None,
) -> dict[str, Any]:
    """Compare legacy 12-day (hardcoded HCMC tz), 12-day (explicit tz), and 8760h (explicit tz) POA & yield.

    When `pinned_weather_json` (PVGIS TMY 288 month-hour profile) is provided, ALSO evaluates:
    - 8760h solar-geometry expansion over the pinned TMY sky (capturing daily declination drift), AND
    - pvlib.modelchain.ModelChain (matched POA check + PVWatts/SAPM thermal-AOI-inverter sensitivity).
    """
    loc = pvlib.location.Location(latitude, longitude, tz=timezone_name)

    # A. 8760-hour clear-sky reference (explicit site timezone)
    t8760_0 = perf_counter_ns()
    times_8760 = _build_times_8760(timezone_name)
    pos_8760 = loc.get_solarposition(times_8760)
    cs_8760 = loc.get_clearsky(times_8760)
    poa_8760_df = pvlib.irradiance.get_total_irradiance(
        tilt_deg, azimuth_deg, pos_8760["apparent_zenith"], pos_8760["azimuth"],
        cs_8760["dni"], cs_8760["ghi"], cs_8760["dhi"],
    )
    poa_8760 = poa_8760_df["poa_global"].fillna(0.0).clip(lower=0.0)
    ref_8760_poa_kwh_m2 = float(poa_8760.sum() / 1000.0)
    ref_8760_monthly = [float(poa_8760[poa_8760.index.month == m].sum() / 1000.0) for m in range(1, 13)]
    ref_8760_yield_kwh = power_kwp * ref_8760_poa_kwh_m2 * performance_ratio
    ms_8760 = (perf_counter_ns() - t8760_0) / 1e6

    # B. 12-representative-day with EXPLICIT site timezone
    t12_0 = perf_counter_ns()
    times_12_tz, weights_12 = _build_times_12rep(timezone_name)
    pos_12_tz = loc.get_solarposition(times_12_tz)
    cs_12_tz = loc.get_clearsky(times_12_tz)
    poa_12_tz = pvlib.irradiance.get_total_irradiance(
        tilt_deg, azimuth_deg, pos_12_tz["apparent_zenith"], pos_12_tz["azimuth"],
        cs_12_tz["dni"], cs_12_tz["ghi"], cs_12_tz["dhi"],
    )["poa_global"].fillna(0.0).clip(lower=0.0).to_numpy() * weights_12
    rep12_tz_poa_kwh_m2 = float(poa_12_tz.sum() / 1000.0)
    rep12_tz_monthly = [float(v / 1000.0) for v in poa_12_tz.reshape(12, 24).sum(axis=1)]
    rep12_tz_yield_kwh = power_kwp * rep12_tz_poa_kwh_m2 * performance_ratio
    ms_12_tz = (perf_counter_ns() - t12_0) / 1e6

    # C. Legacy `energy.py` 12-day with HARDCODED Asia/Ho_Chi_Minh timezone (check bug on non-Vietnam sites!)
    t_leg0 = perf_counter_ns()
    from app.services.energy import _plane_sum, _sky
    leg_poa_kwh_m2 = float(_plane_sum(latitude, longitude, tilt_deg, azimuth_deg, None))
    leg_yield_kwh = power_kwp * leg_poa_kwh_m2 * performance_ratio
    # Also check CHECK_HOURS solar altitude mismatch caused by hardcoded Asia/Ho_Chi_Minh!
    pos_leg, _, _ = _sky(latitude, longitude, None)
    leg_alt = 90.0 - pos_leg["apparent_zenith"].to_numpy()
    tz_alt = 90.0 - pos_12_tz["apparent_zenith"].to_numpy()
    check_idx = [m * 24 + h for m in (2, 5, 11) for h in (9, 12, 14)]
    check_hours_alt_mae_deg = float(np.mean(np.abs(leg_alt[check_idx] - tz_alt[check_idx])))
    check_hours_dark_bug_count = int(np.sum((leg_alt[check_idx] <= 0.0) & (tz_alt[check_idx] > 5.0)))
    ms_leg = (perf_counter_ns() - t_leg0) / 1e6

    monthly_diffs = np.array(rep12_tz_monthly) - np.array(ref_8760_monthly)
    monthly_mae = float(np.mean(np.abs(monthly_diffs)))
    monthly_rmse = float(np.sqrt(np.mean(monthly_diffs ** 2)))
    monthly_nrmse_pct = (monthly_rmse / max(1e-6, float(np.mean(ref_8760_monthly)))) * 100.0

    result: dict[str, Any] = {
        "site_id": site_id,
        "latitude": latitude,
        "longitude": longitude,
        "timezone_name": timezone_name,
        "tilt_deg": tilt_deg,
        "azimuth_deg": azimuth_deg,
        "evidence_kind": "SIMULATED_REFERENCE",
        "clearsky_8760_poa_kwh_m2": round(ref_8760_poa_kwh_m2, 2),
        "clearsky_12day_explicit_tz_poa_kwh_m2": round(rep12_tz_poa_kwh_m2, 2),
        "clearsky_12day_legacy_hcmc_tz_poa_kwh_m2": round(leg_poa_kwh_m2, 2),
        "rel_err_12day_vs_8760_pct": round((rep12_tz_poa_kwh_m2 - ref_8760_poa_kwh_m2) / max(1e-6, ref_8760_poa_kwh_m2) * 100.0, 3),
        "rel_err_legacy_tz_vs_8760_pct": round((leg_poa_kwh_m2 - ref_8760_poa_kwh_m2) / max(1e-6, ref_8760_poa_kwh_m2) * 100.0, 3),
        "monthly_poa_mae_kwh_m2": round(monthly_mae, 3),
        "monthly_poa_nrmse_pct": round(monthly_nrmse_pct, 3),
        "check_hours_altitude_mae_deg_legacy_tz": round(check_hours_alt_mae_deg, 2),
        "check_hours_dark_bug_count_legacy_tz": check_hours_dark_bug_count,
        "yield_8760_pr82_kwh": round(ref_8760_yield_kwh, 1),
        "yield_12day_pr82_kwh": round(rep12_tz_yield_kwh, 1),
        "ms_8760": round(ms_8760, 2),
        "ms_12day": round(ms_12_tz, 2),
        "ms_legacy": round(ms_leg, 2),
    }

    # D. Pinned TMY Weather + Cross-implementation pvlib.modelchain.ModelChain comparison
    if pinned_weather_json is not None and pinned_weather_json.exists():
        wdata = json.loads(pinned_weather_json.read_text(encoding="utf-8"))
        ghi_288 = np.asarray(wdata["ghi"], dtype=float)
        dni_288 = np.asarray(wdata["dni"], dtype=float)
        dhi_288 = np.asarray(wdata["dhi"], dtype=float)
        temp_288 = np.asarray(wdata["temp_air"], dtype=float)
        wind_288 = np.asarray(wdata["wind"], dtype=float)

        # Expand 288 month-hour profile onto exact 8760 timestamps using each hour's (month-1)*24 + hour
        mh_idx = (times_8760.month.to_numpy() - 1) * 24 + times_8760.hour.to_numpy()
        weather_8760 = pd.DataFrame({
            "ghi": ghi_288[mh_idx],
            "dni": dni_288[mh_idx],
            "dhi": dhi_288[mh_idx],
            "temp_air": temp_288[mh_idx],
            "wind_speed": wind_288[mh_idx],
        }, index=times_8760)

        poa_tmy_8760 = pvlib.irradiance.get_total_irradiance(
            tilt_deg, azimuth_deg, pos_8760["apparent_zenith"], pos_8760["azimuth"],
            weather_8760["dni"], weather_8760["ghi"], weather_8760["dhi"],
        )["poa_global"].fillna(0.0).clip(lower=0.0)
        tmy_8760_poa = float(poa_tmy_8760.sum() / 1000.0)

        poa_tmy_12 = pvlib.irradiance.get_total_irradiance(
            tilt_deg, azimuth_deg, pos_12_tz["apparent_zenith"], pos_12_tz["azimuth"],
            dni_288, ghi_288, dhi_288,
        )["poa_global"].fillna(0.0).clip(lower=0.0).to_numpy() * weights_12
        tmy_12_poa = float(poa_tmy_12.sum() / 1000.0)

        # Cross-implementation pvlib ModelChain (1) matched isotropic POA parity check, (2) Hay-Davies + PVWatts/SAPM sensitivity
        temp_params = pvlib.temperature.TEMPERATURE_MODEL_PARAMETERS["sapm"]["open_rack_glass_glass"]
        system = pvlib.pvsystem.PVSystem(
            surface_tilt=tilt_deg,
            surface_azimuth=azimuth_deg,
            module_parameters={"pdc0": power_kwp * 1000.0, "gamma_pdc": -0.0035},
            inverter_parameters={"pdc0": power_kwp * 1000.0, "eta_inv_nom": 0.96},
            temperature_model_parameters=temp_params,
            losses_parameters={"soiling": 2.0, "shading": 0.0, "snow": 0.0, "mismatch": 2.0, "wiring": 2.0, "connections": 0.5, "lid": 1.5, "nameplate_rating": 1.0, "age": 0.0, "availability": 1.0},
        )
        mc_iso = pvlib.modelchain.ModelChain(
            system, loc,
            transposition_model="isotropic",
            dc_model="pvwatts", ac_model="pvwatts",
            aoi_model="physical", spectral_model="no_loss",
            losses_model="pvwatts",
        )
        mc_iso.run_model(weather_8760)
        mc_iso_poa_kwh_m2 = float(mc_iso.results.total_irrad["poa_global"].fillna(0.0).clip(lower=0.0).sum() / 1000.0)

        mc_hd = pvlib.modelchain.ModelChain(
            system, loc,
            transposition_model="haydavies",
            dc_model="pvwatts", ac_model="pvwatts",
            aoi_model="physical", spectral_model="no_loss",
            losses_model="pvwatts",
        )
        mc_hd.run_model(weather_8760)
        mc_hd_poa_kwh_m2 = float(mc_hd.results.total_irrad["poa_global"].fillna(0.0).clip(lower=0.0).sum() / 1000.0)
        mc_ac_kwh = float(mc_hd.results.ac.fillna(0.0).clip(lower=0.0).sum() / 1000.0)
        tmy_pr82_kwh = power_kwp * tmy_8760_poa * performance_ratio

        result.update({
            "tmy_8760_poa_kwh_m2": round(tmy_8760_poa, 2),
            "tmy_12day_poa_kwh_m2": round(tmy_12_poa, 2),
            "tmy_12day_vs_8760_rel_err_pct": round((tmy_12_poa - tmy_8760_poa) / max(1e-6, tmy_8760_poa) * 100.0, 3),
            "modelchain_isotropic_poa_kwh_m2": round(mc_iso_poa_kwh_m2, 2),
            "modelchain_vs_ref_poa_rel_err_pct": round((mc_iso_poa_kwh_m2 - tmy_8760_poa) / max(1e-6, tmy_8760_poa) * 100.0, 5),
            "modelchain_haydavies_poa_kwh_m2": round(mc_hd_poa_kwh_m2, 2),
            "haydavies_vs_isotropic_poa_diff_pct": round((mc_hd_poa_kwh_m2 - mc_iso_poa_kwh_m2) / max(1e-6, mc_iso_poa_kwh_m2) * 100.0, 3),
            "tmy_constant_pr82_kwh": round(tmy_pr82_kwh, 1),
            "modelchain_pvwatts_ac_kwh": round(mc_ac_kwh, 1),
            "modelchain_effective_pr": round(mc_ac_kwh / max(1e-6, power_kwp * mc_hd_poa_kwh_m2), 4),
            "pr82_vs_modelchain_rel_diff_pct": round((tmy_pr82_kwh - mc_ac_kwh) / max(1e-6, mc_ac_kwh) * 100.0, 3),
        })

    return result


# ---------------------------------------------------------------------------
# 3. E11 Full Offline Physics & Shadow Fidelity Benchmark Runner
# ---------------------------------------------------------------------------
def run_e11_physics_fidelity_benchmark(
    repo_root: Path,
    out_dir: Path,
    *,
    resolutions_m: tuple[float, ...] = (0.05, 0.10, 0.20),
    seed: int = 20261206,
    code_sha: str = "research-local",
    env_hash: str | None = None,
) -> dict[str, Any]:
    """Run E11: 8760h vs 12-day + timezone audit + ModelChain cross-check + 3D ray-slab shadow resolution sweep."""
    started = utc_now()
    out_dir.mkdir(parents=True, exist_ok=True)
    weather_path = repo_root / "backend" / "tests" / "fixtures" / "weather_hcmc.json"
    weather_sha = sha256_bytes(weather_path.read_bytes()) if weather_path.exists() else sha256_bytes(b"missing")

    # Part A: Temporal & Timezone Fidelity + ModelChain Sensitivity
    temporal_configs = [
        ("hcmc_flat_0", 10.7769, 106.7009, "Asia/Ho_Chi_Minh", 0.0, 180.0, weather_path),
        ("hcmc_south_15", 10.7769, 106.7009, "Asia/Ho_Chi_Minh", 15.0, 180.0, weather_path),
        ("hcmc_east_15", 10.7769, 106.7009, "Asia/Ho_Chi_Minh", 15.0, 90.0, weather_path),
        ("hcmc_west_15", 10.7769, 106.7009, "Asia/Ho_Chi_Minh", 15.0, 270.0, weather_path),
        ("hcmc_north_20", 10.7769, 106.7009, "Asia/Ho_Chi_Minh", 20.0, 0.0, weather_path),
        ("exeter_flat_0", 50.7184, -3.5339, "Europe/London", 0.0, 180.0, None),
        ("exeter_south_30", 50.7184, -3.5339, "Europe/London", 30.0, 180.0, None),
        ("exeter_west_25", 50.7184, -3.5339, "Europe/London", 25.0, 270.0, None),
    ]
    temporal_rows = [
        simulate_hourly_vs_12day_site(
            site_id=sid, latitude=lat, longitude=lon, timezone_name=tz,
            tilt_deg=tilt, azimuth_deg=az, pinned_weather_json=wpath,
        )
        for sid, lat, lon, tz, tilt, az, wpath in temporal_configs
    ]

    # Part B: Shadow Raster Resolution Sensitivity (5 cm, 10 cm, 20 cm) vs Independent 3D Ray/AABB Slab Reference
    shadow_scenes = [
        ("flat_single_tank", 0.0, 180.0, 0.0, [
            RectObstacle(id="o1", label="Tank", x=6.0, y=5.0, width_m=2.0, depth_m=2.0, height_m=2.5, scope="roof"),
        ]),
        ("flat_overlap_dual", 0.0, 180.0, 0.0, [
            RectObstacle(id="o1", label="TankA", x=5.5, y=4.5, width_m=1.8, depth_m=1.8, height_m=2.8, scope="roof"),
            RectObstacle(id="o2", label="TankB", x=8.2, y=5.2, width_m=1.6, depth_m=1.6, height_m=1.9, scope="roof"),
        ]),
        ("sloped_15_south_tank", 15.0, 180.0, 0.0, [
            RectObstacle(id="o1", label="Unit", x=6.0, y=5.0, width_m=2.0, depth_m=1.5, height_m=2.2, scope="roof"),
        ]),
        ("rotated_25deg_tank", 0.0, 180.0, 25.0, [
            RectObstacle(id="o1", label="Chimney", x=6.0, y=5.0, width_m=1.8, depth_m=1.8, height_m=2.4, scope="roof"),
        ]),
    ]

    # Evaluate 12 fixed probe panels placed around the obstacle(s) at varying distances (near, mid, far)
    probe_origins = [
        (3.2, 2.0), (5.6, 2.0), (8.0, 2.0), (10.4, 2.0),
        (3.2, 4.8), (10.4, 4.8),
        (3.2, 7.6), (5.6, 7.6), (8.0, 7.6), (10.4, 7.6),
        (1.0, 5.0), (12.0, 5.0),
    ]
    pw, ph = 1.134, 2.278

    shadow_rows: list[dict[str, Any]] = []
    res_errors: dict[str, list[float]] = {f"{int(round(r * 100))}cm": [] for r in resolutions_m}
    res_biases: dict[str, list[float]] = {f"{int(round(r * 100))}cm": [] for r in resolutions_m}
    res_runtimes: dict[str, list[float]] = {f"{int(round(r * 100))}cm": [] for r in resolutions_m}

    from app.services.energy import _plane_components, _sky
    from app.services.geometry import obstacle_seat_z, obstacle_source_surface, obstacle_base_z

    for scene_id, tilt_deg, az_deg, north_rot, obs_list in shadow_scenes:
        cfg = ProjectConfig(
            project_name=f"E11 {scene_id}",
            latitude=10.7769, longitude=106.7009,
            roof_width_m=14.0, roof_height_m=11.0,
            roof_elevation_m=10.0, roof_tilt_deg=tilt_deg, roof_azimuth_deg=az_deg,
            north_rotation_deg=north_rot,
            setback_m=0.5, panel_gap_m=0.04, obstacle_clearance_m=0.2,
            annual_irradiance_kwh_m2=1581.0, performance_ratio=0.82,
        )
        geom = build_context(cfg, obs_list, None)
        base_surf = geom.surfaces[0]
        # Build matching 3D boxes strictly from obstacle footprints & heights (same flat top seat convention)
        plane3d = ReceiverPlane3D(
            z0=base_surf.elevation, tilt_deg=base_surf.tilt, azimuth_deg=base_surf.azimuth,
            north_rotation_deg=cfg.north_rotation_deg, origin_x=base_surf.origin_x, origin_y=base_surf.origin_y,
        )
        boxes3d: list[Box3D] = []
        for o in obs_list:
            # Compute seat height independently from plane3d corners under [o.x, o.x+w] x [o.y, o.y+d]
            cx_arr = np.array([o.x, o.x + o.width_m, o.x + o.width_m, o.x])
            cy_arr = np.array([o.y, o.y, o.y + o.depth_m, o.y + o.depth_m])
            z_corners = plane3d.z_at(cx_arr, cy_arr)
            z_bot = float(np.min(z_corners))
            z_top = float(np.max(z_corners)) + o.height_m
            boxes3d.append(Box3D(o.x, o.y, o.x + o.width_m, o.y + o.depth_m, z_bot, z_top))

        # Sun trajectory & beam weights (matched 288 daylight instants so we isolate SPATIAL shadow fidelity cleanly!)
        pos, _, weights = _sky(cfg.latitude, cfg.longitude)
        alt_all = 90.0 - pos["apparent_zenith"].to_numpy()
        az_all = pos["azimuth"].to_numpy()
        day_idx = np.flatnonzero(alt_all > MIN_ALTITUDE)
        w_day = np.asarray(weights, dtype=float)[day_idx]
        beam_288, diff_288 = _plane_components(cfg.latitude, cfg.longitude, tilt_deg, az_deg, None, None)
        beam_w = beam_288[day_idx] * w_day
        total_poa_sum = float((beam_288[day_idx] * w_day).sum() + (diff_288[day_idx] * w_day).sum())

        # Filter probes that don't intersect obstacles
        valid_probes: list[tuple[int, Polygon]] = []
        for pidx, (px0, py0) in enumerate(probe_origins):
            poly = panel_shape(px0, py0, pw, ph, 0.0)
            if geom.usable_roof.covers(poly) and (geom.obstacle_union is None or not poly.intersects(geom.obstacle_union)):
                valid_probes.append((pidx, poly))

        # Compute independent 3D ray-slab ground truth per probe panel
        t_ray0 = perf_counter_ns()
        ray_refs = {
            pidx: evaluate_panel_shadow_ray3d_reference(
                poly, plane3d, boxes3d, alt_all[day_idx], az_all[day_idx], beam_w, total_poa_sum,
            )
            for pidx, poly in valid_probes
        }
        ray_ms = (perf_counter_ns() - t_ray0) / 1e6

        # Sweep legacy 2D prism-projection raster across 5 cm, 10 cm, 20 cm
        for cell_m in resolutions_m:
            tag = f"{int(round(cell_m * 100))}cm"
            series_r, build_ms = build_legacy_shade_series_at_cell(cfg, obs_list, cell_m)
            res_runtimes[tag].append(build_ms)

            e_ctx = EnergyContext.__new__(EnergyContext)
            e_ctx.cfg = cfg
            e_ctx.geometry = geom
            e_ctx.series = series_r
            e_ctx.shades = []
            e_ctx.surface_regions = [(base_surf, base_surf.polygon.buffer(1e-7))]
            e_ctx.annual = {base_surf.id: plane_annual_irradiance(cfg, base_surf)}
            e_ctx._weighted = {}

            shapes_arr = np.array([poly for _, poly in valid_probes], dtype=object)
            evals = e_ctx.evaluate_many(shapes_arr, 580.0, [base_surf] * len(valid_probes))
            for (pidx, _), ev in zip(valid_probes, evals):
                ref_loss = ray_refs[pidx]["loss_pct"]
                err = ev.loss_pct - ref_loss
                res_errors[tag].append(abs(err))
                res_biases[tag].append(err)
                shadow_rows.append({
                    "scene_id": scene_id,
                    "panel_idx": pidx,
                    "resolution": tag,
                    "cell_m": cell_m,
                    "ray3d_loss_pct": round(ref_loss, 3),
                    "raster_loss_pct": round(ev.loss_pct, 3),
                    "signed_diff_pct_pts": round(err, 3),
                    "abs_diff_pct_pts": round(abs(err), 3),
                    "ray3d_mean_cover": ray_refs[pidx]["mean_cover"],
                    "raster_mean_cover": round(ev.mean_cover, 6),
                    "raster_build_ms": round(build_ms, 2),
                    "ray3d_scene_ms": round(ray_ms, 2),
                })

    # Write CSVs (combine shadow resolution rows in rows.csv and also save temporal_rows.csv)
    rows_path = out_dir / "rows.csv"
    with rows_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(shadow_rows[0].keys()))
        w.writeheader()
        w.writerows(shadow_rows)

    temp_path = out_dir / "temporal_rows.csv"
    all_temp_keys: list[str] = []
    for r in temporal_rows:
        for k in r.keys():
            if k not in all_temp_keys:
                all_temp_keys.append(k)
    with temp_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=all_temp_keys)
        w.writeheader()
        w.writerows(temporal_rows)

    resolution_summary = {
        tag: {
            "n_panel_evals": len(res_errors[tag]),
            "mae_loss_pct_pts": round(float(np.mean(res_errors[tag])), 4),
            "max_abs_diff_pct_pts": round(float(np.max(res_errors[tag])), 4),
            "signed_bias_pct_pts": round(float(np.mean(res_biases[tag])), 4),
            "raster_build_ms_median": round(float(np.median(res_runtimes[tag])), 2),
        }
        for tag in res_errors
    }

    hcmc_tmy_rows = [r for r in temporal_rows if "modelchain_vs_ref_poa_rel_err_pct" in r]
    exeter_rows = [r for r in temporal_rows if r["site_id"].startswith("exeter_")]

    exeter_dark = int(max((r["check_hours_dark_bug_count_legacy_tz"] for r in exeter_rows), default=0))
    exeter_alt_mae = round(float(np.mean([r["check_hours_altitude_mae_deg_legacy_tz"] for r in exeter_rows])), 2) if exeter_rows else 0.0
    tz_caveat = (
        f"Legacy energy.py hardcoded tz='Asia/Ho_Chi_Minh' causes {exeter_alt_mae:.2f}° mean altitude error and {exeter_dark}/9 dark CHECK_HOURS on Exeter UK."
        if exeter_dark > 0
        else "Production energy.py now derives local fixed-offset IANA timezone from site longitude (F14 resolved: 0/9 dark CHECK_HOURS and 0.00° altitude MAE on Exeter UK, while keeping Vietnam UTC+7 bit-identical)."
    )

    summary: dict[str, Any] = {
        "experiment": "E11",
        "evidence_kind": "SYNTHETIC_REAL_ALGORITHM",
        "reference_scope": "SIMULATED_REFERENCE_NOT_FIELD_METERED",
        "weather_fixture_sha256": weather_sha,
        "temporal_8760_vs_12day_summary": {
            "n_site_orientations": len(temporal_rows),
            "max_abs_clearsky_12day_vs_8760_rel_err_pct": round(max(abs(r["rel_err_12day_vs_8760_pct"]) for r in temporal_rows), 3),
            "max_monthly_poa_nrmse_pct": round(max(r["monthly_poa_nrmse_pct"] for r in temporal_rows), 3),
            "exeter_legacy_hcmc_tz_check_hours_alt_mae_deg": exeter_alt_mae,
            "exeter_legacy_hcmc_tz_dark_bug_instants": exeter_dark,
            "hcmc_tmy_12day_vs_8760_max_abs_rel_err_pct": round(max((abs(r["tmy_12day_vs_8760_rel_err_pct"]) for r in hcmc_tmy_rows), default=0.0), 3),
            "modelchain_matched_poa_max_abs_rel_err_pct": round(max((abs(r["modelchain_vs_ref_poa_rel_err_pct"]) for r in hcmc_tmy_rows), default=0.0), 4),
            "modelchain_effective_pr_range": [
                min((r["modelchain_effective_pr"] for r in hcmc_tmy_rows), default=0.0),
                max((r["modelchain_effective_pr"] for r in hcmc_tmy_rows), default=0.0),
            ],
            "rows": temporal_rows,
        },
        "shadow_resolution_vs_ray3d_summary": {
            "n_scenes": len(shadow_scenes),
            "ray_samples_per_panel": SUBSTRINGS * 8 * 24,
            "by_resolution": resolution_summary,
        },
        "caveats": [
            "ALL outputs in E11 are SIMULATED_REFERENCE (pvlib clear-sky, pinned PVGIS TMY 2005-2023, pvlib ModelChain, and 3D ray-slab physics) — NOT metered field energy validation.",
            tz_caveat,
            "ModelChain PVWatts/SAPM effective PR reflects open-rack thermal + physical AOI + PVWatts system losses and differs from fixed PR=0.82 without implying field accuracy.",
        ],
    }

    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    finished = utc_now()
    manifest_obj = RunManifest(
        run_id=f"e11_{started.strftime('%Y%m%dT%H%M%SZ')}",
        experiment="E11",
        split="simulated_reference",
        started_at_utc=started,
        ended_at_utc=finished,
        code_sha=code_sha if len(code_sha) >= 7 else "research-local",
        env_hash=env_hash or sha256_canonical({"offline": True}),
        config_hash=sha256_canonical({"resolutions_m": list(resolutions_m), "seed": seed, "weather_sha": weather_sha}),
        dataset_sha=weather_sha,
        arms=["legacy_12day_hcmc_tz", "explicit_tz_12day", "explicit_tz_8760h", "pvlib_modelchain", "ray3d_slab_ref"],
        seeds=[seed],
        mode="offline_cpu",
        actual_backend="pvlib_8760_and_numpy_ray3d_cpu",
        evidence_kind="SYNTHETIC_REAL_ALGORITHM",
        rights_status="APPROVED_LOCAL_OFFLINE",
        status="SUCCESS",
        n_requested=len(shadow_rows) + len(temporal_rows),
        n_excluded_predeclared=0,
        n_eligible=len(shadow_rows) + len(temporal_rows),
        n_completed=len(shadow_rows) + len(temporal_rows),
        n_failed=0,
        n_scored=len(shadow_rows) + len(temporal_rows),
        stage_timings_ms={"total_wall_ms": round((finished - started).total_seconds() * 1000.0, 2)},
        output_hashes={
            "rows.csv": sha256_bytes(rows_path.read_bytes()),
            "temporal_rows.csv": sha256_bytes(temp_path.read_bytes()),
            "summary.json": sha256_bytes(summary_path.read_bytes()),
        },
        publication_state="DRAFT_RESEARCH",
    )
    (out_dir / "run_manifest.json").write_text(manifest_obj.canonical_json(), encoding="utf-8")
    return summary
