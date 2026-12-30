"""Fit measured downhill vectors to planes that tile an authoritative roof outline.

split_roof keeps arbitrary directions and pitches, including repeated and curved strips.
The four-direction split_planes and seat_planes remain available to older callers.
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


def _vector_features(v):
    magnitude = np.linalg.norm(v, axis=1)
    unit = np.divide(v, magnitude[:, None], out=np.zeros_like(v), where=magnitude[:, None] > .04)
    return np.column_stack((unit * 3., np.degrees(np.arctan(magnitude)) / 5.))


def _slope_groups(points, slopes, weights, area):
    from scipy.spatial import cKDTree
    tree = cKDTree(points)
    distance, near = tree.query(points, k=min(13, len(points)))
    if near.ndim == 1:
        near, distance = near[:, None], distance[:, None]
    smooth = np.median(slopes[near[:, :min(9, near.shape[1])]], axis=1)
    features = _vector_features(smooth)
    sample = np.unique(np.linspace(0, len(points) - 1, min(1600, len(points))).astype(int))
    seeds = features[sample[np.linspace(0, len(sample) - 1, min(180, len(sample))).astype(int)]].copy()
    source = features[sample]
    for _ in range(9):
        d2 = ((seeds[:, None] - source) ** 2).sum(2)
        kernel = np.exp(-d2 / .72) * (d2 < 6.25)
        seeds = kernel @ source / np.maximum(kernel.sum(1, keepdims=True), 1e-12)
    density = np.exp(-((seeds[:, None] - source) ** 2).sum(2) / .72).sum(1)
    modes = []
    for i in np.argsort(-density, kind='stable'):
        if not modes or min(np.linalg.norm(seeds[i] - m) for m in modes) > 1.12:
            modes.append(seeds[i])
        if len(modes) == 24:
            break
    modes = np.asarray(modes)
    labels = ((features[:, None] - modes) ** 2).sum(2).argmin(1)
    minimum = max(12., len(points) * min(4., area * .15) / max(area, 1.))
    keep = [k for k in range(len(modes)) if weights[labels == k].sum() >= minimum]
    if not keep:
        keep = [int(np.bincount(labels).argmax())]
    modes = modes[keep]
    labels = ((features[:, None] - modes) ** 2).sum(2).argmin(1)
    centres = np.array([np.median(slopes[labels == k], axis=0) for k in range(len(modes))])
    return labels, centres, tree, near, distance


def _straight_cut(normal, offset, bounds):
    x0, y0, x1, y1 = bounds
    centre = np.array(((x0 + x1) / 2, (y0 + y1) / 2))
    origin = centre + normal * (offset - centre @ normal)
    along = np.array((-normal[1], normal[0])) * (math.hypot(x1 - x0, y1 - y0) + 2.)
    return LineString((origin - along, origin + along))


def _harmonize_pitch(vectors, areas):
    vectors = np.asarray(vectors, float).copy()
    size = np.linalg.norm(vectors, axis=1)
    pitch = np.degrees(np.arctan(size))
    groups = list(range(len(vectors)))
    for i in range(len(vectors)):
        for j in range(i):
            if min(size[i], size[j]) < .045 or abs(pitch[i] - pitch[j]) > 6.:
                continue
            # Distinct pitches along one slope may be a real gambrel, rather than estimator noise.
            if vectors[i] @ vectors[j] / (size[i] * size[j]) > .8 and abs(pitch[i] - pitch[j]) > 2.:
                continue
            a, b = groups[i], groups[j]
            groups = [b if g == a else g for g in groups]
    for group in sorted(set(groups)):
        ids = np.flatnonzero(np.array(groups) == group)
        if len(ids) > 1:
            common = float(np.average(size[ids], weights=np.asarray(areas)[ids]))
            vectors[ids] *= common / size[ids, None]
    return vectors


def _parallel_roof(outline, points, slopes, weights):
    """Repeated parallel strips need spatial evidence, even when their pitch distributions overlap."""
    size = np.linalg.norm(slopes, axis=1)
    strong = size > .045
    if strong.mean() < .3:
        return [(p, None, 0., 0.) for p in _polygons(outline)]
    unit = slopes[strong] / size[strong, None]
    moment = np.array([[np.median(unit[:, 0] ** 2), np.median(unit[:, 0] * unit[:, 1])],
                       [np.median(unit[:, 0] * unit[:, 1]), np.median(unit[:, 1] ** 2)]])
    _, eigen = np.linalg.eigh(moment); axis = eigen[:, -1]
    if (abs(unit @ axis) > math.cos(math.radians(28))).mean() < .84:
        return None
    walls = []
    for p in _polygons(outline):
        for d in np.diff(np.asarray(p.exterior.coords), axis=0):
            norm = np.linalg.norm(d)
            if norm > .5:
                walls.extend((d / norm, np.array((-d[1], d[0])) / norm))
    if walls:
        wall = max(walls, key=lambda d: abs(d @ axis))
        if abs(wall @ axis) > math.cos(math.radians(8)):
            axis = wall * np.sign(wall @ axis)
    if axis[0] < -1e-8 or (abs(axis[0]) < 1e-8 and axis[1] < 0):
        axis = -axis
    along, measured = points @ axis, slopes @ axis
    outer = np.array([c for p in _polygons(outline) for c in p.exterior.coords]) @ axis
    lo, hi = outer.min(), outer.max()
    count = int(np.clip((hi - lo) / max(.16, math.sqrt(outline.area / len(points)) * .85), 12, 160))
    edges = np.linspace(lo, hi, count + 1)
    bins = np.clip(np.searchsorted(edges, along, side='right') - 1, 0, count - 1)
    values = np.array([np.median(measured[bins == i]) if (bins == i).any() else np.nan for i in range(count)])
    mass = np.bincount(bins, weights=weights, minlength=count)
    present = np.isfinite(values)
    values = np.interp(np.arange(count), np.flatnonzero(present), values[present])
    mass = np.maximum(mass, .01)
    w, y, yy = (np.r_[0., np.cumsum(a)] for a in (mass, mass * values, mass * values ** 2))
    penalty = .0007 * mass.sum()
    best = np.full(count + 1, np.inf); previous = np.full(count + 1, -1, int); best[0] = -penalty
    minmass = len(points) * min(4., outline.area) / outline.area
    for end in range(1, count + 1):
        starts = np.arange(end)
        span = w[end] - w[starts]
        cost = yy[end] - yy[starts] - (y[end] - y[starts]) ** 2 / span
        allowed = (span >= minmass) & ((end - starts >= 2) | (end == count))
        total = np.where(allowed, best[starts] + cost + penalty, np.inf)
        start = int(total.argmin())
        if np.isfinite(total[start]):
            best[end], previous[end] = total[start], start
    if previous[count] < 0:
        return None
    segments, end = [], count
    while end > 0:
        start = int(previous[end]); segments.append((start, end)); end = start
    segments.reverse()
    if len(segments) > 24:
        return None
    cuts = [_straight_cut(axis, float(edges[b]), outline.bounds) for _, b in segments[:-1]]
    parts = _polygons(outline)
    rings = [r for p in parts for r in (p.exterior, *p.interiors)]
    cells = [c for c in polygonize(unary_union([*rings, *cuts])) if outline.covers(c.representative_point())]
    faces = []
    for cell in cells:
        if cell.area < min(4., outline.area) - 1e-7:
            return None
        here = shapely.contains_xy(cell, *points.T)
        value = float(np.median(measured[here])) if here.any() else 0.
        faces.append((cell, None if abs(value) < .045 else tuple(axis * np.sign(value)), 0. if abs(value) < .045 else abs(value)))
    vectors = _harmonize_pitch([np.zeros(2) if d is None else np.asarray(d) * t for _, d, t in faces], [p.area for p, *_ in faces])
    faces = [(p, d, float(np.linalg.norm(v))) for (p, d, _), v in zip(faces, vectors)]
    seated = _seat_vectors(faces)
    return [(*f, float(z)) for f, z in zip(faces, seated)]


def _seat_vectors(faces, heights=None):
    n = len(faces)
    if not n:
        return []
    gradients = [np.zeros(2) if d is None else np.asarray(d) * t for _, d, t in faces]
    if heights is not None:
        seats = np.asarray(heights, float).copy()
    else:
        rows, rhs = [], []
        for i in range(n):
            for j in range(i):
                edge = faces[i][0].boundary.intersection(faces[j][0].boundary)
                if edge.length < .2:
                    continue
                for part in getattr(edge, 'geoms', [edge]):
                    if part.geom_type != 'LineString' or part.length < .1:
                        continue
                    for p in (part.coords[0], part.coords[-1]):
                        row = np.zeros(n); row[i], row[j] = 1., -1.
                        ci, cj = faces[i][0].centroid, faces[j][0].centroid
                        rows.append(row * math.sqrt(part.length))
                        rhs.append(((np.asarray(p) - (ci.x, ci.y)) @ gradients[i] - (np.asarray(p) - (cj.x, cj.y)) @ gradients[j]) * math.sqrt(part.length))
        seats = np.linalg.lstsq(np.vstack([rows, np.eye(n) * 1e-6]) if rows else np.eye(n),
                                np.r_[rhs, np.zeros(n)] if rows else np.zeros(n), rcond=None)[0]
    low = min(seats[i] - (np.asarray(p) - (face[0].centroid.x, face[0].centroid.y)) @ gradients[i]
              for i, face in enumerate(faces) for p in face[0].exterior.coords)
    return (seats - low).tolist()


def split_roof(outline, points, slopes, *, fold=None, step=None, weight=None, height=None):
    """Fit arbitrary downhill vectors and straight joins in Cartesian metres (x right, y up).

    Returns (polygon, downhill unit vector or None, tan(pitch), centroid height above lowest eave).
    The outline is authoritative; unknown or empty measurements produce one flat proposal.
    """
    import shapely
    outline = shapely.make_valid(outline)
    parts = _polygons(outline)
    if not parts:
        return []
    outline = unary_union(parts)
    points, slopes = np.asarray(points, float).reshape(-1, 2), np.asarray(slopes, float).reshape(-1, 2)
    if len(points) != len(slopes):
        raise ValueError('points and slopes must have the same length')
    n = len(points)
    optional = []
    for name, value in (('weight', weight), ('height', height), ('fold', fold), ('step', step)):
        a = None if value is None else np.asarray(value, float).reshape(-1)
        if a is not None and len(a) != n:
            raise ValueError(name + ' must have one value per point')
        optional.append(a)
    weight, height, fold, step = optional
    valid = np.isfinite(points).all(1) & np.isfinite(slopes).all(1)
    if n:
        valid &= shapely.intersects_xy(outline, *points.T)
    if weight is not None:
        valid &= np.isfinite(weight) & (weight > 0)
    take = np.flatnonzero(valid)
    if len(take) > 6000:
        order = np.lexsort((points[take, 1], points[take, 0]))
        take = take[order[np.linspace(0, len(take) - 1, 6000).astype(int)]]
    if len(take) >= 24:
        # Wall-height jumps contaminate laser derivatives and network slopes beside the eaves.
        inner = shapely.distance(shapely.points(points[take]), outline.boundary) >= .6
        flat_inside = np.linalg.norm(slopes[take[inner]], axis=1) < .045
        if inner.sum() >= max(12, len(take) * .55) and flat_inside.mean() >= .65:
            take = take[inner]
    points, slopes = points[take], slopes[take]
    weight = np.ones(len(points)) if weight is None else np.clip(weight[take], 0, 1)
    height = None if height is None else height[take]
    step = None if step is None else step[take]
    fold = None if fold is None else fold[take]
    if len(points) < 12:
        return [(p, None, 0., 0.) for p in parts]
    magnitude = np.linalg.norm(slopes, axis=1)
    cap = max(.15, float(np.percentile(magnitude, 92)) * 1.5)
    slopes *= np.minimum(1., cap / np.maximum(magnitude, 1e-9))[:, None]
    if height is None and (step is None or np.count_nonzero(np.isfinite(step) & (step > .6)) < 8):
        parallel = _parallel_roof(outline, points, slopes, weight)
        if parallel is not None:
            return parallel
    labels, centres, tree, near, distance = _slope_groups(points, slopes, weight, outline.area)
    # Wall alignment suppresses small network direction errors without quantising arbitrary roofs.
    walls = []
    for part in parts:
        ring = np.asarray(part.exterior.coords)
        for delta in np.diff(ring, axis=0):
            length = np.linalg.norm(delta)
            if length > .5:
                walls.extend((delta / length, np.array((-delta[1], delta[0])) / length))
    for k, centre in enumerate(centres):
        size = np.linalg.norm(centre)
        if size < .045:
            centres[k] = 0.
            continue
        aligned = max(walls, key=lambda d: abs(d @ centre)) if walls else centre / size
        if abs(aligned @ centre) / size > math.cos(math.radians(8)):
            centres[k] = aligned * np.sign(aligned @ centre) * size
    centres = _harmonize_pitch(centres, [max(1., weight[labels == k].sum()) for k in range(len(centres))])
    # Heights distinguish parallel decks, which slope alone cannot identify.
    if height is not None:
        old_centres = list(centres)
        for k, centre in enumerate(old_centres):
            here = np.flatnonzero((labels == k) & np.isfinite(height))
            if len(here) < 30:
                continue
            residual = height[here] + points[here] @ centre
            order = np.argsort(residual, kind='stable')
            gaps = np.flatnonzero(np.diff(residual[order]) > .4 + 1e-6) + 1
            chunks = np.split(order, gaps)
            good = [c for c in chunks if len(c) >= max(12, len(points) * 4 / max(outline.area, 4))]
            if len(good) > 1:
                for chunk in good[1:]:
                    labels[here[chunk]] = len(centres)
                    centres = np.vstack((centres, centre))
    spacing = max(.05, float(np.median(distance[:, 1])) if distance.shape[1] > 1 else math.sqrt(outline.area / len(points)))
    edges = {}
    for j in range(1, min(7, near.shape[1])):
        other = near[:, j]
        ok = (labels != labels[other]) & (distance[:, j] < spacing * 2.8)
        a, b = np.flatnonzero(ok), other[ok]
        for left, right in zip(a, b):
            pair = tuple(sorted((int(labels[left]), int(labels[right]))))
            edges.setdefault(pair, []).append((points[left] + points[right]) / 2)
    cuts = []
    for (a, b), border in sorted(edges.items()):
        border = np.asarray(border)
        if len(border) < 5:
            continue
        normal = centres[a] - centres[b]
        if np.linalg.norm(normal) < .04:
            _, _, vh = np.linalg.svd(border - np.median(border, axis=0), full_matrices=False)
            normal = vh[-1]
        normal /= max(np.linalg.norm(normal), 1e-12)
        projected = border @ normal
        # A real step need not obey the intersection geometry of two continuous planes.
        if np.quantile(projected, .9) - np.quantile(projected, .1) > spacing * 4.:
            centre = np.median(border, axis=0)
            _, _, vh = np.linalg.svd(border - centre, full_matrices=False)
            empirical = vh[-1]
            empirical_q = border @ empirical
            if np.quantile(empirical_q, .9) - np.quantile(empirical_q, .1) < spacing * 2.:
                normal, projected = empirical, empirical_q
        order = np.argsort(projected, kind='stable')
        groups = np.split(order, np.flatnonzero(np.diff(projected[order]) > spacing * 1.8) + 1)
        for group in groups:
            if len(group) < 5:
                continue
            q = projected[group]
            offset = float(np.median(q))
            if np.quantile(q, .9) - np.quantile(q, .1) > spacing * 4.:
                continue
            cuts.append(_straight_cut(normal, offset, outline.bounds))
    # High step/fold responses can expose a join between equal slope vectors.
    step_regions = []
    for boundary, is_step in ((step, True), (fold, False)):
        if boundary is None:
            continue
        marked = points[np.isfinite(boundary) & (boundary > .6)]
        if len(marked) >= 8:
            centre = np.median(marked, axis=0)
            _, _, vh = np.linalg.svd(marked - centre, full_matrices=False)
            normal = vh[-1]
            if np.quantile(abs((marked - centre) @ normal), .8) < spacing * 1.8:
                offset = float(centre @ normal)
                cuts.append(_straight_cut(normal, offset, outline.bounds))
                if is_step:
                    step_regions.append((normal, offset))
    cuts = cuts[:48]
    rings = [r for p in parts for r in (p.exterior, *p.interiors)]
    cells = [c for c in polygonize(unary_union([*rings, *cuts])) if outline.covers(c.representative_point())]
    if not cells:
        cells = parts
    cell_labels = []
    for cell in cells:
        here = shapely.contains_xy(cell, *points.T)
        if here.any():
            votes = np.bincount(labels[here], weights=weight[here], minlength=len(centres))
            cell_labels.append(int(votes.argmax()))
        else:
            c = cell.representative_point()
            cell_labels.append(int(labels[tree.query((c.x, c.y))[1]]))
    if step_regions:
        old_centres, centres, tags = centres, [], {}
        for i, (cell, label) in enumerate(zip(cells, cell_labels)):
            c = cell.representative_point()
            key = (label, *(float(np.array((c.x, c.y)) @ normal) > offset for normal, offset in step_regions))
            if key not in tags:
                tags[key] = len(centres); centres.append(old_centres[label])
            cell_labels[i] = tags[key]
        centres = np.asarray(centres)
    faces = [(p, k) for k in sorted(set(cell_labels))
             for p in _polygons(unary_union([c for c, label in zip(cells, cell_labels) if label == k]))]
    # A sliver pays for an extra plane but explains too little area to keep.
    for _ in range(len(faces) + 24):
        if len(faces) <= 1:
            break
        small = min(range(len(faces)), key=lambda i: faces[i][0].area)
        if len(faces) <= 24 and faces[small][0].area >= min(MIN_FACE_M2, outline.area):
            break
        shape, label = faces[small]
        neighbours = [(shape.boundary.intersection(p.boundary).length, -np.linalg.norm(centres[label] - centres[k]), j)
                      for j, (p, k) in enumerate(faces) if j != small]
        shared, _, j = max(neighbours)
        if shared < 1e-7:
            break
        joined = faces[j][0].union(shape)
        if joined.geom_type != 'Polygon':
            break
        faces[j] = (joined, faces[j][1])
        del faces[small]
    out, seats = [], []
    for polygon, k in sorted(faces, key=lambda f: (round(f[0].centroid.x, 6), round(f[0].centroid.y, 6), f[1])):
        vector = centres[k].copy()
        tan = float(np.linalg.norm(vector))
        out.append((polygon, None if tan < .045 else tuple(vector / tan), 0. if tan < .045 else tan))
        c = polygon.centroid
        here = shapely.contains_xy(polygon, *points.T)
        good = here & np.isfinite(height) if height is not None else np.zeros(len(points), bool)
        seats.append(float(np.median(height[good] + (points[good] - (c.x, c.y)) @ vector)) if good.any() else 0.)
    seated = _seat_vectors(out, seats if height is not None else None)
    return [(*face, float(z)) for face, z in zip(out, seated)]
