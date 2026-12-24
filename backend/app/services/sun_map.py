"""Yearly sunlight on every spot of the roof, from the same hourly shadow raster the panel energy uses."""
import base64

import numpy as np
import shapely

from app.services.energy import EnergyContext

LEVELS = 250          # one byte per cell; OUTSIDE marks cells that are not roof
OUTSIDE = 255


def sun_map(cfg, obstacles) -> dict:
    ctx = EnergyContext(cfg, obstacles)
    series = ctx.series
    rows, cols, _ = series.mask.shape
    gx, gy = np.meshgrid(series.x0 + (np.arange(cols) + .5) * series.cell, series.y0 + (np.arange(rows) + .5) * series.cell)
    value = np.full((rows, cols), np.nan)
    for surface in ctx.geometry.surfaces:
        inside = shapely.contains_xy(surface.polygon, gx, gy)
        if not inside.any():
            continue
        beam, _, total = ctx._components(surface)
        lost = series.mask[inside] @ beam / total if total > 0 else 0.
        value[inside] = ctx.annual.get(surface.id, 0) * (1 - lost)
    known = value[~np.isnan(value)]
    low, high = (float(known.min()), float(known.max())) if known.size else (0., 0.)
    scaled = np.full((rows, cols), OUTSIDE, np.uint8)
    here = ~np.isnan(value)
    scaled[here] = np.rint((value[here] - low) / max(high - low, 1e-9) * LEVELS)
    return {'x0': series.x0, 'y0': series.y0, 'cell_m': series.cell, 'rows': rows, 'cols': cols,
            'low_kwh_m2': round(low, 1), 'high_kwh_m2': round(high, 1), 'levels': LEVELS,
            'mean_kwh_m2': round(float(known.mean()), 1) if known.size else 0.,
            'values': base64.b64encode(scaled.tobytes()).decode()}
