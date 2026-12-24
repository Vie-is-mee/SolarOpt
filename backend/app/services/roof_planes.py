"""From "which way does each spot slope" to clean roof planes.

A roof is cut by straight lines: ridges and valleys run along the walls, hips and cross-gable valleys at 45 degrees
between them. Lines are added one at a time while each explains enough more of the measured slopes, so a plain gable
stays two rectangles however noisy the picture, and an L of three gables gets the lines it needs. The planes always
fill the outline exactly.
"""
from __future__ import annotations

import math

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union

FLAT_TAN = .14                 # below 8 degrees a roof is treated as flat
DIRECTIONS = np.array([(1, 0), (-1, 0), (0, 1), (0, -1)], float)     # downhill, in the drawing (x right, y up)
MIN_FACE_M2 = 4.
MAX_LINES = 14


def _line(kind, c):
    """Signed side test and the drawn line for x=c, y=c, x-y=c, x+y=c."""
    big = 1e4
    return {'x': (lambda p: p[:, 0] > c, [(c, -big), (c, big)]), 'y': (lambda p: p[:, 1] > c, [(-big, c), (big, c)]),
            'd': (lambda p: p[:, 0] - p[:, 1] > c, [(c - big, -big), (c + big, big)]),
            'u': (lambda p: p[:, 0] + p[:, 1] > c, [(c - big, big), (c + big, -big)])}[kind]


def _score(ids, gain):
    n = ids.max() + 1
    return np.stack([np.bincount(ids, gain[:, k], n) for k in range(gain.shape[1])], 1).max(1).sum()


def split_planes(outline: Polygon, points, slopes):
    """`points` (n, 2) metres inside the outline, `slopes` (n, 2) downhill tan of pitch there.
    Returns [(polygon, direction index or None, tan of pitch)], or [] for a flat roof."""
    size = np.hypot(*slopes.T)
    if len(points) < 40 or (size > FLAT_TAN).mean() < .3:
        return []
    pitch = float(np.clip(np.median(size[size > FLAT_TAN]), .16, 1.4))
    # How much better than "flat" each direction explains a spot; clipped so one bad patch cannot decide a cut.
    gain = np.clip(np.concatenate([np.zeros((len(points), 1)), 2 * (slopes @ DIRECTIONS.T) / pitch - 1], 1), -1.2, 1.2)
    spot = outline.area / len(points)
    if len(points) > 4000:
        keep = np.random.default_rng(0).choice(len(points), 4000, replace=False)
        few, few_gain, few_spot = points[keep], gain[keep], outline.area / 4000
    else:
        few, few_gain, few_spot = points, gain, spot
    corners = np.array(outline.exterior.coords[:-1])
    x0, y0, x1, y1 = outline.bounds
    candidates = [('x', c, 1.) for c in np.arange(x0 + .9, x1 - .8, .2)] + [('y', c, 1.) for c in np.arange(y0 + .9, y1 - .8, .2)]
    candidates += [(k, v, .8) for k, vs in (('x', corners[:, 0]), ('y', corners[:, 1]), ('d', corners[:, 0] - corners[:, 1]), ('u', corners.sum(1))) for v in np.unique(vs.round(2))]
    middle = [('x', (x0 + x1) / 2, .8), ('y', (y0 + y1) / 2, .8)]
    diagonals = [(k, c, 1.3) for k, lo, hi in (('d', x0 - y1, x1 - y0), ('u', x0 + y0, x1 + y1)) for c in np.arange(lo + 1, hi - 1, .5)]
    pool = [(k, c, w, _line(k, c)[0](few)) for k, c, w in candidates + middle + diagonals]
    pool = [p for p in pool if 0 < p[3].mean() < 1]
    price = (2.2 + .012 * outline.area) / few_spot
    ids, lines, current = np.zeros(len(few), int), [], _score(np.zeros(len(few), int), few_gain)
    while pool and len(lines) < MAX_LINES:
        worth = [_score(ids * 2 + side, few_gain) - current - w * price for _, _, w, side in pool]
        i = int(np.argmax(worth))
        if worth[i] <= 0:
            # A cross gable needs two lines before either pays: look one step further before giving up.
            order = np.argsort(worth)[-24:]
            best = (0, None)
            for a in range(len(order)):
                both = ids * 2 + pool[order[a]][3]
                for b in range(a):
                    v = _score(both * 2 + pool[order[b]][3], few_gain) - current - (pool[order[a]][2] + pool[order[b]][2]) * price
                    if v > best[0]:
                        best = (v, (order[a], order[b]))
            if best[1] is None:
                break
            chosen = [pool[j] for j in best[1]]
        else:
            chosen = [pool[i]]
        for k, c, _, side in chosen:
            lines.append((k, c))
            ids = np.unique(ids * 2 + side, return_inverse=True)[1]
        current = _score(ids, few_gain)
    cuts = [LineString(_line(k, c)[1]).intersection(outline.buffer(.5)) for k, c in lines]
    cells = [c for c in polygonize(unary_union([outline.exterior, *cuts])) if outline.contains(c.representative_point())]
    totals = np.array([gain[shapely.contains_xy(c, *points.T)].sum(0) for c in cells])
    return _merge(outline, cells, totals, points, slopes, pitch)


