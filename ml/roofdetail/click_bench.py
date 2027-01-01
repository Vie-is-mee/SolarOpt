"""Local click segmentation and a photo-disjoint audit; never a Vietnamese accuracy score.

Run: python check.py py ../ml/roofdetail/click_bench.py -s
The rejected candidate stays here so the reported experiment is reproducible.
"""
from pathlib import Path
import json
import time

import cv2
import numpy as np
from shapely import wkt
from shapely.affinity import rotate
from shapely.geometry import Point, Polygon, box
from app.services.object_kinds import infer_kind

ROOT = Path(__file__).resolve().parents[2]
SEED = 41029


def object_at(image, width_m, roof, point, contrast=16):
    """Try colour, closed edges and local roof contrast in a twelve metre window."""
    empty = {'found': False}
    if not np.isfinite(width_m) or width_m <= 0 or len(roof) < 3:
        return empty
    boundary = Polygon([(p['x'] * width_m / 100, p['y'] * width_m / 100) for p in roof])
    clicked = Point(point['x'] * width_m / 100, point['y'] * width_m / 100)
    if not boundary.is_valid or not boundary.covers(clicked):
        return empty
    h, w = image.shape[:2]
    scale = w / width_m
    cx, cy = round(clicked.x * scale), round(clicked.y * scale)
    radius = max(6, round(6 * scale))
    x0, x1 = max(0, cx-radius), min(w, cx+radius+1)
    y0, y1 = max(0, cy-radius), min(h, cy+radius+1)
    if x1-x0 < 5 or y1-y0 < 5:
        return empty
    factor = min(1., 10 / scale)
    patch = cv2.resize(image[y0:y1, x0:x1], None, fx=factor, fy=factor)
    px, py = round((cx-x0)*factor), round((cy-y0)*factor)
    ph, pw = patch.shape[:2]
    if not 1 <= px < pw-1 or not 1 <= py < ph-1:
        return empty
    smooth = cv2.GaussianBlur(patch, (3, 3), .6)
    lab = cv2.cvtColor(smooth, cv2.COLOR_BGR2LAB).astype(np.float32)
    gray = cv2.cvtColor(smooth, cv2.COLOR_BGR2GRAY)
    seed = np.median(lab[py-1:py+2, px-1:px+2], axis=(0, 1))
    distance = np.linalg.norm(lab-seed, axis=2)
    roof_tone = cv2.GaussianBlur(lab, (0, 0), max(2, scale*factor))
    local = np.linalg.norm(lab-roof_tone, axis=2)
    masks = [(distance < v).astype(np.uint8) for v in (12, 22, 36, 52)]
    masks += [(local > v).astype(np.uint8) for v in (8, 16, 26)]
    for lo, hi in ((20, 55), (40, 100)):
        edges = cv2.Canny(gray, lo, hi)
        masks.append(1-cv2.morphologyEx((edges > 0).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)))
    candidates = []
    for mask in masks:
        if not mask[py, px]:
            continue
        _, labels = cv2.connectedComponents(mask)
        core = (labels == labels[py, px]).astype(np.uint8)
        if core[0].any() or core[-1].any() or core[:, 0].any() or core[:, -1].any():
            continue
        effective = scale*factor
        if not .1 <= core.sum()/effective**2 <= 30:
            continue
        contour = max(cv2.findContours(core, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea)
        if len(contour) < 3:
            continue
        rim = cv2.dilate(core, np.ones((5, 5), np.uint8)).astype(bool) & ~core.astype(bool)
        if rim.sum() < 4:
            continue
        delta = float(np.linalg.norm(np.median(lab[core > 0], axis=0)-np.median(lab[rim], axis=0)))
        if delta < contrast:
            continue
        rect = cv2.boxPoints(cv2.minAreaRect(contour))
        rect_area = cv2.contourArea(rect)
        if rect_area > 0 and cv2.contourArea(contour)/rect_area >= .8:
            corners = rect + .5
        else:
            epsilon = .06*effective
            corners = cv2.approxPolyDP(contour, epsilon, True)[:, 0].astype(float)+.5
            while len(corners) > 8 and epsilon < effective:
                epsilon *= 1.5
                corners = cv2.approxPolyDP(contour, epsilon, True)[:, 0].astype(float)+.5
        if not 3 <= len(corners) <= 8:
            continue
        xy = (corners/factor + (x0, y0))/scale
        shape = Polygon(xy)
        if not shape.is_valid or not .1 <= shape.area <= 30 or not shape.covers(clicked) or not boundary.covers(shape):
            continue
        # Closed regions with stable colour beat roof texture around the click.
        spread = float(np.median(np.linalg.norm(lab[core > 0]-np.median(lab[core > 0], axis=0), axis=1)))
        rank = delta / (12+spread)
        candidates.append((rank, shape))
    if not candidates:
        return empty
    _, shape = max(candidates, key=lambda item: item[0])
    kind = infer_kind('Hộp sáng')
    return dict(found=True, ring=[dict(x=x/width_m*100, y=y/width_m*100) for x, y in list(shape.exterior.coords)[:-1]],
                **({'kind_guess': kind} if kind != 'other' else {}))


def _clicks(shape, rng):
    centre = shape.centroid
    x0, y0, x1, y1 = shape.bounds
    middle = box((3*x0+x1)/4, (3*y0+y1)/4, (x0+3*x1)/4, (y0+3*y1)/4).intersection(shape)
    fallback = middle.area < 1e-10
    if fallback:
        support = max(shape.geoms, key=lambda p: p.area) if hasattr(shape, 'geoms') else shape
        x0, y0, x1, y1 = support.bounds
        middle = box((3*x0+x1)/4, (3*y0+y1)/4, (x0+3*x1)/4, (y0+3*y1)/4).intersection(support)
    x0, y0, x1, y1 = middle.bounds
    result = [centre]
    for _ in range(10000):
        p = Point(rng.uniform(x0, x1), rng.uniform(y0, y1))
        if middle.covers(p):
            result.append(p)
            if len(result) == 5:
                return result, fallback
    raise ValueError('Could not seed four clicks in the middle half')


def _iou(a, b):
    return 0. if b is None else a.intersection(b).area/a.union(b).area


def measure(cache=None):
    cv2.setNumThreads(1)
    started = time.monotonic()
    paths = sorted(Path(cache or ROOT/'var/task14').glob('*_object.npz'))
    rng = np.random.default_rng(SEED)
    photos = sorted({p.name.split('_')[0] for p in paths})
    order = rng.permutation(len(photos))
    training = {photos[i] for i in order[:len(photos)//2]}
    records, sizes = [], []
    fallback_count = centre_outside = 0
    for path in paths:
        photo = path.name.split('_')[0]
        with np.load(path) as data:
            shapes = [p for raw in data['truth'] if (p := wkt.loads(str(raw))).area >= .3]
            roof = wkt.loads(str(data['outline']))
            width = float(data['width']); image = data['image']
            parts = list(roof.geoms) if roof.geom_type == 'MultiPolygon' else [roof]
            for truth in shapes:
                part = min(parts, key=lambda p: p.distance(truth.representative_point()))
                rings = [dict(x=x/width*100, y=y/width*100) for x, y in list(part.exterior.coords)[:-1]]
                if photo in training:
                    rect = np.asarray(truth.minimum_rotated_rectangle.exterior.coords)[:4]
                    sizes.append(sorted(np.linalg.norm(rect-np.roll(rect, 1, axis=0), axis=1))[:3:2])
                clicks, fallback = _clicks(truth, rng)
                fallback_count += int(fallback); centre_outside += int(not truth.covers(truth.centroid))
                xy = np.asarray(part.exterior.coords)
                edges = np.diff(xy, axis=0); edge = edges[np.argmax(np.linalg.norm(edges, axis=1))]
                angle = float(np.degrees(np.arctan2(edge[1], edge[0])))
                for click in clicks:
                    scores = {}
                    for level in (8, 16, 24):
                        answer = object_at(image, width, rings, dict(x=click.x/width*100, y=click.y/width*100), level)
                        predicted = Polygon([(p['x']*width/100, p['y']*width/100) for p in answer['ring']]) if answer['found'] else None
                        scores[level] = (_iou(truth, predicted), not answer['found'])
                    records.append(dict(train=photo in training, photo=photo, crop=path.name, truth=truth, click=click, angle=angle, scores=scores))
    if not records or not sizes:
        raise RuntimeError('Too few labelled objects to split by photo')
    median_size = np.median(sizes, axis=0)
    best = max((8, 16, 24), key=lambda k: np.mean([r['scores'][k][0] >= .5 for r in records if r['train']]))
    def totals(rows, method):
        values, missing = [], []
        for row in rows:
            if method == 'candidate':
                score, absent = row['scores'][best]
            else:
                w, h = (1, 1) if method == 'fixed_1m' else median_size
                p = row['click']
                score, absent = _iou(row['truth'], rotate(box(p.x-w/2, p.y-h/2, p.x+w/2, p.y+h/2), row['angle'], origin=(p.x,p.y))), False
            values.append(score); missing.append(absent)
        return dict(clicks=len(rows), photos=len({r['photo'] for r in rows}), crops=len({r['crop'] for r in rows}), objects=len(rows)//5,
                    iou50_share=float(np.mean(np.asarray(values) >= .5)), median_iou=float(np.median(values)), found_false_share=float(np.mean(missing)))
    report = dict(seed=SEED, region='Dutch checked crops only; lab/vn has no object labels and is not scored',
                  protocol='Random half of photos for tuning; frozen other half for reporting. Five clicks per true object >= 0.3 m2. Median-size baseline fitted only on training photos.',
                  training_photos=sorted(training), reporting_photos=sorted(set(photos)-training), contrast=best, median_size_m=median_size.tolist(), middle_half_fallback_objects=fallback_count, centre_outside_labels=centre_outside,
                  caveat="Empty central halves of fragmented labels use the largest component central half; IoU still uses the full label. Geometric centre clicks are not moved.", train={}, report={})
    for split in ('train', 'report'):
        rows = [r for r in records if r['train'] == (split == 'train')]
        report[split] = {method: totals(rows, method) for method in ('candidate', 'fixed_1m', 'median_box')}
    held = report['report']
    report['accepted'] = all(held['candidate']['iou50_share'] >= held[b]['iou50_share']+.10 for b in ('fixed_1m', 'median_box'))
    report['seconds'] = time.monotonic()-started
    reviewed = json.loads((ROOT/'var/review/labels.json').read_text(encoding='utf-8'))
    report['picture_review_verdicts'] = {v: sum(r['verdict']==v for r in reviewed) for v in ('real','not real','unclear')}
    report['unlabelled_vietnamese_photos'] = len(list((ROOT/'lab/vn').glob('*.jpg')))
    destination = Path(__file__).with_name('click_results.json')
    destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2), flush=True)
    return report


def test_click_candidate_guards():
    image = np.full((160, 160, 3), 80, np.uint8)
    roof = [dict(x=x, y=y) for x, y in ((5, 5), (95, 5), (95, 95), (5, 95))]
    assert object_at(image, 16, roof, dict(x=50, y=50)) == {'found': False}
    image[70:90, 70:90] = 220
    answer = object_at(image, 16, roof, dict(x=50, y=50))
    assert answer['found'] and 3 <= len(answer['ring']) <= 8
    assert not object_at(image, 16, roof, dict(x=0, y=0))['found']


def test_click_benchmark():
    measure()


if __name__ == '__main__':
    measure()
