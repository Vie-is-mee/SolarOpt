"""Conservative labels from moved 3DBAG planes and AHN; no Vietnamese accuracy claim."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np
from shapely.affinity import translate
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ml.roofsense.build_dataset import lean, outline_flags, paint
from ml.roofdetail.spec import GSD, ROOF, FOLD, STEP, OBJECT, RIM, SLOPE_BITS, OBJECT_BITS, bit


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


def make(area_dir, photo='Actueel_orthoHR.jpg') -> dict:
    """Return BGR image and uint16 positive/known masks at 0.15 metres per pixel."""
    area = Path(area_dir)
    info = json.loads((area / 'area.json').read_text(encoding='utf-8'))
    span = float(info.get('span', 320))
    n = round(span / GSD)
    path = Path(photo)
    if not path.is_absolute() and not path.is_file():
        path = area / path
    image = cv2.imread(str(path))
    if image is None:
        raise ValueError(f'Cannot read photo: {path}')
    image = cv2.resize(image, (n, n), interpolation=cv2.INTER_AREA)
    flags = np.zeros((n, n), np.uint16)
    known = np.full((n, n), bit(ROOF), np.uint16)
    plane = np.zeros((n, n), np.int32)
    house = np.zeros((n, n), np.int32)
    slope = np.zeros((n, n, 2), np.float16)
    rise = np.full((n, n), np.nan, np.float16)
    bare = np.full((n, n), np.nan, np.float32)
    laser = None
    laser_path = area / 'laser.npz'
    if laser_path.is_file():
        with np.load(laser_path) as data:
            laser = data['dsm'].astype(np.float32)
    groups = _features(area, info)
    names = sorted(groups)
    outlines = [unary_union([s for s, _, _ in groups[k]]).buffer(0) for k in names]
    # The imported matcher is calibrated at 0.3 m; preserve that coordinate system.
    small = cv2.resize(image, (round(span / .3),) * 2, interpolation=cv2.INTER_AREA)
    from shapely.affinity import scale
    match_shapes = [scale(max(_parts(s), key=lambda p: p.area), xfact=.5, yfact=.5, origin=(0, 0)) for s in outlines]
    moves = lean(small, match_shapes) if names else np.zeros((0, 3))
    del small
    bounds, houses, pid = box(0, 0, n - 1, n - 1), [], 0
    for hid, (name, outline, move) in enumerate(zip(names, outlines, moves), 1):
        dx, dy, fit = float(move[0]) * 2, float(move[1]) * 2, float(move[2])
        moved = translate(outline, dx, dy).intersection(bounds)
        if moved.is_empty:
            continue
        hr, hm, _, _ = _window(moved, n)
        house[hr][hm] = hid
        flags[hr][hm] |= bit(ROOF)
        known[hr][hm] = 0
        good = fit >= .36 and moved.area >= .75 * outline.area
        records = []
        for shape, vec, offset in groups[name]:
            shape = translate(shape, dx, dy).intersection(bounds)
            if shape.is_empty:
                continue
            pr, pm, px, py = _window(shape, n)
            yy, xx = np.nonzero(pm)
            yy, xx = yy + py, xx + px
            if not len(xx):
                continue
            pid += 1
            plane[pr][pm] = pid
            slope[pr][pm] = vec
            projected = ((xx + .5 - dx) * vec[0] + (yy + .5 - dy) * vec[1]) * GSD
            sampled = np.full(len(xx), np.nan, np.float32)
            if laser is not None:
                lh, lw = laser.shape
                lx = np.floor((xx + .5 - dx) * lw / n).astype(int)
                ly = np.floor((yy + .5 - dy) * lh / n).astype(int)
                in_source = (lx >= 0) & (ly >= 0) & (lx < lw) & (ly < lh)
                sampled[in_source] = laser[ly[in_source], lx[in_source]]
            valid = np.isfinite(sampled)
            intercept = offset
            if intercept is None and valid.sum() >= 4:
                intercept = float(np.percentile(sampled[valid] + projected[valid], 30))
            if intercept is not None:
                z = intercept - projected
                bare[yy, xx] = z
                rise[yy, xx] = sampled - z
                if valid.any() and np.mean(np.abs(sampled[valid] - z[valid]) > 1.5) > .5:
                    good = False
            records.append(dict(id=pid, polygon=shape, slope=vec, offset=intercept))
        if good:
            known[hr][hm] = bit(ROOF) | bit(FOLD) | bit(STEP) | SLOPE_BITS
        houses.append(dict(id=hid, name=name, polygon=moved, fit=fit, known=good, planes=records, shift=(dx, dy)))
    reliable = (known & bit(ROOF) != 0) & (house > 0)
    del laser
    finite = np.isfinite(rise) & reliable
    interior = cv2.erode(reliable.astype(np.uint8), np.ones((7, 7), np.uint8)).astype(bool)
    obj_known = finite & interior & (rise <= 7) & (rise >= -1.5)
    del finite
    raw = ((rise >= .3) & (rise <= 7) & obj_known).astype(np.uint8)
    count, components, stats, _ = cv2.connectedComponentsWithStats(raw)
    objects = np.zeros_like(raw)
    uncertain = np.zeros_like(raw)
    for i in range(1, count):
        x, y, w, h, area_px = stats[i]
        target = objects if min(w, h) * GSD >= .8 and area_px * GSD ** 2 >= .5 else uncertain
        roi = np.s_[y:y + h, x:x + w]
        target[roi][components[roi] == i] = 1
    del components, raw
    # Flat photo blobs cannot be called empty merely because AHN cannot see their height.
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    local = cv2.morphologyEx(gray, cv2.MORPH_OPEN, np.ones((31, 31), np.uint8))
    dark = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, np.ones((31, 31), np.uint8))
    contrast = ((cv2.absdiff(gray, local) > 40) | (cv2.absdiff(gray, dark) > 40)).astype(np.uint8) & interior.astype(np.uint8) & (1 - objects)
    contrast = cv2.morphologyEx(contrast, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    # Only blobs the size of a thing: a shaded slope or the pattern of the tiles is not a possible object.
    count, components, stats, _ = cv2.connectedComponentsWithStats(contrast)
    fits = (stats[:, 4] * GSD ** 2 > .25) & (stats[:, 4] * GSD ** 2 < 25) & (stats[:, 4] > .4 * stats[:, 2] * stats[:, 3])
    fits[0] = False
    contrast = fits[components].astype(np.uint8)
    del components
    uncertain |= contrast
    del gray, local, dark, contrast
    obj_known &= ~cv2.dilate(uncertain, np.ones((5, 5), np.uint8)).astype(bool)
    known[obj_known] |= bit(OBJECT) | bit(RIM)
    flags[objects > 0] |= bit(OBJECT)
    # Real laser objects have no kind labels; all five kind bits remain unknown.
    rim = objects & (1 - cv2.erode(objects, np.ones((3, 3), np.uint8)))
    flags[rim > 0] |= bit(RIM)
    known[objects > 0] |= bit(OBJECT) | bit(RIM)
    del objects, uncertain, obj_known, interior, rim
    outer, _ = outline_flags(house, lambda axis: np.ones(house.shape, bool))
    for axis in (0, 1):
        other = np.roll(plane, -1, axis)
        valid = reliable & np.roll(reliable, -1, axis) & (house == np.roll(house, -1, axis))
        edge = valid & (plane > 0) & (other > 0) & (plane != other) & ~outer
        edge[(-1,) if axis == 0 else (slice(None), -1)] = False
        height_known = np.isfinite(bare) & np.isfinite(np.roll(bare, -1, axis))
        delta = np.abs(bare - np.roll(bare, -1, axis))
        for index, selected in ((FOLD, edge & height_known & (delta <= .4)), (STEP, edge & height_known & (delta > .4))):
            flags[selected | np.roll(selected, 1, axis)] |= bit(index)
        missing = edge & ~height_known
        known[missing | np.roll(missing, 1, axis)] &= np.uint16(65535 ^ (bit(FOLD) | bit(STEP)))
    return dict(image=image, flags=flags, known=known, slope=slope, plane=plane, house=house, rise=rise, houses=houses, gsd=GSD, area=info)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('area')
    parser.add_argument('out')
    parser.add_argument('--photo', default='Actueel_orthoHR.jpg')
    args = parser.parse_args()
    data = make(args.area, args.photo)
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