def _merge(outline, cells, totals, points, slopes, pitch):
    """Joins equal neighbours, gives slivers to the neighbour they touch most, and measures each plane."""
    label = [int(t.argmax()) for t in totals]
    for _ in range(12):
        faces = [(g, k) for k in set(label) for g in _polygons(unary_union([c for c, l in zip(cells, label) if l == k]))]
        small = sorted((f for f in faces if f[0].area < MIN_FACE_M2 or f[0].buffer(-.45).is_empty), key=lambda f: f[0].area)
        if not small or len(faces) == 1:
            break
        face, own = small[0]
        near = [(face.exterior.intersection(g.exterior).length, k) for g, k in faces if g is not face and k != own]
        touch = {k: sum(v for v, q in near if q == k) for _, k in near}
        if not touch or max(touch.values()) <= 0:
            break
        new = max(touch, key=touch.get)
        label = [new if l == own and face.contains(c.representative_point()) else l for c, l in zip(cells, label)]
    out = []
    for face, k in faces:
        inner = face.buffer(-.6)
        here = shapely.contains_xy(inner if inner.area > 1 else face, *points.T)
        tan = float(np.median(slopes[here] @ DIRECTIONS[k - 1])) if k and here.any() else 0.
        out.append([face, k - 1 if k else None, tan if k else 0.])
    sloped = [f for f in out if f[1] is not None]
    if not sloped:
        return []
    # Builders use one pitch per roof: planes that nearly agree get the same one, so ridges and hips meet.
    common = float(np.average([f[2] for f in sloped], weights=[f[0].area for f in sloped]))
    for f in sloped:
        if abs(math.degrees(math.atan(f[2])) - math.degrees(math.atan(common))) < 9:
            f[2] = common
        f[2] = float(np.clip(f[2], .08, 1.7))
    return [tuple(f) for f in out]


def _polygons(shape):
    if shape.is_empty:
        return []
    return [shape] if shape.geom_type == 'Polygon' else [g for p in getattr(shape, 'geoms', []) for g in _polygons(p)]


def _z(face, p):
    polygon, k, tan = face
    c = polygon.centroid
    return 0. if k is None else -tan * float((np.array(p) - (c.x, c.y)) @ DIRECTIONS[k])


def seat_planes(faces):
    """Height of each plane at its centroid above the lowest eave, so that planes meet along shared edges."""
    n, rows, values = len(faces), [], []
    for i in range(n):
        for j in range(i):
            edge = faces[i][0].exterior.intersection(faces[j][0].exterior)
            if edge.length < .4:
                continue
            for part in getattr(edge, 'geoms', [edge]):
                if part.length < .2:
                    continue
                for p in (part.coords[0], part.coords[-1]):
                    row = np.zeros(n); row[i], row[j] = 1, -1
                    rows.append((row, _z(faces[j], p) - _z(faces[i], p), part.length))
    h = np.zeros(n)
    active = rows
    for _ in range(4):
        if not active:
            break
        w = np.sqrt([r[2] for r in active])
        A = np.concatenate([np.array([r[0] for r in active]) * w[:, None], np.eye(n) * 1e-3])
        b = np.concatenate([np.array([r[1] for r in active]) * w, np.zeros(n)])
        h = np.linalg.lstsq(A, b, rcond=None)[0]
        # Edges that cannot meet (a step between two roofs) are let go, worst first.
        off = [abs(r[0] @ h - r[1]) for r in active]
        if max(off) < .35:
            break
        active = [r for r, o in zip(active, off) if o < max(.35, max(off) * .6)]
    # Every connected group rests on the eave with its lowest corner.
    group = list(range(n))
    for row, _, _ in active:
        a, b = np.flatnonzero(row)
        old, new = group[a], group[b]
        group = [new if g == old else g for g in group]
    for g in set(group):
        members = [i for i in range(n) if group[i] == g]
        low = min(h[i] + _z(faces[i], p) for i in members for p in faces[i][0].exterior.coords)
        for i in members:
            h[i] -= low
    return h
