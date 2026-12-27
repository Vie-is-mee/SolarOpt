"""The hull shortcut for convex objects must give the same shadow as merging one quad per side."""
import random
from app.schemas import ProjectConfig, RectObstacle, SunPosition
from app.services import geometry as g


def _cases():
    rnd = random.Random(7)
    for _ in range(250):
        cfg = ProjectConfig(roof_width_m=12, roof_height_m=20, roof_elevation_m=rnd.choice([3, 6, 9]), roof_tilt_deg=rnd.choice([0, 0, 12, 30]),
                            roof_azimuth_deg=rnd.uniform(0, 359), north_rotation_deg=rnd.uniform(0, 359))
        shape = rnd.choice(["rect", "ellipse", "polygon"])
        w, d = rnd.uniform(.5, 7), rnd.uniform(.5, 7)
        ell = [(0, 0), (1, 0), (1, .4), (.4, .4), (.4, 1), (0, 1)]  # not convex: must still take the merged path
        extra = {"points": [{"x": x * w, "y": y * d} for x, y in ell]} if shape == "polygon" else {}
        height = rnd.uniform(.5, 14)
        o = RectObstacle(id="o", label="o", x=rnd.uniform(-8, 12), y=rnd.uniform(-8, 20), width_m=w, depth_m=d,
                         height_m=height, rotation_deg=rnd.uniform(0, 180), shape=shape, scope=rnd.choice(["roof", "neighbor"]),
                         clear_height_m=rnd.choice([0, 0, height * .4]), **extra)
        altitude = rnd.uniform(4, 88)
        yield cfg, o, SunPosition(altitude_deg=altitude, zenith_deg=90 - altitude, azimuth_deg=rnd.uniform(0, 359))


def test_hull_shadow_equals_merged_shadow(monkeypatch):
    fast = [g.shadow_polygon(o, sun, cfg) for cfg, o, sun in _cases()]
    monkeypatch.setattr(g, "_is_convex", lambda poly: False)
    seen = 0
    for (cfg, o, sun), a in zip(_cases(), fast):
        b = g.shadow_polygon(o, sun, cfg)
        assert (a is None) == (b is None)
        if a is None:
            continue
        seen += 1
        assert a.symmetric_difference(b).area <= 1e-6 * max(1, b.area), (o, sun, a.area, b.area)
    assert seen > 100
