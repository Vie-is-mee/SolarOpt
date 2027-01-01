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


def _straight_cut(normal, offset, bounds):
    x0, y0, x1, y1 = bounds
    centre = np.array(((x0 + x1) / 2, (y0 + y1) / 2))
    origin = centre + normal * (offset - centre @ normal)
    along = np.array((-normal[1], normal[0])) * (math.hypot(x1 - x0, y1 - y0) + 2.)
    return LineString((origin - along, origin + along))


def _seat_vectors(faces, heights=None):
    n = len(faces)
    if not n:
        return []
    gradients = [np.zeros(2) if d is None else np.asarray(d) * t for _, d, t in faces]
    if heights is not None and np.isfinite(heights).all():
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
        # Infer missing seats from joins without moving decks that the laser measured.
        seats = np.zeros(n) if heights is None else np.asarray(heights, float).copy()
        missing = np.ones(n, bool) if heights is None else ~np.isfinite(seats)
        seats[missing] = 0.
        if rows:
            system = np.vstack([rows, np.eye(n) * 1e-6])
            seats[missing] = np.linalg.lstsq(system[:, missing], np.r_[rhs, np.zeros(n)] - system @ seats, rcond=None)[0]
    low = min(seats[i] - (np.asarray(p) - (face[0].centroid.x, face[0].centroid.y)) @ gradients[i]
              for i, face in enumerate(faces) for p in face[0].exterior.coords)
    return (seats - low).tolist()


