"""MobileSAM prompts in image percent. Geometry inside a crop is in 1024-pixel coordinates."""
from collections import OrderedDict, namedtuple
from functools import lru_cache
from hashlib import blake2b
from pathlib import Path
from threading import RLock

import cv2
import numpy as np
from shapely.affinity import translate
from shapely.geometry import Polygon, Point

from app.services import roof_sense

MAX_CROPS = 1
MODELS = Path(__file__).resolve().parents[2] / "models"
inference_lock = RLock()
_cache = OrderedDict()
_last_maps = {}


def roof_maps(image, width):
    if not roof_sense.available():
        return None
    key = (width, blake2b(image, digest_size=16).digest())
    if key not in _last_maps:
        _last_maps.clear()
        _last_maps[key] = roof_sense.read_maps(image, width)[..., :1].copy()
    return _last_maps[key]


_MEAN = np.array([123.675, 116.28, 103.53], dtype=np.float32)
_STD = np.array([58.395, 57.12, 57.375], dtype=np.float32)


def available():
    if not all((MODELS / f"roofcut_{part}.onnx").is_file() for part in ("front", "middle", "back", "decoder")):
        return False
    try:
        import onnxruntime
        return hasattr(onnxruntime, "InferenceSession")
    except (ImportError, OSError):
        return False


def _session(part):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.enable_cpu_mem_arena = opts.enable_mem_pattern = False
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    if part == "back":
        # Disable ORT graph fusion on back to keep peak memory ~124 MB instead of 220 MB.
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    return ort.InferenceSession(str(MODELS / f"roofcut_{part}.onnx"), opts, providers=["CPUExecutionProvider"])


@lru_cache(maxsize=1)
def _decoder():
    return _session("decoder")


def release():
    """Drop the cached decoder session once a request finishes."""
    with inference_lock:
        _decoder.cache_clear()


