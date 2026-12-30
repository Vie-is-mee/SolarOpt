import math
import time

import numpy as np
import pytest
import shapely
from shapely.affinity import rotate
from shapely.geometry import Polygon, box
from shapely.ops import polygonize, unary_union

from app.services.roof_planes import split_roof, _seat_vectors
from app.services.roof_kind import roof_kind


def fixture(kind, angle=0., pitch=28.):
    t = math.tan(math.radians(pitch))
    outline = box(0, 0, 20, 12)
    if kind == 'flat':
        faces = [(outline, None, 0.)]
    elif kind == 'shed':
        faces = [(outline, (1., 0.), t)]
    elif kind == 'gable':
        faces = [(box(0, 0, 10, 12), (-1., 0.), t), (box(10, 0, 20, 12), (1., 0.), t)]
    elif kind == 'hip':
        faces = [(Polygon([(0, 0), (20, 0), (14, 6), (6, 6)]), (0., -1.), t),
                 (Polygon([(0, 12), (6, 6), (14, 6), (20, 12)]), (0., 1.), t),
                 (Polygon([(0, 0), (6, 6), (0, 12)]), (-1., 0.), t),
                 (Polygon([(20, 0), (20, 12), (14, 6)]), (1., 0.), t)]
    elif kind in ('gambrel', 'curved', 'sawtooth'):
        pitches = {'gambrel': [-48, -20, 20, 48], 'curved': [-36, -27, -18, -9, 9, 18, 27, 36],
                   'sawtooth': [-28, 28, -28, 28, -28, 28]}[kind]
        n = len(pitches)
        faces = [(box(i * 20 / n, 0, (i + 1) * 20 / n, 12), (float(np.sign(p)), 0.),
                  abs(math.tan(math.radians(p)))) for i, p in enumerate(pitches)]
    elif kind == 'cross':
        outline = Polygon([(0, 0), (20, 0), (20, 8), (8, 8), (8, 18), (0, 18)])
        from shapely.geometry import LineString
        cuts = [LineString([(4, -20), (4, 40)]), LineString([(-20, 4), (40, 4)]), LineString([(-20, -20), (40, 40)])]
        cells = [p for p in polygonize(unary_union([outline.exterior, *cuts])) if outline.covers(p.representative_point())]
        groups = {}
        for p in cells:
            c = p.representative_point(); x, y = c.x, c.y
            d = (-1., 0.) if ((y > 8) or ((x < 8) and y > x)) and x < 4 else (1., 0.) if ((y > 8) or ((x < 8) and y > x)) else (0., -1.) if y < 4 else (0., 1.)
            groups.setdefault(d, []).append(p)
        faces = [(unary_union(ps), d, t) for d, ps in groups.items()]
    elif kind == 'multi':
        faces = [(box(0, 0, 10, 12), None, 0.), (box(10, 0, 20, 12), None, 0.)]
    else:
        outline = Polygon([(0, 0), (20, 0), (18, 12), (2, 10)])
        faces = [(outline.intersection(box(-1, -1, 8, 20)), (1., 0.), t),
                 (outline.intersection(box(8, -1, 30, 20)), (0., 1.), t)]
    seats = [0., 2.] if kind == 'multi' else _seat_vectors(faces)
    r = math.radians(angle); R = np.array([[math.cos(r), -math.sin(r)], [math.sin(r), math.cos(r)]])
    return rotate(outline, angle, origin=(0, 0)), [(rotate(p, angle, origin=(0, 0)), None if d is None else tuple(R @ d), s, z) for (p, d, s), z in zip(faces, seats)]


def observations(outline, truth, noise=False, seed=0):
    rng = np.random.default_rng(seed)
    x0, y0, x1, y1 = outline.bounds
    x, y = np.meshgrid(np.arange(x0 + .17, x1, .34), np.arange(y0 + .17, y1, .34))
    points = np.column_stack((x.ravel(), y.ravel()))
    points = points[shapely.contains_xy(outline, *points.T)]
    slopes = np.zeros_like(points); heights = np.zeros(len(points))
    for p, d, s, z in truth:
        inside = shapely.intersects_xy(p, *points.T)
        gradient = np.zeros(2) if d is None else np.asarray(d) * s
        slopes[inside] = gradient
        heights[inside] = z - (points[inside] - (p.centroid.x, p.centroid.y)) @ gradient
    if noise:
        angle = rng.normal(0, math.radians(12), len(points)); scale = np.maximum(.05, rng.normal(1., .25, len(points)))
        c, s = np.cos(angle), np.sin(angle)
        slopes = np.column_stack((slopes[:, 0] * c - slopes[:, 1] * s, slopes[:, 0] * s + slopes[:, 1] * c)) * scale[:, None]
        bad = rng.random(len(points)) < .08
        slopes[bad] = rng.uniform(-1.2, 1.2, (bad.sum(), 2))
        # Remove a contiguous patch, rather than giving the fitter an easier independent dropout.
        keep = ~((points[:, 0] > x0 + .3 * (x1 - x0)) & (points[:, 0] < x0 + .62 * (x1 - x0)) &
                 (points[:, 1] > y0 + .3 * (y1 - y0)) & (points[:, 1] < y0 + .62 * (y1 - y0)))
        points, slopes, heights = points[keep], slopes[keep], heights[keep]
    return points, slopes, heights


def tiled(outline, faces):
    assert 1 <= len(faces) <= 24
    assert all(p.is_valid and p.geom_type == 'Polygon' for p, *_ in faces)
    union = unary_union([p for p, *_ in faces])
    assert union.symmetric_difference(outline).area < outline.area * .001
    assert sum(p.area for p, *_ in faces) - union.area < outline.area * .001
    assert all(p.area >= min(4., outline.area) - 1e-7 for p, *_ in faces)


