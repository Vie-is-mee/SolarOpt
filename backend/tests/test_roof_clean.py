import math

import numpy as np
import pytest
import shapely
from shapely.affinity import rotate
from shapely.geometry import MultiPolygon, Polygon, box

from app.services.roof_clean import _unit_faces, fit_clean
from app.services.roof_fit import _surface_ok
from app.services.roof_planes import split_sense

WIDTH, DEPTH = 15., 11.


def roof(kind, angle=0, noise=.06, z=(.28, .5, .72, .5)):
    """Slopes as the network gives them on a 30 cm grid: noisy, and blurred near the folds."""
    faces = [Polygon(f * (WIDTH, DEPTH)) for f in _unit_faces(kind, np.array(z))]
    out = [(0, -1), (0, 1), (-1, 0), (1, 0)] if kind != "half_hip_right" else [(0, -1), (0, 1), (1, 0)]
    xx, yy = np.meshgrid(np.arange(.15, WIDTH, .3), np.arange(.15, DEPTH, .3))
    points = np.c_[xx.ravel(), yy.ravel()]
    slopes = np.zeros_like(points)
    for face, d in zip(faces, out):
        slopes[shapely.contains_xy(face.buffer(1e-6), *points.T)] = np.array(d) * .6
    slopes += np.random.default_rng(4).normal(0, noise, slopes.shape)
    turn = np.array([[math.cos(angle), math.sin(angle)], [-math.sin(angle), math.cos(angle)]])
    spin = lambda p: rotate(p, angle, origin=(0, 0), use_radians=True)
    return spin(box(0, 0, WIDTH, DEPTH)), points @ turn, slopes @ turn, [spin(f) for f in faces]


def free_split(outline, points, slopes):
    return split_sense(outline, points, slopes, np.ones(len(points)), np.zeros(len(points)))


def stepped(faces, slopes_of):
    """What the free split returns on real pictures: the right falls, cut along stairs."""
    return [(part, d, t, 0.) for face, (d, t) in zip(faces, slopes_of) for part in shapely.get_parts(face.difference(face.centroid.buffer(1.2, quad_segs=1))) if part.area > 2]


@pytest.mark.parametrize("angle", [0, .4, 1.3])
@pytest.mark.parametrize("kind", ["hip", "half_hip_left", "half_hip_right", "pyramid", "gable"])
def test_noisy_plain_roofs_come_back_with_straight_folds(kind, angle):
    outline, points, slopes, truth = roof(kind, angle)
    falls = []
    for face in truth:
        v = np.median(slopes[shapely.contains_xy(face, *points.T)], axis=0)
        falls.append((v / np.linalg.norm(v), np.linalg.norm(v)))
    found = fit_clean(outline, points, slopes, stepped(truth, falls))
    assert len(found) == len(truth)
    for face in truth:
        assert max(face.intersection(p).area / face.union(p).area for p, *_ in found) > .85
    assert sum(p.area for p, *_ in found) == pytest.approx(outline.area, rel=1e-3)
    pieces = []
    for p, d, t, seat in found:
        v = np.zeros(2) if d is None else -np.asarray(d) * t
        pieces.append((p, *v, seat - v @ np.asarray(p.centroid.coords[0])))
    assert _surface_ok(outline, pieces)


def test_flat_decks_bent_outlines_and_odd_input_keep_the_free_split():
    outline, points, slopes, _ = roof("hip")
    flat = [(box(0, 0, 5, DEPTH), None, 0., 0.), (box(5, 0, WIDTH, DEPTH), np.array([1., 0.]), .6, 0.)]
    assert fit_clean(outline, points, slopes, flat) is flat
    free = free_split(outline, points, slopes)
    bent = Polygon([(0, 0), (WIDTH, 0), (WIDTH, 4), (5, 4), (5, DEPTH), (0, DEPTH)])
    assert fit_clean(bent, points, slopes, free) is free
    assert fit_clean(MultiPolygon([outline, box(30, 0, 35, 5)]), points, slopes, free) is free
    assert fit_clean(outline, points[:20], slopes[:20], free) is free
    single = free[:1]
    assert fit_clean(outline, points, slopes, single) is single


def test_a_valley_is_not_forced_into_a_plain_roof():
    # Two gables side by side fall towards each other in the middle.
    outline = box(0, 0, WIDTH, DEPTH)
    _, points, _, _ = roof("gable")
    strips = [(box(0, k * DEPTH / 4, WIDTH, (k + 1) * DEPTH / 4), np.array([0., (-1.) ** (k + 1)]), .6, 0.) for k in range(4)]
    slopes = np.zeros_like(points)
    for shape, d, t, _ in strips:
        slopes[shapely.contains_xy(shape.buffer(1e-6), *points.T)] = d * t
    assert fit_clean(outline, points, slopes, strips) is strips
