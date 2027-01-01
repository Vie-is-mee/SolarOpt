"""Conservative labels from moved 3DBAG planes and AHN; no Vietnamese accuracy claim."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np
import shapely
from shapely.affinity import affine_transform, translate
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ml.roofsense.build_dataset import paint
from ml.roofdetail.spec import GSD, ROOF, FOLD, STEP, OBJECT, RIM, SLOPE_BITS, bit


def _parts(shape):
    return [p for p in getattr(shape, 'geoms', [shape]) if p.geom_type == 'Polygon' and p.area > 0]


def _mask(shape, size):
    out = np.zeros(size, np.uint8)
    for p in _parts(shape):
        paint(out, [np.asarray(p.exterior.coords), *[np.asarray(r.coords) for r in p.interiors]], 1)
    return out.astype(bool)


def _window(shape, n):
    x0, y0, x1, y1 = shape.bounds
    x, y = max(0, int(x0)), max(0, int(y0))
    right, bottom = min(n, math.ceil(x1) + 1), min(n, math.ceil(y1) + 1)
    return (slice(y, bottom), slice(x, right)), _mask(translate(shape, -x, -y), (bottom - y, right - x)), x, y


def _features(area, info):
    data = json.loads((area / 'planes.json').read_text(encoding='utf-8'))
    features = data.get('features', []) if isinstance(data, dict) else data
    groups = {}
    span, x0, y0 = float(info.get('span', 320)), float(info['x0']), float(info['y0'])
    for feature in features:
        props, geom = feature.get('properties', {}), feature.get('geometry')
        if not geom or geom['type'] not in ('Polygon', 'MultiPolygon'):
            continue
        pitch = float(props.get('b3_hellingshoek') or 0)
        if not math.isfinite(pitch) or not 0 <= pitch <= 78:
            continue
        az = math.radians(float(props.get('b3_azimut') or 0))
        tan = math.tan(math.radians(pitch))
        slope = np.array([math.sin(az) * tan, -math.cos(az) * tan], np.float32)
        for rings in geom['coordinates'] if geom['type'] == 'MultiPolygon' else [geom['coordinates']]:
            arrays = [np.asarray(r, float) for r in rings]
            xy = [np.c_[(r[:, 0] - x0) / GSD, (y0 + span - r[:, 1]) / GSD] for r in arrays]
            shape = Polygon(xy[0], xy[1:]).buffer(0)
            z = None
            if arrays[0].shape[1] > 2:
                z = float(np.median(arrays[0][:, 2] + xy[0] @ slope * GSD))
            for part in _parts(shape):
                groups.setdefault(str(props.get('identificatie', feature.get('id', 'unknown'))), []).append((part, slope, z))
    return groups


def _laser(area, span, n):
    """Interpolate cell centres, renormalising the surviving weights around holes."""
    if not (area / 'laser.npz').is_file():
        return np.full((n, n), np.nan, np.float32), None, .5
    with np.load(area / 'laser.npz') as data:
        dsm = data['dsm'].astype(np.float32)
        ground = data['dtm'].astype(np.float32) if 'dtm' in data else None
    cell = span / dsm.shape[1]
    axis = (np.arange(n, dtype=np.float32) + .5) * GSD / cell - .5
    valid = np.isfinite(dsm).astype(np.float32)
    dsm[valid == 0] = 0
    top = np.empty((n, n), np.float32)
    for y in range(0, n, 128):
        xmap, ymap = np.meshgrid(axis, axis[y:y + 128])
        weights = cv2.remap(valid, xmap, ymap, cv2.INTER_LINEAR)
        z = cv2.remap(dsm, xmap, ymap, cv2.INTER_LINEAR)
        z[weights < .25] = np.nan
        top[y:y + len(z)] = z / np.maximum(.25, weights)
    return top, ground, cell


def _offset(values):
    # A median start and two clipped fits reject parapets, chimneys and edge bleed.
    centre = np.median(values)
    for _ in range(2):
        residual = values - centre
        window = np.clip(3 * np.median(np.abs(residual)), .08, .35)
        core = residual[np.abs(residual) <= window]
        if len(core):
            centre += core.mean()
    return float(centre)


def _edges(flags, known, plane, owner, houses, vectors):
    records = [p for h in houses for p in h['planes']]
    boundaries = shapely.boundary([None] + [p['polygon'] for p in records])
    offsets = np.array([None] + [p['offset'] for p in records], float)
    for axis in (0, 1):
        a = np.s_[:-1, :] if axis == 0 else np.s_[:, :-1]
        b = np.s_[1:, :] if axis == 0 else np.s_[:, 1:]
        i, j = plane[a], plane[b]
        y, x = np.nonzero((i != j) & (i > 0) & (j > 0) & (owner[i] == owner[j]))
        if not len(x):
            continue
        # A raster boundary can sit a pixel off a steep ridge and create a false step.
        left, right = i[y, x], j[y, x]
        pairs, index = np.unique(np.c_[left, right], axis=0, return_inverse=True)
        edges = shapely.intersection(boundaries[pairs[:, 0]], boundaries[pairs[:, 1]])
        index = index.ravel()
        d = np.empty(len(x), np.float32)
        for start in range(0, len(x), 12000):
            s = slice(start, start + 12000)
            mid = shapely.points(x[s] + .5 + axis * .5, y[s] + 1 - axis * .5)
            normal = shapely.shortest_line(mid, edges[index[s]])
            nearest = shapely.get_point(normal, -1)
            xy = np.c_[shapely.get_x(nearest), shapely.get_y(nearest)]
            a_id, b_id = left[s], right[s]
            d[s] = offsets[a_id] - offsets[b_id] - ((vectors[a_id] - vectors[b_id]) * xy).sum(1) * GSD
            d[s][shapely.length(normal) > 1.5] = np.nan
        d[shapely.length(edges)[index] == 0] = np.nan
        for view in (a, b):
            for label, select in ((FOLD, np.abs(d) <= .4), (STEP, np.abs(d) > .4)):
                flags[view][y[select], x[select]] |= bit(label)
            missing = ~np.isfinite(d)
            known[view][y[missing], x[missing]] &= np.uint16(65535 ^ (bit(FOLD) | bit(STEP)))


def _objects(flags, known, rise, plane, threshold):
    inside = cv2.erode((plane > 0).astype(np.uint8), np.ones((7, 7), np.uint8)).astype(bool)
    valid = inside & (rise >= -1.5) & (rise <= 7)
    # A laser footprint spanning two decks can look like a long row of chimneys.
    steps = (flags & bit(STEP) != 0).astype(np.uint8)
    valid &= cv2.dilate(steps, np.ones((7, 7), np.uint8)) == 0
    raw = (valid & (rise >= threshold[plane])).astype(np.uint8)
    count, components, stats, _ = cv2.connectedComponentsWithStats(raw)
    uncertain = np.zeros_like(raw)
    for i in range(1, count):
        x, y, w, h, area_px = stats[i]
        roi = np.s_[y:y + h, x:x + w]
        region = components[roi] == i
        if min(w, h) * GSD < .8 or area_px * GSD ** 2 < .5:
            uncertain[roi][region] = 1
        else:
            # A bilinear sample half way between roof and chimney is on its rim.
            edge = .5 * np.percentile(rise[roi][region].astype(np.float32), 80)
            flags[roi][region & (rise[roi] >= edge)] |= bit(OBJECT)
            uncertain[roi][region & (rise[roi] < edge)] = 1
    del components
    valid &= cv2.dilate(uncertain, np.ones((5, 5), np.uint8)) == 0
    known[valid | (flags & bit(OBJECT) != 0)] |= bit(OBJECT) | bit(RIM)


def _photo_objects(data):
    flags, known = data['flags'], data['known']
    objects = (flags & bit(OBJECT) != 0).astype(np.uint8)
    gray = cv2.cvtColor(data['image'], cv2.COLOR_BGR2GRAY)
    local = cv2.morphologyEx(gray, cv2.MORPH_OPEN, np.ones((31, 31), np.uint8))
    dark = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, np.ones((31, 31), np.uint8))
    contrast = ((cv2.absdiff(gray, local) > 40) | (cv2.absdiff(gray, dark) > 40)).astype(np.uint8)
    contrast &= cv2.erode((known & SLOPE_BITS != 0).astype(np.uint8), np.ones((7, 7), np.uint8)) & (1 - objects)
    contrast = cv2.morphologyEx(contrast, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    # Only compact, object-sized blobs: shadows across a slope are not objects.
    _, components, stats, _ = cv2.connectedComponentsWithStats(contrast)
    fits = (stats[:, 4] * GSD ** 2 > .25) & (stats[:, 4] * GSD ** 2 < 25) & (stats[:, 4] > .4 * stats[:, 2] * stats[:, 3])
    fits[0] = False
    unknown = cv2.dilate(fits[components].astype(np.uint8), np.ones((5, 5), np.uint8))
    known[(unknown != 0) & (objects == 0)] &= np.uint16(65535 ^ (bit(OBJECT) | bit(RIM)))
    rim = objects & (1 - cv2.erode(objects, np.ones((3, 3), np.uint8)))
    flags[rim > 0] |= bit(RIM)


def _map(area, info, image):
    n = len(image)
    span = float(info.get('span', 320))
    top, terrain, cell = _laser(area, span, n)
    bounds = box(0, 0, n, n)
    groups = _features(area, info)
    houses, vectors, owners = [], [[0., 0.]], [0]
    plane = np.zeros((n, n), np.uint16)
    bare = np.full((n, n), np.nan, np.float32)
    ground_values = terrain[np.isfinite(terrain)] if terrain is not None else []
    fallback = float(np.median(ground_values)) if len(ground_values) else 0.
    for hid, name in enumerate(sorted(groups), 1):
        outline = unary_union([s for s, _, _ in groups[name]]).buffer(0)
        clipped = outline.intersection(bounds)
        if not _parts(clipped):
            continue
        ground = fallback
        if terrain is not None:
            x0, y0, x1, y1 = np.int32(np.array(clipped.bounds) * GSD / cell)
            nearby = terrain[max(0, y0-8):y1+9, max(0, x0-8):x1+9]
            samples = nearby[np.isfinite(nearby)]
            if len(samples):
                ground = float(np.median(samples))
        good = clipped.area >= .75 * outline.area
        records = []
        for shape, vec, intercept in groups[name]:
            if not bounds.covers(shape):
                shape = shape.intersection(bounds)
            for part in _parts(shape):
                pr, pm, px, py = _window(part, n)
                yy, xx = np.nonzero(pm)
                if not len(xx):
                    continue
                pid = len(vectors)
                vectors.append(vec)
                owners.append(hid)
                plane[pr][pm] = pid
                x, y = np.float32(xx + px) + .5, np.float32(yy + py) + .5
                fall = (x * vec[0] + y * vec[1]) * GSD
                sampled = top[pr][yy, xx]
                valid = np.isfinite(sampled)
                core = cv2.erode(pm.astype(np.uint8), np.ones((7, 7), np.uint8), borderValue=0)[yy, xx]
                fit = valid & (core > 0)
                if np.count_nonzero(fit) < 8:
                    fit = valid
                z0 = intercept
                if z0 is None and np.count_nonzero(fit) >= 4:
                    z0 = _offset(sampled[fit] + fall[fit])
                if z0 is not None:
                    bare[pr][yy, xx] = z0 - fall
                    if part.area * GSD**2 >= 4 and fit.any() and np.mean(np.abs(sampled[fit] + fall[fit] - z0) > 1.5) > .5:
                        good = False
                records.append(dict(id=pid, polygon=part, slope=vec, offset=z0))
        if records:
            houses.append(dict(id=hid, name=name, polygon=clipped, known=good, planes=records, ground=ground))
    vectors, owners = np.asarray(vectors, np.float32), np.asarray(owners, np.uint16)
    house = owners[plane]
    flags = (plane > 0).astype(np.uint16) * bit(ROOF)
    known = np.full((n, n), bit(ROOF), np.uint16)
    known[plane > 0] |= bit(FOLD) | bit(STEP) | SLOPE_BITS
    _edges(flags, known, plane, owners, houses, vectors)
    top -= bare
    rise = top.astype(np.float16)
    del top, terrain
    _objects(flags, known, rise, plane, .3 + .5 * cell * np.linalg.norm(vectors, axis=1))
    return dict(image=image, flags=flags, known=known, slope=vectors.astype(np.float16)[plane], plane=plane,
                house=house, rise=rise, houses=houses, gsd=GSD, area=info, bare=bare)


def _gradients(image):
    gray = cv2.GaussianBlur(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (5, 5), .85)
    gx, gy = (cv2.Sobel(gray, cv2.CV_32F, i, 1-i, scale=.125) for i in (1, 0))
    mag = cv2.magnitude(gx, gy)
    scale = max(6., float(np.percentile(mag[::3, ::3], 82)))
    return gx, gy, mag, scale


def _samples(h, data):
    """Position, height, tangent and fall along each visible wall and ridge."""
    n = len(data['plane'])
    pieces = []
    for p in h['planes']:
        if p['offset'] is None:
            continue
        xy = np.asarray(p['polygon'].exterior.coords, np.float32)
        sides = np.diff(xy, axis=0)
        lengths = np.linalg.norm(sides, axis=1)
        for a, side, length in zip(xy, sides, lengths):
            if length < 2.5:
                continue
            count = max(1, int(length / 2.5))
            at = a + side * ((np.arange(count, dtype=np.float32) + .5) / count)[:, None]
            q = np.empty((count, 7), np.float32)
            q[:, :2] = at
            q[:, 2] = (p['offset'] - h['ground']) / GSD - at @ p['slope']
            q[:, 3:5] = side / length
            q[:, 5] = p['slope'] @ (side / length)
            q[:, 6] = p['id']
            pieces.append(q)
    if not pieces:
        return np.empty((0, 6), np.float32)
    q = np.concatenate(pieces)
    inside = (q[:, :2].min(1) > 3) & (q[:, :2].max(1) < n-3) & (q[:, 2] > 0)
    q = q[inside]
    edges = []
    for sign in (-1, 1):
        x, y = (q[:, :2] + q[:, [4, 3]] * np.float32([2 * sign, -2 * sign])).astype(np.int32).T
        edges.append((data['plane'][y, x], data['house'][y, x], data['bare'][y, x]))
    # A wall shared by two flush roofs is invisible. Count each fold once.
    keep = np.zeros(len(q), bool)
    for (self_id, _, _), (pid, owner, z) in (edges, edges[::-1]):
        higher = q[:, 2] * GSD + h['ground'] - z > .4
        keep |= (self_id == q[:, 6]) & ((pid == 0) | higher | ((owner == h['id']) & (pid > self_id)))
    q = q[keep, :6]
    if len(q) > 220:
        q = q[np.linspace(0, len(q)-1, 220).astype(int)]
    return q


def _scores(q, gx, gy, kx, ky):
    x, y, z, tx, ty, fall = (v[:, None] for v in q.T)
    u, v = x - .5 + kx * z, y - .5 + ky * z
    nx, ny = ty - ky * fall, -tx + kx * fall
    dot = cv2.remap(gx, u, v, cv2.INTER_LINEAR) * nx + cv2.remap(gy, u, v, cv2.INTER_LINEAR) * ny
    return (np.abs(dot) / np.maximum(.01, cv2.magnitude(nx, ny))).mean(0)


def lean(image, houses):
    """Estimate camera angle from projected line evidence, allowing abrupt mosaic seams."""
    gx, gy, mag, scale = _gradients(image)
    norm = np.maximum(scale, mag)
    gx /= norm
    gy /= norm
    del mag, norm
    axis = np.linspace(-.45, .45, 31, dtype=np.float32)
    kx, ky = (a.ravel() for a in np.meshgrid(axis, axis))
    scores = np.zeros((len(houses), len(kx)), np.float32)
    centres = np.empty((len(houses), 2), np.float32)
    weight = np.zeros(len(houses), np.float32)
    for i, h in enumerate(houses):
        q = h['samples']
        centres[i] = h['polygon'].centroid.coords[0]
        if len(q) >= 8:
            scores[i] = _scores(q, gx, gy, kx, ky)
            weight[i] = min(1., len(q) / 65) * np.clip(6 * (scores[i].max() - scores[i].mean()), 0, 1)
    moves = []
    for i, h in enumerate(houses):
        q = h['samples']
        if weight[i] == 0:
            moves.append((0, 0, 0., 0., 0.))
            continue
        distance = np.linalg.norm(centres - centres[i], axis=1)
        nearby = np.argsort(distance)[:32]
        weights = weight[nearby] * np.exp(-distance[nearby] * GSD / 32)
        local = np.average(scores[nearby], axis=0, weights=weights)
        # Keep a strong individual peak across flight boundaries, even if outvoted.
        own = scores[i]
        joint = own + 1.7 * local
        peak = joint.argmax()
        if own.max() - own[peak] > .13:
            peak = own.argmax()
        step = min(.009, .5 / max(1, np.percentile(q[:, 2], 90)))
        steps = min(10, math.ceil(.026 / step))
        grid = np.arange(-steps, steps + 1, dtype=np.float32) * np.float32(step)
        x, y = (a.ravel() for a in np.meshgrid(grid + kx[peak], grid + ky[peak]))
        fine = _scores(q, gx, gy, x, y)
        pick = (fine - .7 * np.hypot(x - kx[peak], y - ky[peak])).argmax()
        fit = float(fine[pick]) if fine[pick] - own.mean() > .04 else 0.
        moves.append((0, 0, fit, float(x[pick]), float(y[pick])))
    return moves


def _camera(h, p):
    k = np.asarray(h['k'], np.float32)
    matrix = np.eye(2) - np.outer(k, p['slope'])
    z = p['offset'] - h['ground'] if p['offset'] is not None else 0.
    return matrix, np.asarray(h['shift']) + k * (z / GSD)


def project(data):
    """Render bare slopes by inverse mapping, then z-buffer raised pixels at their own heights."""
    n = len(data['plane'])
    bounds = box(0, 0, n, n)
    flags = np.zeros((n, n), np.uint16)
    known = (data['plane'] == 0).astype(np.uint16) * bit(ROOF)
    depth = np.full((n, n), -np.inf, np.float32)
    plane = np.zeros_like(data['plane'])
    house = np.zeros_like(data['house'])
    rise = np.full_like(data['rise'], np.nan)
    slope = np.zeros_like(data['slope'])
    houses = []
    for h in data['houses']:
        parts = []
        for p in h['planes']:
            matrix, move = _camera(h, p)
            if np.linalg.det(matrix) <= .01:
                continue
            poly = affine_transform(p['polygon'], [*matrix.ravel(), *move])
            if not bounds.covers(poly):
                poly = poly.intersection(bounds)
            if not _parts(poly):
                continue
            parts.append(dict(p, polygon=poly))
            x0, y0, x1, y1 = poly.bounds
            inv = np.linalg.inv(matrix).astype(np.float32)
            u = np.arange(max(0, int(x0)-1), min(n, math.ceil(x1)+1), dtype=np.float32) + .5 - np.float32(move[0])
            v = np.arange(max(0, int(y0)-1), min(n, math.ceil(y1)+1), dtype=np.float32)[:, None] + .5 - np.float32(move[1])
            sx = np.clip(np.floor(inv[0, 0] * u + inv[0, 1] * v), 0, n-1).astype(np.int32)
            sy = np.clip(np.floor(inv[1, 0] * u + inv[1, 1] * v), 0, n-1).astype(np.int32)
            dy, dx = np.nonzero(data['plane'][sy, sx] == p['id'])
            y, x = sy[dy, dx], sx[dy, dx]
            dy += max(0, int(y0)-1)
            dx += max(0, int(x0)-1)
            z = np.nan_to_num(data['bare'][y, x], nan=-1.e4)
            visible = z > depth[dy, dx]
            dst, src = (dy[visible], dx[visible]), (y[visible], x[visible])
            depth[dst] = z[visible]
            plane[dst], house[dst], slope[dst] = p['id'], h['id'], p['slope']
            f = data['flags'][src]
            flags[dst] = f & np.uint16(65535 ^ bit(OBJECT))
            masked = (f & bit(OBJECT)) != 0
            known[dst] = data['known'][src] & np.where(masked, 65535 ^ (bit(OBJECT) | bit(RIM)), 65535).astype(np.uint16)
            rise[dst] = np.where(masked, np.nan, data['rise'][src])
        if parts:
            shape = unary_union([p['polygon'] for p in parts]).buffer(0)
            houses.append(dict(h, planes=parts, polygon=shape))
    # Displace object tops independently, drawing the highest hit at each pixel.
    for h in houses:
        x0, y0, x1, y1 = h['map_bounds']
        roi = np.s_[int(y0):math.ceil(y1)+1, int(x0):math.ceil(x1)+1]
        y, x = np.nonzero((data['house'][roi] == h['id']) & (data['flags'][roi] & bit(OBJECT) != 0))
        if not len(y):
            continue
        y += int(y0)
        x += int(x0)
        z = data['bare'][y, x] + data['rise'][y, x]
        step = (z - h['ground']) / GSD
        dx = x + np.rint(h['shift'][0] + step * h['k'][0]).astype(np.int32)
        dy = y + np.rint(h['shift'][1] + step * h['k'][1]).astype(np.int32)
        inside = (dx >= 0) & (dy >= 0) & (dx < n) & (dy < n)
        dx, dy, x, y, z = (a[inside] for a in (dx, dy, x, y, z))
        np.maximum.at(depth, (dy, dx), z)
        visible = z >= depth[dy, dx]
        dst, src = (dy[visible], dx[visible]), (y[visible], x[visible])
        plane[dst], house[dst], slope[dst] = data['plane'][src], h['id'], data['slope'][src]
        known[dst], flags[dst], rise[dst] = data['known'][src], bit(ROOF) | bit(OBJECT), data['rise'][src]
    del depth
    out = dict(image=data['image'], flags=flags, known=known, slope=slope, plane=plane, house=house,
               rise=rise, houses=houses, gsd=GSD, area=data['area'])
    _photo_objects(out)
    return out


def make(area_dir, photo='Actueel_orthoHR.jpg', map_frame=False) -> dict:
    """BGR image and uint16 positive/known masks. The unprojected frame is for geometry tests."""
    area = Path(area_dir)
    info = json.loads((area / 'area.json').read_text(encoding='utf-8'))
    n = round(float(info.get('span', 320)) / GSD)
    path = Path(photo)
    if not path.is_absolute() and not path.is_file():
        path = area / path
    image = cv2.imread(str(path))
    if image is None:
        raise ValueError(f'Cannot read photo: {path}')
    image = cv2.resize(image, (n, n), interpolation=cv2.INTER_AREA)
    data = _map(area, info, image)
    houses = data['houses']
    for h in houses:
        h['samples'] = _samples(h, data)
    moves = lean(image, houses)
    for h, (dx, dy, fit, *angle) in zip(houses, moves):
        del h['samples']
        # Optional rigid correction is in the original 30 cm registration grid.
        h.update(shift=(2 * dx, 2 * dy), k=tuple(angle or (0., 0.)), fit=fit, map_bounds=h['polygon'].bounds)
        good = h['known'] and fit >= .30
        if good:
            x, y = h['polygon'].centroid.coords[0]
            if not (0 <= x + 2 * dx < n and 0 <= y + 2 * dy < n):
                good = False
        h['known'] = good
        if not good:
            r, _, _, _ = _window(h['polygon'], n)
            data['known'][r][data['house'][r] == h['id']] = 0
    if map_frame:
        return data
    return project(data)


def alignment(data):
    """Median normal distance to an edge above the image's 82nd gradient percentile (within 30°)."""
    gx, gy, mag, scale = _gradients(data['image'])
    n = len(mag)
    known = (data['known'] & bit(ROOF) != 0) & (data['house'] > 0)
    wall = known & (cv2.erode((data['house'] > 0).astype(np.uint8), np.ones((3, 3), np.uint8)) == 0)
    fold = known & (data['flags'] & data['known'] & bit(FOLD) != 0)
    result = {}
    for label, mask in (('fold', fold), ('wall', wall)):
        # The local covariance of a line gives its direction even on a raster staircase.
        yy, xx = np.nonzero(mask)
        distances = []
        for start in range(0, len(xx), 12000):
            x, y = xx[start:start+12000], yy[start:start+12000]
            a, b = np.mgrid[-3:4, -3:4].reshape(2, -1)
            hits = mask[np.clip(y[:, None] + b, 0, n-1), np.clip(x[:, None] + a, 0, n-1)]
            angle = .5 * np.arctan2((hits * (2*a*b)).sum(1), (hits * (a*a-b*b)).sum(1))
            nx, ny = np.float32(-np.sin(angle)), np.float32(np.cos(angle))
            distance = np.full(len(x), np.inf, np.float32)
            for offset in range(21):
                for sign in (-1, 1) if offset else (1,):
                    u, v = np.rint(x + sign*offset*nx).astype(int), np.rint(y + sign*offset*ny).astype(int)
                    idx = (np.clip(v, 0, n-1), np.clip(u, 0, n-1))
                    match = (mag[idx] >= scale) & (np.abs(nx*gx[idx] + ny*gy[idx]) >= .866 * mag[idx])
                    distance[match] = np.minimum(distance[match], offset * GSD)
            distances.extend(distance)
        median = float(np.median(distances)) if distances else np.inf
        result[label + '_m'] = round(median, 3) if np.isfinite(median) else None
        result[label + '_pixels'] = len(distances)
    result['known_houses'] = sum(bool(h['known']) for h in data['houses'])
    judged = 100 * np.count_nonzero(data['known'] & bit(OBJECT)) / max(1, np.count_nonzero(data['house']))
    result['objects_judged_pct'] = round(float(judged), 2)
    return result



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('area')
    parser.add_argument('out')
    parser.add_argument('--photo', default='Actueel_orthoHR.jpg')
    args = parser.parse_args()
    data = make(args.area, args.photo)
    print(alignment(data))
    image = data['image']
    overlay = image.copy()
    overlay[data['flags'] & bit(OBJECT) != 0] = (40, 180, 255)
    overlay[data['flags'] & bit(FOLD) != 0] = (40, 255, 60)
    overlay[data['flags'] & bit(STEP) != 0] = (255, 60, 180)
    overlay[(data['house'] > 0) & (data['known'] & bit(ROOF) == 0)] //= 3
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / (Path(args.area).name + '_labels.jpg')
    cv2.imwrite(str(path), np.concatenate((image, overlay), 1))
    print(f'{path}: Dutch labels; not measured accuracy on Vietnamese roofs.')


if __name__ == '__main__':
    main()