@pytest.mark.parametrize('noise', [False, True])
def test_sixty_seeded_roofs_have_the_right_count_and_iou(noise):
    kinds = ['flat', 'shed', 'gable', 'hip', 'gambrel', 'cross', 'sawtooth', 'curved', 'multi', 'odd']
    success, errors = 0, []
    for i in range(60):
        kind = kinds[i % len(kinds)]
        angle = [0, 17, 33, 45][i % 4]
        outline, truth = fixture(kind, angle, [5, 14, 28, 38, 50][i % 5])
        points, slopes, heights = observations(outline, truth, noise, 317 + i)
        result = split_roof(outline, points, slopes, height=heights if kind == 'multi' else None)
        tiled(outline, result)
        ious = [max(p.intersection(t[0]).area / p.union(t[0]).area for p, *_ in result) for t in truth]
        good = len(result) == len(truth) and min(ious) >= (.7 if noise else .8)
        success += good
        if not good:
            errors.append((i, kind, len(result), len(truth), round(min(ious), 3)))
    if success < 54:
        print('seeded roof failures:', errors)
    assert success >= 54, (success, errors)


@pytest.mark.parametrize('kind', ['flat', 'shed', 'gable', 'hip', 'gambrel', 'cross', 'sawtooth', 'curved', 'multi', 'odd'])
def test_kind_uses_only_geometry(kind):
    outline, truth = fixture(kind, 17)
    value = roof_kind(truth, outline)
    assert value['id'] == kind
    assert isinstance(value['sure'], bool)
    assert 'ngói' not in value['label'].lower()


def test_flat_noise_deterministic_unequal_pitches_and_invalid_data():
    outline, truth = fixture('flat')
    points, slopes, _ = observations(outline, truth, True, 57)
    first = split_roof(outline, points, slopes)
    second = split_roof(outline, points, slopes)
    assert len(first) == 1 and first[0][1] is None
    assert [(p.wkb, d, t, z) for p, d, t, z in first] == [(p.wkb, d, t, z) for p, d, t, z in second]
    outline, truth = fixture('gable', 33)
    truth[1] = (*truth[1][:2], math.tan(math.radians(48)), truth[1][3])
    points, slopes, _ = observations(outline, truth, True, 8)
    result = split_roof(outline, points, slopes)
    assert len(result) == 2
    assert max(math.degrees(math.atan(p[2])) for p in result) - min(math.degrees(math.atan(p[2])) for p in result) > 14
    assert split_roof(Polygon(), [], []) == []
    assert len(split_roof(box(0, 0, 3, 5), [[1, 1], [np.nan, 2]], [[np.nan, 0], [1, 1]])) == 1
    with pytest.raises(ValueError):
        split_roof(outline, [[1, 1]], [[1, 0]], weight=[])


def test_holes_many_vertices_small_and_large_roofs_stay_fast_and_tiled():
    theta = np.linspace(0, 2 * np.pi, 201)[:-1]
    outlines = [box(0, 0, 3, 5), box(0, 0, 100, 50),
                Polygon([(15 * np.cos(t), 10 * np.sin(t)) for t in theta], holes=[[(1, 1), (3, 1), (3, 3), (1, 3)]])]
    for outline in outlines:
        x0, y0, x1, y1 = outline.bounds
        x, y = np.meshgrid(np.linspace(x0 + .01, x1 - .01, 76), np.linspace(y0 + .01, y1 - .01, 64))
        points = np.column_stack((x.ravel(), y.ravel()))
        points = points[shapely.contains_xy(outline, *points.T)]
        slopes = np.column_stack((np.where(points[:, 0] < (x0 + x1) / 2, -.4, .4), points[:, 0] * 0))
        start = time.perf_counter(); faces = split_roof(outline, points, slopes); elapsed = time.perf_counter() - start
        tiled(outline, faces)
        assert elapsed < (3 if outline.area > 1000 else 1), elapsed


def test_step_keeps_parallel_decks_without_inventing_their_height():
    outline = box(0, 0, 20, 12)
    points, slopes, _ = observations(outline, [(outline, None, 0., 0.)])
    step = (abs(points[:, 0] - 10) < .4).astype(float)
    result = split_roof(outline, points, slopes, step=step, weight=np.ones(len(points)))
    tiled(outline, result)
    assert len(result) == 2
    assert all(p[3] == pytest.approx(0.) for p in result)
    assert roof_kind(result, outline) == {'id': 'multi', 'label': 'Mái nhiều tầng', 'sure': False}


@pytest.mark.parametrize('jump, expected', [(.39, 1), (.4, 1), (.45, 2), (.6, 2)])
def test_height_steps_respect_the_shared_point_four_metre_tolerance(jump, expected):
    outline = box(0, 0, 20, 12)
    points, slopes, _ = observations(outline, [(outline, None, 0., 0.)])
    heights = np.where(points[:, 0] < 10, 0., jump)
    result = split_roof(outline, points, slopes, height=heights)
    assert len(result) == expected
    tiled(outline, result)
    if expected == 2:
        assert sorted(p[3] for p in result) == pytest.approx([0., jump])


def test_outer_wall_height_derivatives_do_not_fragment_a_flat_roof():
    outline = box(0, 0, 10, 8)
    points, slopes, _ = observations(outline, [(outline, None, 0., 0.)])
    x, y = points.T
    rim = np.minimum.reduce((x, 10 - x, y, 8 - y)) < 1.
    direction = points - np.array((5., 4.))
    direction /= np.linalg.norm(direction, axis=1)[:, None]
    slopes[rim] = direction[rim] * 3.
    result = split_roof(outline, points, slopes)
    assert len(result) == 1 and result[0][1] is None
    tiled(outline, result)