def _encode(rgb, strip=256):
    """Run the 3-stage MobileSAM encoder, releasing each stage before loading the next."""
    halo = 32
    feat = np.empty((1, 128, 128, 128), dtype=np.float32)
    sess = _session("front")
    name = sess.get_inputs()[0].name
    for y in range(0, 1024, strip):
        y_end = min(y + strip, 1024)
        y0, y1 = max(0, y - halo), min(1024, y_end + halo)
        # Normalize per strip to avoid allocating a full 1024x1024 float32 copy.
        patch = np.array(rgb[y0:y1], dtype=np.float32, copy=True)
        patch -= _MEAN
        patch /= _STD
        patch = np.ascontiguousarray(patch.transpose(2, 0, 1)[None])
        out = sess.run(None, {name: patch})[0]
        top = (y - y0) // 8
        feat[:, :, y // 8:y_end // 8, :] = out[:, :, top:top + (y_end - y) // 8, :]
        del patch, out
    del sess

    sess = _session("middle")
    mid = sess.run(None, {sess.get_inputs()[0].name: feat})[0]
    del feat, sess

    sess = _session("back")
    out = sess.run(None, {sess.get_inputs()[0].name: mid})[0]
    del mid, sess
    return out


def _tile(image, crop):
    x, y, w = crop
    return cv2.resize(image[y:y+w, x:x+w], (1024, 1024), interpolation=cv2.INTER_CUBIC)


def _embed(image, crop, tile=None):
    key = (blake2b(memoryview(np.ascontiguousarray(image)), digest_size=16).digest(), image.shape, crop)
    if tile is None:
        tile = _tile(image, crop)
    if key not in _cache:
        if len(_cache) >= 3:
            _cache.popitem(last=False)
        rgb = cv2.cvtColor(tile, cv2.COLOR_BGR2RGB).astype(np.float32)
        _cache[key] = _encode(rgb)
    _cache.move_to_end(key)
    return tile, _cache[key]


def _ask(z, points, labels):
    if 2 not in labels and -1 not in labels:
        points, labels = [*points, (0, 0)], [*labels, -1]
    _, scores, low = _decoder().run(None, {
        "image_embeddings": z, "point_coords": np.float32([points]), "point_labels": np.float32([labels]),
        "mask_input": np.zeros((1, 1, 256, 256), np.float32), "has_mask_input": np.zeros(1, np.float32),
        "orig_im_size": np.float32([1024, 1024])})
    return zip(scores[0], low[0])


def _overlap(a, b):
    common = a.intersection(b).area
    return common / (a.area + b.area - common)


def _contrast(tile, a, b, normal, offsets, scale):
    # Average along the wall, so a single bright tank cannot pull the whole line.
    p = a + np.linspace(.1, .9, 48)[:, None] * (b - a)
    def sample(d):
        xy = p + (offsets[:, None, None] + d) * normal
        return cv2.remap(tile, xy.astype(np.float32), None, cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REPLICATE).astype(float)
    return np.abs(sample(.1*scale) - sample(-.1*scale)).mean(axis=(1, 2))


def _sides(p):
    v = np.roll(p, -1, axis=0) - p
    length = np.linalg.norm(v, axis=1)
    return v, length, np.arctan2(v[:, 1], v[:, 0])


def _samples(tile, p, normals, offsets, scale):
    # Sample whole walls together. Ignore the ends where the next wall intrudes.
    v = np.roll(p, -1, axis=0) - p
    xy = p[:, None] + np.linspace(.07, .93, 24)[:, None]*v[:, None]
    grid = xy[:, None] + normals[:, None, None]*np.asarray(offsets)[None, :, None, None]*scale
    return cv2.remap(tile, np.float32(grid.reshape(-1, 24, 2)), None, cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE).reshape(len(p), -1, 24, 3).astype(np.float32)


def _edge_evidence(poly, tile, contour, scale):
    p = np.array(poly.exterior.coords[:-1])
    v, length, _ = _sides(p)
    normals = v[:, ::-1]*[-1, 1]/np.maximum(length[:, None], 1e-6)
    if not poly.exterior.is_ccw:
        normals *= -1
    samples = _samples(tile, p, normals, [-.14, .14, .4, .68, .96], scale)
    diff = np.abs(np.diff(samples, axis=1)).mean(axis=3)
    texture = np.median(diff[:, 1:], axis=(1, 2))
    contrast = diff[:, 0]/(12 + texture[:, None])
    support = (contrast > 1).mean(axis=1)
    strength = np.minimum(contrast, 3).mean(axis=1)/3
    c = np.float32(contour)
    pts = p[:, None] + np.linspace(.05, .95, 16)[:, None]*v[:, None]
    dist = np.array([abs(cv2.pointPolygonTest(c, tuple(q), True)) for q in pts.reshape(-1, 2)])
    agreement = np.exp(-dist.reshape(len(p), -1)/(.45*scale)).mean(axis=1)
    return .35*strength + .35*support + .3*agreement


_EDGE_THRESHOLD = .65


def _edge_scores(poly, tile, contour, scale):
    evidence = _edge_evidence(poly, tile, contour, scale)
    # Keep both ends of the scale and put the decision boundary at .5.
    score = np.where(evidence < _EDGE_THRESHOLD, .5*evidence/_EDGE_THRESHOLD,
                     1-.5*(1-evidence)/(1-_EDGE_THRESHOLD))
    return score.round(4).tolist()


def _intersections(n, d):
    m = np.roll(n, 1, axis=0)
    det = m[:, 0]*n[:, 1] - m[:, 1]*n[:, 0]
    if np.min(abs(det)) < .15:
        return None
    return (np.roll(d, 1)[:, None]*n - d[:, None]*m)[:, ::-1]*[1, -1]/det[:, None]


def _cut(tile, a, b, corner, scale):
    # A real chamfer has a stronger seam than the two proposed extensions.
    tri = np.array([a, b, corner])
    v, length, _ = _sides(tri)
    n = v[:, ::-1]*[-1, 1]/np.maximum(length[:, None], 1e-6)
    strips = _samples(tile, tri, n, [-.15, .15], scale)
    edge = np.abs(strips[:, 0]-strips[:, 1]).mean(axis=2)
    strength = np.minimum(edge, 80).mean(axis=1)
    # Compare the wedge with colour just inside and beyond the corner.
    mid = (a+b)/2
    xy = mid + np.array([-.35, .35, 1.25])[:, None]*(corner-mid)
    inside, wedge, outside = cv2.remap(tile, np.float32(xy[:, None]), None, cv2.INTER_LINEAR,
                                       borderMode=cv2.BORDER_REPLICATE).astype(float)
    colour = abs(wedge-inside).mean() - abs(wedge-outside).mean()
    return strength[0] > max(10, strength[1:].mean()+4) and (colour > 0 or strength[0] > 35)


def _fit(p, contour, tile, scale):
    v, length, angles = _sides(p)
    # Vote modulo 90 degrees. Long diagonals should not skew a pair of axes.
    delta = (angles[:, None]-angles+np.pi/4) % (np.pi/2)-np.pi/4
    close = abs(delta) < np.deg2rad(12)
    group = close[np.argmax(close @ length)]
    axis = np.angle(np.sum(length[group]**2*np.exp(4j*angles[group])))/4
    turn = (angles-axis+np.pi/4) % (np.pi/2)-np.pi/4
    angles -= np.where(abs(turn) <= np.deg2rad(12), turn, 0)
    n = np.column_stack((-np.sin(angles), np.cos(angles)))
    d = []
    for a, side, normal, size in zip(p, v, n, length):
        mid = a + side/2
        u = (contour-mid) @ (normal[::-1]*[1, -1])
        h = (contour-mid) @ normal
        near = h[(abs(u) < .42*size) & (abs(h) < .95*scale)]
        d.append(mid@normal + (np.median(near) if len(near) else 0))
    d = np.array(d)
    keep = np.ones(len(n), bool)
    for i in range(len(n)):
        j, k = i-1, (i+1)%len(n)
        if n[i]@n[j] > .98 and abs(d[i]-d[j]) < .85*scale:
            keep[i if length[i] < length[j] else j] = False
        elif (length[i] < 4.5*scale and min(length[j], length[k]) > 2*scale
              and abs(n[j]@n[k]) < .25 and max(abs(n[j]@n[i]), abs(n[k]@n[i])) < .96):
            corner = np.linalg.solve(n[[j,k]], d[[j,k]])
            if not _cut(tile, p[i], p[k], corner, scale):
                keep[i] = False
    n, d = n[keep], d[keep]
    if len(n) < 3:
        return
    return _intersections(n, d)


def _slide(p, tile, scale):
    v, length, _ = _sides(p)
    n = v[:, ::-1]*[-1, 1]/np.maximum(length[:, None], 1e-6)
    shifts = np.arange(-8, 9)*.1
    strips = _samples(tile, p, n, np.r_[shifts-.13, shifts+.13], scale)
    edge = abs(strips[:, :17]-strips[:, 17:]).mean(axis=3)
    # Cap isolated bright pixels before comparing the parallel strips.
    strength = np.minimum(edge, 55).mean(axis=2)
    best = np.argmax(strength - 30*shifts**2, axis=1)
    d = (p*n).sum(axis=1)
    q = _intersections(n, d + shifts[best]*scale)
    if q is None or np.linalg.norm(p-q, axis=1).max() > 1.2*scale:
        return p
    return q


_CORNER_COST = 4.0


def _trim(p, tile, scale):
    # A narrow return between opposite walls is often a tooth or a crack.
    if len(p) < 7:
        return p
    v, length, _ = _sides(p)
    n = v[:, ::-1]*[-1, 1]/np.maximum(length[:, None], 1e-6)
    keep = np.ones(len(p), bool)
    for i in np.flatnonzero(length < 1.5*scale):
        j, k = i-1, (i+1)%len(p)
        if n[j]@n[k] > -.8 or n[i-2]@n[(k+1)%len(p)] < .9:
            continue
        if abs(v[j]@n[i-2]+v[k]@n[i-2]) > .55*scale:
            continue
        strips = _samples(tile, p, n, [-.15, .15], scale)
        strength = abs(strips[:, 0]-strips[:, 1]).mean(axis=(1, 2))
        if strength[[j,i,k]].mean() < max(14, .6*strength.mean()):
            keep[[j,i,k,(k+1)%len(p)]] = False
    return p[keep] if keep.sum() >= 4 else p


def _proposals(contour, tile, scale):
    # A fine first pass keeps small offsets that a coarse pass can skip.
    seen = set()
    fine = cv2.approxPolyDP(np.float32(contour), .24*scale, True)
    for tol in (.5, .85):
        p = cv2.approxPolyDP(fine, tol*scale, True)[:, 0]
        if 3 <= len(p) <= 16:
            p = _trim(p.astype(float), tile, scale)
            yield p + .4*(_slide(p, tile, scale)-p)
    for tol in (.45, .75, 1.2, 0):
        q = (cv2.approxPolyDP(np.float32(contour), tol*scale, True)[:, 0] if tol
             else cv2.boxPoints(cv2.minAreaRect(np.float32(contour))))
        if not 3 <= len(q) <= 16 or q.tobytes() in seen:
            continue
        seen.add(q.tobytes())
        q = _trim(q.astype(float), tile, scale)
        if tol:
            yield _slide(q, tile, scale)
        fitted = _fit(q, contour, tile, scale)
        if fitted is not None:
            yield _slide(fitted, tile, scale)


def _steps(contour, scale):
    # Two long parallel runs with a short offset between them mark a step.
    p = cv2.approxPolyDP(np.float32(contour), .65*scale, True)[:, 0].astype(float)
    v, length, _ = _sides(p)
    u = v/np.maximum(length[:, None], 1e-6)
    corners = []
    for i in range(len(p)):
        j, k = i-1, (i+1)%len(p)
        if (min(length[j], length[k]) > 3*scale and u[j]@u[k] > .9
                and abs(u[i]@u[j]) < .94 and length[i] > scale):
            corners.extend([p[i], p[k]])
    return np.array(corners).reshape(-1, 2)


def _choices(contour, tile, scale):
    raw = Polygon(contour).buffer(0)
    smooth = cv2.GaussianBlur(tile, (0, 0), max(.6, .075*scale))
    steps = _steps(contour, scale)
    for q in _proposals(contour, smooth, scale):
        poly = Polygon(q)
        if not poly.is_valid:
            continue
        area = poly.area+raw.area
        common = raw.intersection(poly).area
        if common < .88*(area-common):
            continue
        v, lengths, _ = _sides(q)
        if lengths.min() < .01*scale:
            continue
        n = v[:, ::-1]*[-1, 1]/lengths[:, None]
        strips = _samples(smooth, q, n, [-.15, .15], scale)
        contrast = np.minimum(abs(strips[:, 0]-strips[:, 1]).mean(axis=2), 55).mean(axis=1)
        missed = np.linalg.norm(steps[:, None]-q, axis=2).min(axis=1)/scale
        penalty = 7*np.clip(missed-.7, 0, 1.5).sum()
        # Extra area is more often a neighbouring roof than a missing strip.
        error = (1.5*(poly.area-common) + .5*(raw.area-common))/scale**2
        reward = np.average(contrast, weights=lengths)*raw.length/(20*scale)
        yield poly, error + penalty + poly.length/scale - reward, len(q)


def _choose(choices, cost):
    return min(choices, key=lambda item: item[1]+cost*item[2])[0]


def straighten(contour, tile, scale):
    """Fit a simple ring to the mask and photograph. Scale is pixels per metre."""
    choices = list(_choices(contour, tile, scale))
    return _choose(choices, _CORNER_COST) if choices else _legacy(contour, tile, scale)


def _legacy(contour, tile, scale):
    """scale = pixels/metre. Fit supporting lines, retaining oblique sides."""
    raw = Polygon(contour).buffer(0)
    # Remove narrow spurs and fill cracks before choosing corners. A disk leaves
    # diagonal walls intact and cannot close a 1.2 m notch.
    radius = round(.38*scale)
    if radius >= 1:
        disk = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2*radius+1,)*2)
        binary = cv2.fillPoly(np.zeros(tile.shape[:2], np.uint8), [np.int32(contour)], 1)
        clean = cv2.morphologyEx(cv2.morphologyEx(binary, cv2.MORPH_OPEN, disk), cv2.MORPH_CLOSE, disk)
        parts = cv2.findContours(clean, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
        if len(parts)==1 and cv2.contourArea(parts[0]) > .95*raw.area and np.count_nonzero(clean != binary) > .01*raw.area:
            contour = parts[0][:,0] + .5
    def simplify(t):
        return cv2.approxPolyDP(np.float32(contour), t*scale, True)[:, 0].astype(float)
    tolerance = max(.45, 2/scale)
    p = simplify(tolerance)
    while len(p) > 16:
        tolerance *= 1.2
        p = simplify(tolerance)
    if len(p) < 3 or not Polygon(p).is_valid:
        return None
    fine = simplify(max(.24, 1/scale))
    fallback = Polygon(fine) if 3 <= len(fine) <= 16 and Polygon(fine).is_valid else Polygon(p)
    tile = cv2.GaussianBlur(tile, (0, 0), max(.6, .09*scale))
    edges = np.roll(p, -1, axis=0) - p
    lengths = np.linalg.norm(edges, axis=1)
    angles = np.arctan2(edges[:, 1], edges[:, 0])
    axis = np.angle(np.sum(lengths**2 * np.exp(4j*angles)))/4
    # Straight, nearly rectangular buildings: use all contour points to estimate orientation.
    rect = cv2.minAreaRect(np.float32(contour))
    if raw.area > .85*np.prod(rect[1]) and raw.convex_hull.boundary.hausdorff_distance(raw.boundary) < 1.1*scale:
        axis = np.deg2rad(rect[2])
        p = cv2.boxPoints(rect).astype(float)
        edges = np.roll(p, -1, axis=0) - p
        lengths = np.linalg.norm(edges, axis=1)
        angles = np.arctan2(edges[:, 1], edges[:, 0])
    lines = []
    for a, edge, angle, length in zip(p, edges, angles, lengths):
        delta = (angle-axis+np.pi/4) % (np.pi/2) - np.pi/4
        if abs(delta) < np.deg2rad(10):
            angle -= delta
        n = np.array([-np.sin(angle), np.cos(angle)])
        mid = a + edge/2
        tangent = np.array([n[1], -n[0]])
        u = (contour-mid) @ tangent
        v = (contour-mid) @ n
        nearby = v[(abs(u) < .4*length) & (abs(v) < .9*scale)]
        mid += n * (np.median(nearby) if len(nearby) else 0)
        half = tangent*length/2
        shifts = np.linspace(-.9, .9, 25)
        strength = _contrast(tile, mid-half, mid+half, n, shifts*scale, scale)
        # Soft prior on the SAM edge when several nearby seams compete.
        best = shifts[np.argmax(strength - 35*shifts**2)]
        lines.append((n, mid@n + .5*best*scale))
    corners = []
    for (n, d), (m, e) in zip(lines[-1:]+lines[:-1], lines):
        if abs(n@m) > .98:
            return fallback
        corners.append(np.linalg.solve([n, m], [d, e]))
    fitted = Polygon(corners)
    if not fitted.is_valid or _overlap(raw, fitted) < .92 or np.max(np.linalg.norm(corners-p, axis=1)) > 1.5*scale:
        return fallback
    return fitted


_Candidate = namedtuple("_Candidate", "score logits confidence stability mask")


def _candidate(logits, confidence, tile, scale, roof, pos, neg, target):
    mask = np.uint8(logits > 0)
    if not mask.any():
        return
    stability = np.sum(logits > 1) / np.sum(logits > -1)
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    c = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(c)*(4/scale)**2
    if area < 5 or area > .8*(1024/scale)**2:
        return
    if any(cv2.pointPolygonTest(c, tuple(q/4), True) < -1 for q in pos):
        return
    if any(cv2.pointPolygonTest(c, tuple(q/4), True) > 0 for q in neg):
        return
    w, h = cv2.minAreaRect(c)[1]
    compact = cv2.contourArea(c)/max(1, w*h)
    inside = cv2.drawContours(np.zeros_like(mask), [c], -1, 1, -1)
    prob = cv2.mean(roof, mask=inside)[0] if roof is not None else .5
    k = np.ones((3, 3), np.uint8)
    band = cv2.dilate(inside, k) - cv2.erode(inside, k)
    contrast = min(1, cv2.mean(tile, mask=band)[0]/60)
    # Prefer stable, compact roofs over a tiny high-confidence object or a whole block.
    size = min(1, area/35, 800/area)
    score = float(confidence) + .3*stability + .25*(compact + prob + contrast) + .5*size
    if target is not None:
        poly = Polygon(c[:, 0]*4).buffer(0)
        score += _overlap(poly, target)
    elif pos:
        # A point near an end of a long merged row is weaker evidence than one in the core.
        centre = np.array(cv2.minAreaRect(c)[0])*4
        score += .6*stability - .45*min(.4, np.linalg.norm(centre-pos[0])/(scale*np.sqrt(area)))
        # Fade out oversized blocks instead of switching prompts at 400 m².
        score -= max(0, 1-400/area)
    return _Candidate(score, logits, float(confidence), stability, mask)


def _mask_iou(a, b):
    return np.count_nonzero(a & b)/np.count_nonzero(a | b)


def _consensus(candidates, blend):
    best = max(candidates, key=lambda c: c.score)
    # Near ties should count, even when the winning decoder slot changes.
    weights = np.exp(10*(np.array([c.score for c in candidates])-best.score))
    overlap = np.array([_mask_iou(best.mask, c.mask) for c in candidates])
    agreement = (np.average(overlap, weights=weights) + best.stability)/2
    if not blend:
        return best.logits, best, agreement
    # Suppress votes for a different footprint (e.g. an entire row of houses).
    weights *= overlap**4
    logits = np.zeros_like(best.logits)
    for candidate, weight in zip(candidates, weights/weights.sum()):
        logits += np.float32(weight)*candidate.logits
    return logits, best, agreement


def _trace(logits, tile, scale, pos, neg, weak):
    def valid(poly):
        return (poly is not None and all(poly.covers(Point(q)) for q in pos)
                and not any(poly.contains(Point(q)) for q in neg))

    mask = cv2.resize(logits, (1024, 1024), interpolation=cv2.INTER_CUBIC)
    contours = cv2.findContours(np.uint8(mask > 0), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not contours:
        return None, None
    contour = max(contours, key=cv2.contourArea)[:, 0] + .5
    if not weak:
        p = straighten(contour, tile, scale)
        if valid(p):
            return p, contour
    # Avoid snapping weak masks to unrelated seams or moving past a user point.
    for tol in (.24, .14, .08):
        q = cv2.approxPolyDP(np.float32(contour), tol*scale, True)[:, 0]
        if 3 <= len(q) <= 32:
            p = Polygon(q)
            if p.is_valid and valid(p):
                return p, contour
    return None, contour


def _reliable(p, edges, agreement):
    # Even unanimous masks can follow a shadow or form an acute spike.
    _, _, angles = _sides(np.asarray(p.exterior.coords[:-1]))
    sharp = np.cos(angles - np.roll(angles, 1)) < -.85
    unsupported = np.maximum(edges, np.roll(edges, 1)) < .5
    support = np.mean(edges)
    return bool(not (sharp & unsupported).any() and agreement >= .82 and support >= .4
                and (agreement >= .92 or len(edges) <= 8 or support >= .47))


def _xy(q):
    return (q.x, q.y) if hasattr(q, "x") else (q["x"], q["y"]) if isinstance(q, dict) else q


def _result(poly, width, score=0., source="map"):
    if poly is None or not poly.is_valid or poly.is_empty or poly.area <= 0:
        return None
    coords = np.clip(np.array(poly.exterior.coords[:-1]), 0, 100).round(5)
    p = Polygon(coords)
    if not p.is_valid or not p.area:
        return None
    return dict(edges=[.2]*len(coords), ring=[dict(x=x, y=y) for x, y in coords.tolist()], source=source,
                score=float(np.clip(score, 0, 1)), area_m2=round(p.area*(width/100)**2, 2),
                agreement=0., sure=False)


def _hint(points, maps):
    p = Polygon([_xy(q) for q in points])
    if not p.is_valid or not p.area:
        return None
    if maps is not None:
        k = len(maps)/100
        dx, dy = roof_sense.map_shift(maps[..., 0], [Polygon(np.array(p.exterior.coords)*k)])
        # An optimum on the search boundary may be a different house.
        if max(abs(dx), abs(dy))*roof_sense.MPP < roof_sense.MAX_SHIFT_M:
            p = translate(p, dx/k, dy/k)
    return p


def _resolve_hint(hint, maps):
    if hint is None:
        return None, True
    ref = _hint(hint, maps) if len(hint) >= 3 else None
    return ref, ref is not None


def outline(image_bgr, width_m, *, at=None, box=None, hint=None, plus=(), minus=(), maps=None):
    with inference_lock:
        ref, ok = _resolve_hint(hint, maps)
        if not ok:
            return None
        return _outline(image_bgr, width_m, at, box, ref, plus, minus, maps)


def plan(image, width_m, *, at=None, box=None, hint=None, plus=(), minus=(), maps=None):
    """Build crop and SAM queries for browser inference without touching any model."""
    n = int(len(image))
    ref, ok = _resolve_hint(hint, maps)
    if not ok:
        return {"image_px": n, "crop": None, "prompts": []}
    spec = _prepare(image, width_m, at, box, ref, plus, minus)
    if spec is None:
        return {"image_px": n, "crop": None, "prompts": []}
    return {
        "image_px": n,
        "crop": [int(v) for v in spec["crop"]],
        "prompts": [
            {"points": [[float(x), float(y)] for x, y in pts], "labels": [int(v) for v in labels]}
            for pts, labels in spec["queries"]
        ],
    }


def finish(image, width_m, answers, *, at=None, box=None, hint=None, plus=(), minus=(), maps=None):
    """Select the best browser-decoded mask and straighten it into a roof ring."""
    ref, ok = _resolve_hint(hint, maps)
    if not ok:
        if answers:
            raise ValueError("Số câu trả lời không khớp số câu hỏi.")
        return None
    spec = _prepare(image, width_m, at, box, ref, plus, minus)
    if spec is None:
        return None
    if len(answers) != len(spec["queries"]):
        raise ValueError(f"Cần {len(spec['queries'])} câu trả lời, nhận được {len(answers)}.")

    def ask(i):
        scores, masks = answers[i]
        logits = np.asarray(masks, dtype=np.float32) / np.float32(1000)
        return zip(scores, logits)

    return _solve(image, width_m, ref, spec, maps, ask)


def outlines(image, width, houses, maps):
    """Finish each tile before moving on, even when IDs are interleaved across the street.

    Only the MAX_CROPS tiles (about 64 m each) nearest the middle get the slow look; farther houses are moved with the picture
    and follow its edges when somebody clicks them.
    """
    with inference_lock:
        refs = [_hint(h.ring, maps) for h in houses]
        jobs = [(_crop(len(image), width, None, np.array(p.bounds).reshape(2, 2)), i)
                for i, p in enumerate(refs) if p is not None]
        middle = len(image)/2
        near = sorted({c for c, _ in jobs}, key=lambda c: np.hypot(c[0]+c[2]/2-middle, c[1]+c[2]/2-middle))[:MAX_CROPS]
        results = [_result(p, width) for p in refs]
        for crop, i in sorted(jobs):
            if crop in near:
                results[i] = _outline(image, width, None, None, refs[i], (), (), maps)
        return results


def _crop(n, width, at, bounds):
    centre = np.mean(bounds, axis=0) if bounds is not None else np.array(_xy(at))
    span = np.ptp(bounds, axis=0).max()*width/100 if bounds is not None else 0
    side = min(width, max(64, span*1.6))
    w = max(1, round(n*side/width))
    # Quantize crop centres, leaving at least half the tile for the target.
    step = max(1, w//(3 if span < side/2 else 6))
    origin = np.clip(np.round((centre*n/100-w/2)/step)*step, 0, n-w).astype(int)
    return (*origin, w)


def _prepare(image, width, at, box, ref, plus, minus):
    """Compute crop, scale, local points and padded SAM queries."""
    n = len(image)
    if image.shape[1] != n or width <= 0 or (at is None and box is None and ref is None):
        return None
    bounds = np.array(ref.bounds).reshape(2, 2) if ref else np.array([_xy(q) for q in box]) if box is not None else None
    crop = _crop(n, width, at, bounds)
    origin, w = np.array(crop[:2]), crop[2]
    scale = 1024*n/(width*w)
    def local(q):
        return (np.array(_xy(q))*n/100-origin)*1024/w
    pos = ([local(at)] if at is not None else []) + list(map(local, plus))
    neg = list(map(local, minus))
    target = Polygon([local(q) for q in ref.exterior.coords]) if ref else None
    prompts = [[]]
    if bounds is not None:
        rect = np.sort(np.array(list(map(local, bounds))), axis=0)
        if ref:
            # A part being added may lie outside the present outline.
            rect = np.array([np.min([*rect, *pos], axis=0), np.max([*rect, *pos], axis=0)])
            prompts = [list(np.clip(rect + np.array([[-d], [d]])*scale, 0, 1024)) for d in (.8, -1.5, 3.)]
        else:
            # Leave less of the neighbouring roofs inside a loosely drawn box.
            prompts = [list(rect.mean(axis=0) + .84*(rect-rect.mean(axis=0)))]
    elif pos:
        prompts.append(list(np.clip(pos[0]+np.array([[-8,-8],[8,8]])*scale, 0, 1024)))
    queries = []
    for corners in prompts:
        points = pos + neg + corners
        labels = [1]*len(pos) + [0]*len(neg) + ([2, 3] if corners else [])
        if 2 not in labels:
            points, labels = [*points, (0, 0)], [*labels, -1]
        queries.append((points, labels))
    return dict(crop=crop, scale=scale, pos=pos, neg=neg, target=target,
                bounds=bounds, prompts=prompts, queries=queries)


def _solve(image, width, ref, spec, maps, ask, tile=None):
    """Score candidate masks from ask(i) and straighten the winner."""
    n = len(image)
    crop, scale = spec["crop"], spec["scale"]
    pos, neg, target, bounds = spec["pos"], spec["neg"], spec["target"], spec["bounds"]
    origin, w = np.array(crop[:2]), crop[2]
    if tile is None:
        tile = _tile(image, crop)
    roof = None
    if maps is not None:
        transform = np.column_stack((np.eye(2)*w/256, origin))*len(maps)/n
        roof = cv2.warpAffine(maps[..., 0], transform, (256, 256), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    small = cv2.resize(tile, (256, 256), interpolation=cv2.INTER_AREA)
    grad = cv2.morphologyEx(small, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)).mean(axis=2)
    candidates = []
    for i, corners in enumerate(spec["prompts"]):
        if corners and bounds is None:
            # Reward corroboration among point masks. A box itself forces similar extents.
            for j, item in enumerate(candidates):
                support = max((c.stability*_mask_iou(item.mask, c.mask)
                               for c in candidates if c is not item), default=0.)
                bonus = .3*support - max(0, .85-item.stability)
                candidates[j] = item._replace(score=item.score + bonus)
        for confidence, logits in ask(i):
            item = _candidate(logits, confidence, grad, scale, roof, pos, neg, target)
            if item:
                candidates.append(item)
    fallback = _result(ref, width)
    if not candidates:
        return fallback
    logits, best, agreement = _consensus(candidates, bounds is None)
    weak = best.stability < .85 or (best.confidence < .9 and best.stability < .95)
    if weak:
        logits = cv2.GaussianBlur(logits, (0, 0), .4*scale/4)
    p, contour = _trace(logits, tile, scale, pos, neg, weak)
    if p is None and logits is not best.logits:
        p, contour = _trace(best.logits, tile, scale, pos, neg, False)
    if p is None:
        return fallback
    if target is not None:
        # Require shared footprint, similar size and a nearby centre even on terraced streets.
        if not .55 <= p.area/target.area <= 1.8 or _overlap(p, target) < .43 or p.centroid.distance(target.centroid) > max(4*scale, .2*np.sqrt(target.area)):
            return fallback
    polygon = Polygon((np.array(p.exterior.coords)*w/1024 + origin)*100/n)
    result = _result(polygon, width, best.confidence, "sam")
    if result:
        result["edges"] = _edge_scores(p, tile, contour, scale)
        result["agreement"] = round(float(agreement), 4)
        result["sure"] = not weak and _reliable(p, result["edges"], agreement)
    return result or fallback


def _outline(image, width, at, box, ref, plus, minus, maps):
    spec = _prepare(image, width, at, box, ref, plus, minus)
    if spec is None:
        return None
    tile, z = _embed(image, spec["crop"])

    def ask(i):
        for score, mask in _ask(z, *spec["queries"][i]):
            # Match packMasks in outlineTile.ts, including ties and the sign near zero.
            magnitude = np.clip(np.floor(abs(mask).astype(float)*1000 + .5), 1, 32767)
            yield score, np.float32(np.sign(mask)*magnitude)/np.float32(1000)

    return _solve(image, width, ref, spec, maps, ask, tile=tile)