def _directions(outline, vectors, weights, noise):
    # Long walls vote first. A skew roof may also have joins unrelated to its walls.
    corners = np.asarray(outline.simplify(.12).exterior.coords)
    edges = np.diff(corners, axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    normals = []

    def add(v):
        length = np.linalg.norm(v)
        if length > .001 and not any(abs(n @ v) > length * .999 for n in normals):
            normals.append(v / length)

    for i in np.argsort(-lengths):
        if len(normals) >= 8 or lengths[i] < .5:
            break
        x, y = edges[i]
        for v in ((x, y), (-y, x), (x - y, x + y), (x + y, y - x)):
            add(np.array(v))
    if not normals:
        normals.extend(np.eye(2))
    bins = np.rint(vectors / max(.045, noise * 1.6)).astype(int)
    _, ids = np.unique(bins, axis=0, return_inverse=True)
    mass = np.bincount(ids, weights)
    modes = []
    for k in np.argsort(-mass)[:12]:
        if mass[k] < .018 * mass.sum():
            break
        mode = np.median(vectors[ids == k], axis=0)
        for other in modes:
            if np.linalg.norm(mode - other) > max(.07, noise * 2.):
                add(mode - other)
        modes.append(mode)
        if len(normals) >= 14:
            break
    return normals[:14], corners[:-1]


def _local_gradients(points, heights, slopes, near):
    # Fit local heights twice. A chimney or a step must not set the pitch on either side.
    delta = points[near] - points[:, None]
    x, y = delta.transpose(2, 0, 1)
    z = heights[:, None] - heights[near]
    valid = np.isfinite(z) & (x*x + y*y < 1.15**2)
    z = np.where(valid, z, 0.)
    result = slopes.copy()
    for _ in range(2):
        residual = z - x * result[:, :1] - y * result[:, 1:]
        w = valid / (1 + (residual / .22)**2)
        xx, xy, yy, xz, yz = ((v * w).sum(1) for v in (x*x, x*y, y*y, x*z, y*z))
        det = xx * yy - xy**2
        ok = (det > .015) & (det > .035 * (xx + yy)**2)
        result[ok, 0] = ((yy*xz - xy*yz)[ok] / det[ok])
        result[ok, 1] = ((xx*yz - xy*xz)[ok] / det[ok])
    return result


def _evidence(points, slopes, height, spacing, weight):
    from scipy.spatial import cKDTree
    tree = cKDTree(points)
    count = int(np.clip(math.pi * (.95 / spacing)**2, 9, min(160, len(points))))
    ranks = np.r_[1:10, np.linspace(10, count, min(count - 9, 30), dtype=int)]
    distances, near = tree.query(points, k=ranks)
    if height is not None and np.isfinite(height).sum() >= 12:
        # Differentiating through a step would erase it on two parallel pitched decks.
        centre = np.median(slopes, axis=0)
        if np.median(np.linalg.norm(slopes - centre, axis=1)) > 1e-6:
            slopes = _local_gradients(points, height, slopes, near)
    # Median smoothing bounds an isolated spike's influence on lines and on their price.
    smooth = np.median(slopes[near[:, :9]], axis=1)
    variation = np.linalg.norm(slopes - smooth, axis=1)
    interior = weight >= .5 * weight.max()
    near_diff = np.linalg.norm(smooth - smooth[near[:, -1]], axis=1)
    noise = float(np.quantile((variation + .65 * near_diff)[interior], .6))
    scale = max(.15, float(np.quantile(np.linalg.norm(smooth[interior], axis=1), .75)))
    magnitude = np.linalg.norm(smooth, axis=1)
    # Wall returns and tall obstacles can dwarf the signal on an otherwise shallow deck.
    typical = max(.12, float(np.median(magnitude[interior])))
    if noise > .005:
        weight *= np.minimum(1., (3. * typical / np.maximum(magnitude, .01))**2)
    bounded = smooth / np.maximum(scale, magnitude / 1.5)[:, None]
    # Each local change votes for its midpoint; parallel changes must agree over a stretch.
    a, j = np.nonzero((distances[:, 1:5] < 2.2 * spacing) & (near[:, 1:5] > np.arange(len(points))[:, None]))
    b = near[a, j + 1]
    edge = (points[a] + points[b]) / 2
    contrast = np.linalg.norm(bounded[a] - bounded[b], axis=1)
    jump = np.zeros(len(edge), bool)
    if height is not None:
        dz = height[b] - height[a] + ((points[b] - points[a]) * (smooth[b] + smooth[a])).sum(1) / 2
        jump = abs(dz) > .4 + 1e-6
    support = np.minimum(weight[a], weight[b])
    return smooth, bounded, min(.6, noise / scale), noise, edge, contrast * support, jump * support


def _line_pool(points, normals, corners, spacing, edge=None, change=None, jumps=None, step=None, fold=None):
    # Work with projected bins, never a candidate × observation × vector tensor.
    pool = []
    for normal in normals:
        pos = points @ normal
        lo, hi = pos.min(), pos.max()
        count = max(2, min(200, round((hi - lo) / max(.12, spacing * .65))))
        width = (hi - lo) / count
        if width < 1e-8:
            continue
        offsets = lo + width * np.arange(1, count)
        cs = corners @ normal
        anchors = np.sort(np.r_[cs, (cs.min() + cs.max()) / 2])
        right = np.searchsorted(anchors, offsets).clip(1, len(anchors) - 1)
        closest = right - (abs(offsets - anchors[right-1]) < abs(offsets - anchors[right]))
        snap = abs(offsets - anchors[closest]) < width * .6
        offsets[snap] = anchors[closest[snap]]
        bins = np.searchsorted(offsets, pos)
        bonus = 1. + .18 * snap
        if edge is None:
            pool.append((normal, offsets, bins, bonus, np.zeros_like(offsets)))
            continue
        projection = edge @ normal
        def hist(q, w):
            i = np.rint((q - lo) / width).astype(int).clip(0, count)
            return np.bincount(i, w, minlength=count + 1)[1:-1] * spacing
        support = hist(projection, change)
        levels = hist(projection, jumps)
        for hint, values in ((step, levels), (fold, support)):
            if hint is not None:
                votes = hist(pos, np.where(np.isfinite(hint) & (hint > .6), hint, 0.))
                values += np.maximum(votes - np.median(votes) * 2, 0.)
        # Keep sharp peaks when several bands of a curved roof sit close together.
        support = np.convolve(support, [.25, 1., .25], 'full')[1:-1]
        levels = np.convolve(levels, [.5, 1., .5], 'full')[1:-1]
        # A wide band of hints crossed at an angle is not a second step.
        levels[levels < max(1.8, .55 * max(levels))] = 0.
        bonus += np.minimum(1.6, support / 4.)
        pool.append((normal, offsets, bins, bonus, levels))
    if pool:
        strongest = max(max(entry[-1]) for entry in pool)
        for *_, levels in pool:
            levels[levels < strongest * .42] = 0.
    return pool


def _cuts(pool, measured, weight, price, spacing):
    ids, selected = np.zeros(len(weight), int), []
    for _ in range(MAX_LINES):
        cells = ids.max() + 1
        best, choice = price, None
        for normal, offsets, bins, bonus, levels in pool:
            n = len(offsets) + 1
            index = ids * n + bins
            def cum(v):
                return np.bincount(index, v, minlength=cells*n).reshape(cells, n).cumsum(1)
            mass = cum(weight)
            left, right = mass[:, :-1], mass[:, -1:] - mass[:, :-1]
            factor = left * right / np.maximum(mass[:, -1:], 1e-9)
            gain = np.zeros(len(offsets))
            for column in measured.T:
                sums = cum(weight * column)
                diff = sums[:, :-1] / np.maximum(left, 1e-9) - (sums[:, -1:] - sums[:, :-1]) / np.maximum(right, 1e-9)
                gain += (factor * diff**2).sum(0)
            worth = gain * bonus + np.where(levels >= 1.8, price * levels / 1.8, 0.)
            worth[bonus == 0] = 0.
            k = int(worth.argmax())
            if worth[k] > best:
                best = worth[k]
                choice = normal, offsets[k], bins > k, levels[k] >= 1.8
        if choice is None:
            break
        normal, offset, side, level = choice
        selected.append((normal, offset, level))
        ids = np.unique(ids * 2 + side, return_inverse=True)[1]
        for axis, positions, _, bonus, _ in pool:
            if abs(normal @ axis) > .999:
                bonus[abs(positions - offset) < max(1.25, spacing * 2.5)] = 0.
    return selected


def _refit(cuts, edge, change, jumps, spacing, corners):
    # A voting bin only proposes a join. Recover its position from actual transitions.
    result = []
    for n, offset, level in cuts:
        q = edge @ n
        mass = jumps if level else change
        close = np.flatnonzero((abs(q - offset) < max(.18, spacing)) & (mass > .05))
        if len(close) >= 3 and mass[close].sum() * spacing >= .7:
            ordered = close[np.argsort(q[close])]
            acc = np.cumsum(mass[ordered])
            offset = q[ordered[np.searchsorted(acc, acc[-1] / 2)]]
        anchors = corners @ n
        snap = anchors[np.argmin(abs(anchors - offset))]
        if abs(snap - offset) < spacing * .55:
            offset = snap
        result.append((n, offset, level))
    return result


def _step_on_edge(line, va, vb, za, zb):
    if line.length < 2. - 1e-6 or not np.isfinite(za + zb):
        return False
    count = max(8, min(80, math.ceil(line.length / .25)))
    positions = (np.arange(count) + .5) / count
    xy = shapely.get_coordinates(shapely.line_interpolate_point(line, positions, normalized=True))
    jumps = za - zb - xy @ (va - vb)
    return (abs(np.median(jumps)) > .4 + 1e-6 and
            np.mean(abs(jumps) > .4 + 1e-6) * line.length >= 2. - 1e-6)


def _join_cells(outline, cuts, points, slopes, measured, weights, price, height):
    lines = [_straight_cut(n, q, outline.bounds) for n, q, _ in cuts]
    network = shapely.unary_union([outline.boundary, *lines], grid_size=1e-8)
    polygons = [p for p in polygonize(network) if outline.covers(p.representative_point())]
    if len(polygons) <= 1:
        return [outline]
    neighbours = {i: {} for i in range(len(polygons))}
    tree = shapely.STRtree(polygons)
    for i, p in enumerate(polygons):
        for j in tree.query(p, predicate='touches'):
            if j >= i:
                continue
            line = p.boundary.intersection(polygons[j].boundary)
            if line.length > 1e-7:
                neighbours[i][j] = neighbours[j][i] = line
    members = {i: np.flatnonzero(shapely.contains_xy(p, *points.T)) for i, p in enumerate(polygons)}
    areas = [p.area for p in polygons]
    groups = {i: [p] for i, p in enumerate(polygons)}
    def stats(i):
        rows = members[i]
        mass = weights[rows].sum()
        core = rows[weights[rows] >= .45 * weights.max()]
        if len(core) < 4:
            core = rows
        vector = np.median(slopes[core], axis=0) if len(core) else np.zeros(2)
        centre = weights[rows] @ measured[rows] / max(1e-9, mass)
        offset = np.nan
        if height is not None and len(rows):
            z = height[core] + points[core] @ vector
            if np.isfinite(z).any():
                offset = np.median(z[np.isfinite(z)])
        return mass, centre, vector, offset
    fits = {i: stats(i) for i in groups}
    def cost(i, j, line):
        ma, a, va, za = fits[i]
        mb, b, vb, zb = fits[j]
        gain = ma * mb / max(ma + mb, 1e-9) * np.sum((a - b)**2)
        if height is not None and min(ma, mb) > .5 and _step_on_edge(line, va, vb, za, zb):
            gain += price * 2
        elif height is None and line.length >= 2. - 1e-6:
            middle = np.array(line.interpolate(.5, normalized=True).coords[0])
            if any(level and abs(middle @ n - q) < 1e-5 for n, q, level in cuts):
                gain += price * 2
        return gain, -line.length, i, j
    costs = {(i,j): cost(i,j,line) for i in groups for j,line in neighbours[i].items() if j < i}
    while costs:
        lowest = min(costs.values())
        if lowest[0] >= price and len(groups) <= 24:
            small = [v for v in costs.values() if min(areas[v[2]], areas[v[3]]) < MIN_FACE_M2]
            if not small:
                break
            lowest = min(small, key=lambda v: (v[1], v[0]))
        _, _, i, j = lowest
        groups[i].extend(groups.pop(j))
        members[i] = np.r_[members[i], members.pop(j)]
        areas[i] += areas[j]
        fits[i] = stats(i)
        del neighbours[i][j], neighbours[j][i]
        del costs[max(i, j), min(i, j)]
        for k, line in neighbours.pop(j).items():
            del neighbours[k][j], costs[max(j, k), min(j, k)]
            if k in neighbours[i]:
                line = neighbours[i][k].union(line)
            neighbours[i][k] = neighbours[k][i] = line
        for k, line in neighbours[i].items():
            costs[max(i, k), min(i, k)] = cost(i, k, line)
    return [p for pieces in groups.values() for p in _polygons(unary_union(pieces))]


def split_sense(outline, points, slopes, roof, height):
    """Fit RoofSense's 30 cm maps in metres. The height channel is a weak cue for cuts."""
    if outline.is_empty or outline.area <= 0:
        return []
    points, slopes = np.asarray(points, float).reshape(-1, 2), np.asarray(slopes, float).reshape(-1, 2)
    roof, height = np.asarray(roof, float).ravel(), np.asarray(height, float).ravel()
    if not len(points) == len(slopes) == len(roof) == len(height):
        raise ValueError('RoofSense needs one slope, roof score and height per point')
    valid = np.isfinite(points).all(1) & np.isfinite(slopes).all(1) & np.isfinite(roof)
    if not valid.all():
        points, slopes, roof, height = (v[valid] for v in (points, slopes, roof, height))
    if len(points) < 12:
        return [(outline, None, 0., 0.)]
    if len(points) > 5000:
        take = np.linspace(0, len(points) - 1, 5000, dtype=int)
        points, slopes, roof, height = (v[take] for v in (points, slopes, roof, height))

    # Vote modulo 90 degrees so perpendicular walls support the same pair of axes.
    def vote(v, w):
        return np.sum(w * np.exp(4j * np.arctan2(v[:, 1], v[:, 0]))) / max(.001, w.sum())

    walls = np.diff(np.asarray(outline.exterior.coords), axis=0)
    size = np.linalg.norm(slopes, axis=1)
    axis = 2 * vote(walls, np.linalg.norm(walls, axis=1)) + vote(slopes, np.minimum(size, 1.)**2)
    angle = np.angle(axis) / 4
    c, s = math.cos(angle), math.sin(angle)
    diagonal = np.array([[c-s, c+s], [c+s, s-c]]) / math.sqrt(2)
    normals = np.vstack(([[c, s], [-s, c]], diagonal))
    corners = np.asarray(outline.simplify(.12).exterior.coords)[:-1]
    spacing = math.sqrt(outline.area / len(points))
    distance = shapely.distance(shapely.points(points), outline.boundary)
    weight = np.clip(distance / .8, .16, 1.) * (.4 + .6 * np.clip(roof, 0., 1.))
    mass = weight * (outline.area / weight.sum())

    # Limit each vector's vote and the total influence of height on large buildings.
    pitched = np.clip((size - .06) / .17, 0., 1.)
    measured = np.isfinite(height)
    level = np.zeros_like(height)
    if measured.any():
        dz = height[measured] - np.median(height[measured])
        level[measured] = np.clip(dz / 3., -1., 1.) * min(.5, 5. / math.sqrt(outline.area))
    features = np.c_[slopes / np.maximum(size, .30)[:, None], .8 * pitched, level]
    pool = _line_pool(points, normals, corners, spacing)
    price = 1. + .014 * outline.area
    cuts = _cuts(pool, features, mass, price, spacing)
    # A faded eave can produce a parallel duplicate of an otherwise clear gable.
    if len(cuts) > 1 and outline.area > .94 * outline.minimum_rotated_rectangle.area:
        for normal in normals[:2]:
            along = points @ normal
            side = np.sign(along - (along.min() + along.max()) / 2)
            aligned = side * (slopes @ normal) > np.maximum(.14, .94 * size)
            if all(aligned[side == k].sum() > .75 * (side == k).sum() for k in (-1, 1)):
                # Preserve gradual changes in pitch on vaults and broken slopes.
                lo, hi = np.percentile(size[aligned], [25, 75])
                if lo < .7 * hi:
                    continue
                ridge = next((cut for cut in cuts if abs(cut[0] @ normal) > .99), None)
                if ridge is not None:
                    cuts = [ridge]
                break
    # On a pitched plane a change in elevation alone is expected, not a second deck.
    features[:, -1] *= 1. - pitched
    parts = _join_cells(outline, cuts, points, slopes, features, mass, price, None) if cuts else [outline]
    faces = []
    for part in parts:
        inside = shapely.contains_xy(part.buffer(-.45), *points.T)
        if inside.sum() < 6:
            inside = shapely.contains_xy(part, *points.T)
        vector = np.zeros(2)
        if inside.any():
            # Mixed edge pixels damp the inferred slope near folds.
            core = inside & (size >= np.percentile(size[inside], 35))
            vector = np.median(slopes[core], axis=0)
        pitch = float(np.linalg.norm(vector))
        faces.append((part, vector / pitch, pitch) if pitch >= .1 else (part, None, 0.))
    return [(*face, z) for face, z in zip(faces, _seat_vectors(faces))]



def tidy_sense(outline, faces, points, slopes, roof, *, price=.001):
    """Optional post-split candidate; production keeps split_sense until both city audits pass."""
    from .roof_fit import tidy_junctions
    points, slopes = np.asarray(points,float).reshape(-1,2), np.asarray(slopes,float).reshape(-1,2)
    roof = np.asarray(roof,float).ravel()
    if len(points)!=len(slopes) or len(points)!=len(roof) or not math.isfinite(price) or price<0:
        raise ValueError('Tidying needs finite nonnegative pricing and one vector and weight per point.')
    valid = np.isfinite(points).all(1)&np.isfinite(slopes).all(1)&np.isfinite(roof)
    points,slopes,weights = points[valid],slopes[valid],.4+.6*np.clip(roof[valid],0.,1.)
    if not len(points) or len(faces)<2: return faces
    pieces = []
    for p,d,t,z in faces:
        v = np.zeros(2) if d is None else np.asarray(d)*t
        pieces.append((p,-v[0],-v[1],float(z+v@np.asarray(p.centroid.coords[0]))))
    def loss(group):
        total = 0.; mass = 0.
        for p,a,b,_ in group:
            inside = shapely.intersects_xy(p,*points.T)
            total += float(weights[inside]@np.minimum(np.sum((slopes[inside]+(a,b))**2,axis=1),1.))
            mass += weights[inside].sum()
        return total,max(1.,mass)
    def supported(before,after):
        old,mass = loss(before); new,_ = loss(after)
        return new <= old+price*mass+1e-10
    def joins(group):
        found = []
        tree = shapely.STRtree([p for p,*_ in group])
        for i,(p,*plane) in enumerate(group):
            for j in tree.query(p,predicate='intersects'):
                if j>=i: continue
                seam = p.boundary.intersection(group[j][0].boundary)
                if seam.length<1e-7: continue
                coords = [q for part in getattr(seam,'geoms',[seam]) if part.geom_type=='LineString' for q in part.coords]
                if not coords: continue
                diff = np.subtract(plane,group[j][1:])
                gap = max(abs(diff@np.array([*q,1.])) for q in coords)
                found.append((i,int(j),seam,gap))
        return found
    changed = True
    while changed:
        changed = False
        for i,j,_,gap in joins(pieces):
            if gap>.05: continue
            p,*a = pieces[i]; q,*b = pieces[j]
            na,nb = np.r_[-np.array(a[:2]),1.],np.r_[-np.array(b[:2]),1.]
            angle = math.degrees(math.acos(np.clip(na@nb/np.linalg.norm(na)/np.linalg.norm(nb),-1.,1.)))
            if angle>=4.: continue
            shape = p.union(q)
            if shape.geom_type!='Polygon' or not shape.is_valid or shape.interiors: continue
            plane = (np.array(a)*p.area+np.array(b)*q.area)/(p.area+q.area)
            merged = (shape,*plane)
            if supported([pieces[i],pieces[j]],[merged]):
                pieces = [piece for k,piece in enumerate(pieces) if k not in (i,j)]+[merged]
                changed = True; break
    neighbours = joins(pieces); parents = list(range(len(pieces)))
    def root(i):
        while parents[i]!=i: i=parents[i]
        return i
    for i,j,_,gap in neighbours:
        if gap<.4-1e-9: parents[root(i)] = root(j)
    groups = {}
    for i in range(len(pieces)): groups.setdefault(root(i),[]).append(i)
    directions = []
    ring = list(outline.exterior.coords)
    for p,q in zip(ring,ring[1:]):
        if math.dist(p,q)>1e-7:
            angle = math.atan2(q[1]-p[1],q[0]-p[0])
            directions.extend((angle%math.pi,(angle+math.pi/4)%math.pi))
    for indices in groups.values():
        if len(indices)<2 or any(i in indices and j in indices and gap>=.4-1e-9 for i,j,_,gap in neighbours): continue
        before = [pieces[i] for i in indices]; region = unary_union([p for p,*_ in before]).simplify(1e-8)
        if region.geom_type!='Polygon' or region.interiors: continue
        planes = np.asarray([piece[1:] for piece in before]); local = {value:i for i,value in enumerate(indices)}; rows = []
        for i,j,seam,gap in neighbours:
            if i not in local or j not in local or gap>=.4-1e-9: continue
            diff = planes[local[i],:2]-planes[local[j],:2]
            if np.linalg.norm(diff)<1e-9: continue
            angle = math.atan2(diff[0],-diff[1])%math.pi
            target = min(directions,key=lambda v:abs((v-angle+math.pi/2)%math.pi-math.pi/2))
            if abs((target-angle+math.pi/2)%math.pi-math.pi/2)>math.radians(7): continue
            tangent = np.array([math.cos(target),math.sin(target)])
            row = np.zeros((len(before),2)); row[local[i]]=tangent; row[local[j]]=-tangent; rows.append(row.ravel())
        if rows:
            a = np.asarray(rows); vector = planes[:,:2].ravel(); inverse = np.repeat([1/p.area for p,*_ in before],2)
            vector -= inverse*(a.T@np.linalg.lstsq((a*inverse)@a.T,a@vector,rcond=None)[0])
            gradients = vector.reshape(-1,2)
            for i,(p,*_) in enumerate(before): planes[i,2] += (planes[i,:2]-gradients[i])@np.asarray(p.centroid.coords[0])
            planes[:,:2] = gradients
        rect = list(region.minimum_rotated_rectangle.exterior.coords)
        limit = max(.5,.06*min(math.dist(p,q) for p,q in zip(rect,rect[1:])))
        try: after,_ = tidy_junctions(region,[(piece[0],*plane) for piece,plane in zip(before,planes)],limit)
        except (ValueError,np.linalg.LinAlgError): continue
        after = [(p.simplify(1e-7),a,b,c) for p,a,b,c in after]
        if supported(before,after):
            for i,piece in zip(indices,after): pieces[i] = piece
    result = []
    for p,a,b,c in pieces:
        pitch = math.hypot(a,b); down = np.array([-a,-b])/pitch if pitch>1e-9 else None
        result.append((p,down,pitch,float(a*p.centroid.x+b*p.centroid.y+c)))
    return result


def _fit_part(outline, points, slopes, weight, height, fold, step):
    spacing = max(.05, math.sqrt(outline.area / len(points)))
    distance = shapely.distance(shapely.points(points), outline.boundary)
    weight *= np.clip((distance - .35) / 1.05, .12, 1.)
    weight[(distance < 1.25) & (np.linalg.norm(slopes, axis=1) > 1.8)] *= .01
    smooth, bounded, ratio, noise, edge, change, jumps = _evidence(points, slopes, height, spacing, weight)
    normals, corners = _directions(outline, smooth, weight, noise)
    # A step across parallel decks can run independently of every wall and slope.
    strong = jumps > .25
    if strong.sum() >= 6:
        values, axes = np.linalg.eigh(np.cov(edge[strong].T, aweights=jumps[strong]))
        if values[0] < .04 * values[1] and all(abs(n @ axes[:, 0]) < .999 for n in normals):
            normals.append(axes[:, 0])
    pool = _line_pool(points, normals, corners, spacing, edge, change, jumps, step, fold)
    price = .16 + .002 * outline.area + (4. + .018 * outline.area) * ratio**2
    # A derivative shared by a whole laser cell does not constitute independent votes.
    if noise > .005:
        price += min(1., ratio * 8) * (1.8 + .006 * outline.area)
    # Collinear bands are well constrained across their full length even at close pitches.
    eigen = np.linalg.eigvalsh((bounded * weight[:, None]).T @ bounded)
    if eigen[1] > 0 and eigen[0] < .035 * eigen[1]:
        price *= .12 if height is None else .35
    mass = weight * outline.area / len(points)
    cuts = _cuts(pool, bounded, mass, price, spacing)
    cuts = _refit(cuts, edge, change, jumps, spacing, corners)
    shapes = _join_cells(outline, cuts, points, smooth, bounded, mass, price, height) if cuts else [outline]
    out, seats = [], []
    for polygon in shapes:
        here = shapely.contains_xy(polygon, *points.T)
        core = here & (weight >= .5 * weight.max())
        vector = np.median(smooth[core if core.sum() >= 6 else here], axis=0) if here.any() else np.zeros(2)
        tan = float(np.linalg.norm(vector))
        if tan < .045:
            vector[:] = 0.
        out.append((polygon, None if tan < .045 else tuple(vector / tan), 0. if tan < .045 else tan))
        c = polygon.centroid
        good = (core if core.sum() >= 6 else here) & np.isfinite(height) if height is not None else np.zeros(len(points), bool)
        seats.append(float(np.median(height[good] + (points[good] - (c.x, c.y)) @ vector)) if good.any() else np.nan)
    seated = _seat_vectors(out, seats if height is not None else None)
    return [(*face, float(z)) for face, z in zip(out, seated)]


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
    result = []
    for p in parts:
        rows = take if len(parts) == 1 else take[shapely.intersects_xy(p, *points[take].T)]
        if len(rows) < 12:
            result.append((p, None, 0., 0.))
            continue
        weights = np.ones(len(rows)) if weight is None else np.clip(weight[rows], 0, 1)
        extra = [None if a is None else a[rows] for a in (height, fold, step)]
        if height is None and extra[2] is not None:
            # Learned soft steps need strong evidence; exact geometric step hints stay intact.
            extra[2] = np.clip((extra[2] - .85) / .15, 0., 1.)
        result.extend(_fit_part(p, points[rows], slopes[rows], weights, *extra))
    return sorted(result, key=lambda f: (f[0].centroid.x, f[0].centroid.y))
