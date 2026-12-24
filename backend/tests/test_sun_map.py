import base64
from datetime import date

import numpy as np
import pytest

from app.schemas import ProjectConfig, RectObstacle, RoofFace, SceneRequest
from app.services.scene import simulate_scene
from app.services.sun_map import OUTSIDE, sun_map


def values(m):
    raw = np.frombuffer(base64.b64decode(m['values']), np.uint8).reshape(m['rows'], m['cols']).astype(float)
    out = m['low_kwh_m2'] + raw / m['levels'] * (m['high_kwh_m2'] - m['low_kwh_m2'])
    out[raw == OUTSIDE] = np.nan
    return out


def test_open_flat_roof_gets_the_site_total_everywhere():
    cfg = ProjectConfig(roof_width_m=10, roof_height_m=8)
    v = values(sun_map(cfg, []))
    assert np.nanmin(v) == pytest.approx(np.nanmax(v)) == pytest.approx(cfg.annual_irradiance_kwh_m2, rel=.01)


def test_ground_beside_a_tall_object_is_darker_than_the_far_side():
    cfg = ProjectConfig(roof_width_m=12, roof_height_m=10)
    m = sun_map(cfg, [RectObstacle(id='a', x=5, y=7, width_m=2, depth_m=2, height_m=3)])
    at = lambda x, y: values(m)[int((y - m['y0']) / m['cell_m']), int((x - m['x0']) / m['cell_m'])]
    # The sun stands in the south most of the year in Vietnam: the north side of the object loses more.
    assert at(6, 9.3) < at(6, 6.7) < at(1, 1)


def test_shaded_cells_keep_the_light_of_the_sky():
    cfg = ProjectConfig(roof_width_m=12, roof_height_m=10)
    r = simulate_scene(SceneRequest(config=cfg, obstacles=[RectObstacle(id='a', x=5, y=4, width_m=3, depth_m=3, height_m=4)],
                                    date=date(2026, 3, 21), hour_local=9))
    face = r['faces'][0]
    dark = [c for c in r['cells'] if c['shade_fraction'] == 1]
    assert dark and 0 < face['diffuse_w_m2'] < face['irradiance_w_m2'] * .5
    assert all(c['irradiance_w_m2'] == pytest.approx(face['diffuse_w_m2'], abs=.2) for c in dark)


def test_south_slope_beats_north_slope():
    square = lambda y0, y1: [dict(x=0, y=y0), dict(x=10, y=y0), dict(x=10, y=y1), dict(x=0, y=y1)]
    cfg = ProjectConfig(roof_width_m=10, roof_height_m=10, roof_faces=[
        RoofFace(id='n', polygon=square(5, 10), elevation_m=6, tilt_deg=30, azimuth_deg=0),
        RoofFace(id='s', polygon=square(0, 5), elevation_m=6, tilt_deg=30, azimuth_deg=180)])
    m = sun_map(cfg, []); v = values(m)
    assert np.nanmean(v[: m['rows'] // 2 - 1]) > np.nanmean(v[m['rows'] // 2 + 1:]) * 1.05
