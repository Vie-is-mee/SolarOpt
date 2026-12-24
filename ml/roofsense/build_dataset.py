"""Training pictures for the roof reader, from open data only:

  Dutch areas      PDOK/Beeldmateriaal ortho photos, summer and spring (CC BY 4.0), 3DBAG LoD2.2 roof planes, TU Delft / 3DGI
                   (CC BY 4.0) and AHN laser heights (CC0): roofs, slopes, objects, trees, heights
  Satellite tiles  SpaceNet 2 (CC BY-SA 4.0): Shanghai, Khartoum, Paris, Las Vegas from WorldView-3 at 0.3 m, roofs drawn
                   by hand: blue sheet metal, concrete terraces and packed villages that Dutch cities do not have

Labels are moved onto the picture house by house (see `lean`): in any photo not taken straight from above a tall roof
stands metres away from its walls. Houses whose outline finds no matching edges are left out of training.

  flags bits: 0 roof, 1 tree, 2 object on a roof, 3 border between roof planes, 4 outline of a house,
              5 unknown (no loss at all), 6 outline unknown (two flush roofs, the photo shows nothing)

  python build_dataset.py OUT_DIR [--areas 80] [--test 8] [--workers 6] [--tiles 4500]
"""
import argparse, io, json, math, random, re, time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path

import cv2
import numpy as np
import requests
import shapely
from PIL import Image
from scipy.spatial import cKDTree
from shapely.geometry import Polygon

Image.MAX_IMAGE_PIXELS = None
SPAN, GSD, PARTS = 960, .3, 2          # metres, metres per pixel, pictures per side
SIZE = int(SPAN / GSD)
# RD New coordinates (m) of built-up areas: (x, y, radius)
TRAIN = {
    'utrecht': (136500, 456000, 2500), 'amsterdam-west': (117500, 487000, 2200), 'amsterdam-oost': (124500, 485500, 1800),
    'den-haag': (80500, 454500, 2800), 'rotterdam-n': (92500, 439500, 2200), 'rotterdam-z': (93500, 433000, 1800),
    'tilburg': (133500, 397000, 2200), 'breda': (112500, 399500, 2200), 'nijmegen': (187500, 427500, 2000),
    'arnhem': (190500, 443800, 1700), 'enschede': (257500, 471500, 2000), 'zwolle': (203000, 502500, 1800),
    'leiden': (93500, 463800, 1500), 'haarlem': (104000, 488500, 1700), 'maastricht': (176500, 317800, 1500),
    'den-bosch': (149500, 411000, 1700), 'apeldoorn': (194500, 469500, 2200), 'zoetermeer': (93500, 452500, 1600),
    'almere': (143500, 487500, 2200), 'amersfoort': (155000, 463000, 1800), 'alkmaar': (111500, 516500, 1500),
    'waalwijk-industry': (133500, 412500, 1300), 'venlo': (209000, 375500, 1700), 'roosendaal': (90500, 394500, 1500),
}
TEST = {'eindhoven': (161000, 383500, 2200), 'groningen': (233500, 581500, 2000), 'delft': (84500, 447300, 1500), 'dordrecht': (105500, 425000, 1600)}
ORTHO = 'https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0'
AHN = 'https://service.pdok.nl/rws/ahn/wcs/v1_0'
BAG = 'https://data.3dbag.nl/api/BAG3D/wfs'
SPACENET = 'https://spacenet-dataset.s3.amazonaws.com/'
SATELLITE = {'AOI_4_Shanghai': .65, 'AOI_5_Khartoum': .11, 'AOI_3_Paris': .12, 'AOI_2_Vegas': .12}      # share of the tiles
TILE = 650
REACH = 20                              # how far a roof may lean, pixels
K3 = np.ones((3, 3), np.uint8)


def get(url, params, tries=4, least=1000):
    why = ''
    for k in range(tries):
        try:
            r = requests.get(url, params=params, timeout=150)
            if r.status_code == 200 and len(r.content) > least:
                return r
            why = f'{r.status_code} {r.content[:120]}'
        except requests.RequestException as exc:
            why = type(exc).__name__
        time.sleep(3 * (k + 1))
    raise RuntimeError(f'{url}: {why}')


def surface(name, x0, y0):
    r = get(AHN, [('service', 'WCS'), ('version', '2.0.1'), ('request', 'GetCoverage'), ('coverageId', name), ('format', 'image/tiff'),
                  ('subset', f'x({x0},{x0 + SPAN})'), ('subset', f'y({y0},{y0 + SPAN})')])
    a = np.array(Image.open(io.BytesIO(r.content)), np.float32)
    a = np.where((a > 1000) | (a < -100), np.nan, a)
    from scipy.ndimage import distance_transform_edt
    hole = np.isnan(a)
    if hole.mean() > .7:
        raise RuntimeError('mostly without height data')
    a = a[tuple(distance_transform_edt(hole, return_distances=False, return_indices=True))]
    return cv2.resize(a, (SIZE, SIZE), interpolation=cv2.INTER_LINEAR)


def picture(layer, x0, y0):
    out, step, n = np.zeros((SIZE, SIZE, 3), np.uint8), SPAN / PARTS, SIZE // PARTS
    for i in range(PARTS):
        for j in range(PARTS):
            x, y = x0 + i * step, y0 + SPAN - (j + 1) * step
            r = get(ORTHO, dict(service='WMS', version='1.3.0', request='GetMap', layers=layer, styles='', crs='EPSG:28992',
                                bbox=f'{x},{y},{x + step},{y + step}', width=n, height=n, format='image/jpeg'))
            out[j * n:(j + 1) * n, i * n:(i + 1) * n] = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
    return out


def roof_planes(x0, y0):
    """[(rings in pixels, downhill slope vector in image axes, building)]"""
    r = get(BAG, dict(service='WFS', version='2.0.0', request='GetFeature', typeNames='BAG3D:lod22', outputFormat='application/json', srsName='EPSG:28992',
                      bbox=f'{x0},{y0},{x0 + SPAN},{y0 + SPAN},EPSG:28992', count=40000, propertyName='geom,b3_azimut,b3_hellingshoek,identificatie'))
    out = []
    for f in r.json()['features']:
        p, g = f['properties'], f['geometry']
        pitch = p.get('b3_hellingshoek') or 0
        if g is None or pitch > 78:
            continue
        az, t = math.radians(p.get('b3_azimut') or 0), math.tan(math.radians(pitch)) if pitch > 2 else 0
        for poly in (g['coordinates'] if g['type'] == 'MultiPolygon' else [g['coordinates']]):
            rings = [np.array(q, float)[:, :2] for q in poly]
            out.append(([np.c_[(q[:, 0] - x0) / GSD, (y0 + SPAN - q[:, 1]) / GSD] for q in rings], (math.sin(az) * t, -math.cos(az) * t), p['identificatie']))
    return out


def lean(image, outlines, heights=None):
    """Where each house stands in this picture: (shift right, shift down, fit 0..1) in pixels per outline.

    An outline fits where the picture changes across it. The camera angle is the same for a whole neighbourhood and the
    shift is that angle times the height of the roof, so nearby houses vote on the angle: that settles houses with a weak
    or repeating edge. Without heights neighbours simply vote on the shift."""
    im = cv2.GaussianBlur(image, (0, 0), .8).astype(np.float32)
    gx, gy = cv2.Sobel(im, cv2.CV_32F, 1, 0) / 8, cv2.Sobel(im, cv2.CV_32F, 0, 1) / 8
    k = (gx ** 2 + gy ** 2).argmax(2)[..., None]
    gx, gy = np.take_along_axis(gx, k, 2)[..., 0], np.take_along_axis(gy, k, 2)[..., 0]
    soft = np.maximum(np.hypot(gx, gy), max(6., float(np.percentile(np.hypot(gx, gy), 82))))
    gx, gy, (h, w) = (gx / soft).ravel(), (gy / soft).ravel(), im.shape[:2]
    dy, dx = np.mgrid[-REACH:REACH + 1, -REACH:REACH + 1]
    far, steps = np.hypot(dx, dy), (dy * w + dx).ravel()
    every = np.zeros((h, w), np.int32)
    for i, shape in enumerate(outlines, 1):
        cv2.fillPoly(every, [np.int32(np.round(np.array(shape.exterior.coords)))], i)
    tall, scores, known = np.zeros(len(outlines)) if heights is None else np.asarray(heights, float), np.zeros((len(outlines), *far.shape), np.float32), np.zeros(len(outlines), bool)
    for i, shape in enumerate(outlines):
        ring = np.array(shape.exterior.coords)
        side = np.diff(ring, axis=0)
        length = np.hypot(*side.T)
        n = np.maximum(1, (length / 1.5).astype(int))
        at = np.concatenate([a + s * ((np.arange(m) + .5) / m)[:, None] for a, s, m, q in zip(ring, side, n, length) if q > 1.2] or [ring[:1]])
        normal = np.concatenate([np.tile((s[1] / q, -s[0] / q), (m, 1)) for s, m, q in zip(side, n, length) if q > 1.2] or [ring[:1] * 0])
        # A wall shared with a roof of the same height does not show.
        near = [every[np.clip((at[:, 1] + v * normal[:, 1]).astype(int), 0, h - 1), np.clip((at[:, 0] + v * normal[:, 0]).astype(int), 0, w - 1)] for v in (-3, 3)]
        shared = np.any([(q > 0) & (q != i + 1) & (np.abs(tall[q - 1] - tall[i]) < 1) for q in near], 0)
        at, normal = at[~shared], normal[~shared]
        ok = (at.min(1) > REACH) & (at[:, 0] < w - REACH - 1) & (at[:, 1] < h - REACH - 1)
        at, normal = at[ok], normal[ok]
        if len(at) < 12:
            continue
        if len(at) > 500:
            pick = np.linspace(0, len(at) - 1, 500).astype(int)
            at, normal = at[pick], normal[pick]
        p = (at[:, 1].astype(int) * w + at[:, 0].astype(int))[:, None] + steps[None]
        scores[i] = np.abs(gx[p] * normal[:, :1] + gy[p] * normal[:, 1:]).mean(0).reshape(far.shape)
        known[i] = True
    out = np.zeros((len(outlines), 3))
    if known.sum() < 3:
        return out
    ids, centre = np.flatnonzero(known), np.array([(s.centroid.x, s.centroid.y) for s in outlines])
    own = scores[ids]
    if heights is None:
        votes, count, spread = own, 12, 120
    else:                                                       # by camera angle: -0.45 to 0.45 metres per metre of height
        angle = np.linspace(-.45, .45, 46, dtype=np.float32)
        ax, ay = np.meshgrid(angle, angle)
        votes = np.stack([cv2.remap(m, np.float32(REACH + ax * t / GSD), np.float32(REACH + ay * t / GSD), cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=float(m.mean()))
                          for m, t in zip(own, tall[ids])]) * np.clip(tall[ids] / 8, .1, 1.5)[:, None, None]
        count, spread = 40, 330
    d, j = cKDTree(centre[ids]).query(centre, min(count, len(ids)))
    weight = np.exp(-d / spread)
    for i in range(len(outlines)):
        around = np.tensordot(weight[i], votes[j[i]], 1) / weight[i].sum()
        if heights is not None:
            t = max(tall[i], 1.5) / GSD * (angle[1] - angle[0])
            around = cv2.remap(around, np.float32(dx / t + 22.5), np.float32(dy / t + 22.5), cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        # A lone house trusts its own edges a little more than the street.
        total = scores[i] + (.5 if heights is None else 1.5) * around - .002 * far
        b = total.argmax()
        out[i] = dx.flat[b], dy.flat[b], scores[i].flat[b] if known[i] else .4
    return out


def outline_flags(house, step):
    """Outline of every house, two pixels wide, and where two flush roofs make it invisible."""
    edge, hidden = np.zeros(house.shape, bool), np.zeros(house.shape, bool)
    for axis in (0, 1):
        other = np.roll(house, -1, axis)
        differ = house != other
        flush = differ & (house > 0) & (other > 0) & ~step(axis)
        for mask, target in ((differ & ~flush, edge), (flush, hidden)):
            mask[(-1,) if axis == 0 else (slice(None), -1)] = False
            target |= mask | np.roll(mask, 1, axis)
    return edge, hidden & ~edge


def paint(mask, rings, value):
    cv2.fillPoly(mask, [np.round(r * 16).astype(np.int32) for r in rings], value, shift=4)


def make(x0, y0):
    from scipy.ndimage import median
    planes = roof_planes(x0, y0)
    if len(planes) < 600:
        return None
    top, ground = surface('dsm_05m', x0, y0), surface('dtm_05m', x0, y0)
    height = np.clip(top - ground, 0, 60)
    ids = np.zeros((SIZE, SIZE), np.int32)
    for i, (rings, _, _) in enumerate(planes, 1):
        paint(ids, rings, i)
    roof = ids > 0
    table = np.array([(0, 0)] + [s for _, s, _ in planes], np.float32)
    col, row = np.meshgrid(np.arange(SIZE, dtype=np.float32) * GSD, np.arange(SIZE, dtype=np.float32) * GSD)
    fall = table[ids][..., 0] * col + table[ids][..., 1] * row
    level = np.zeros(len(planes) + 1, np.float32)
    seen = np.unique(ids[roof])
    level[seen] = median((top + fall)[roof], ids[roof], seen)
    plane = level[ids] - fall                                   # height of the bare roof plane under each pixel
    inner = cv2.erode(roof.astype(np.uint8), K3, iterations=2) > 0
    rise = np.where(inner, top - plane, 0)
    objects = cv2.morphologyEx(((rise > .45) & (rise < 7)).astype(np.uint8), cv2.MORPH_OPEN, K3)
    near, five = cv2.dilate(roof.astype(np.uint8), K3, iterations=2) > 0, np.ones((5, 5), np.uint8)
    tree = cv2.morphologyEx(cv2.morphologyEx(((height > 2.5) & ~near).astype(np.uint8), cv2.MORPH_CLOSE, five), cv2.MORPH_OPEN, five) > 0
    names, house_of = np.unique([b for *_, b in planes], return_inverse=True)
    house_of = np.r_[0, house_of + 1]
    houses = house_of[ids]
    parts = [[] for _ in names]
    for (rings, _, _), b in zip(planes, house_of[1:]):
        shape = Polygon(rings[0])
        parts[b - 1].append(shape if shape.is_valid else shape.buffer(0))
    kept, outlines = [], []
    for b, shapes in enumerate(parts, 1):
        u = shapely.unary_union([q.buffer(.4, join_style=2) for q in shapes])
        u = max(u.geoms, key=lambda g: g.area) if u.geom_type == 'MultiPolygon' else u
        if u.geom_type == 'Polygon' and u.area * GSD ** 2 > 6:
            kept.append(b), outlines.append(u.simplify(.7))
    tall = median(height, houses, np.arange(len(names) + 1))
    boxes, low_first = shapely.bounds(outlines), np.argsort(tall[kept])
    result = {}
    for name, layer in (('summer', 'Actueel_ortho25'), ('spring', 'Actueel_orthoHR')):
        image = picture(layer, x0, y0)
        moves = lean(image, outlines, tall[kept])
        new, stands, thing, unknown = np.zeros_like(ids), np.where(roof, 0, height), np.zeros_like(objects), roof.copy()
        for i in low_first:                                     # a taller roof hides what is behind it
            dx, dy, fit = int(moves[i, 0]), int(moves[i, 1]), moves[i, 2]
            pad = REACH + 1
            if boxes[i][0] < pad or boxes[i][1] < pad or boxes[i][2] > SIZE - pad or boxes[i][3] > SIZE - pad:
                dx = dy = 0
            x, y, r, b = np.clip(np.r_[np.floor(boxes[i][:2]) - 1, np.ceil(boxes[i][2:]) + 2].astype(int), 0, SIZE)
            mask = houses[y:b, x:r] == kept[i]
            to = slice(y + dy, b + dy), slice(x + dx, r + dx)
            for source, target in ((ids, new), (height, stands), (objects, thing)):
                target[to][mask] = source[y:b, x:r][mask]
            unknown[to][mask] = fit < .36
        here = new > 0
        slope = table[new]
        house = house_of[new]
        jump = lambda a, axis: np.abs(a - np.roll(a, -1, axis))
        outline, hidden = outline_flags(house, lambda axis: jump(stands, axis) > 1)
        border = np.zeros(here.shape, bool)
        for axis in (0, 1):
            other = np.roll(new, -1, axis)
            border |= (new != other) & here & (other > 0) & ((jump(slope[..., 0], axis) + jump(slope[..., 1], axis) > .15) | (jump(stands, axis) > .8))
        border[-1], border[:, -1] = False, False
        flags = here | (tree & ~here).astype(np.uint8) << 1 | (thing > 0).astype(np.uint8) << 2 | cv2.dilate(border.astype(np.uint8), K3) << 3
        flags = flags | outline.astype(np.uint8) << 4 | unknown.astype(np.uint8) << 5 | hidden.astype(np.uint8) << 6
        result[name] = dict(image=image, flags=flags.astype(np.uint8), slope=np.clip(slope * 40, -127, 127).astype(np.int8), height=np.clip(stands * 8, 0, 255).astype(np.uint8))
        result[name]['moved'] = np.hypot(moves[:, 0], moves[:, 1]) * GSD, moves[:, 2]
    return result


def listing(prefix):
    out, token = [], None
    while True:
        r = get(SPACENET, {'list-type': 2, 'prefix': prefix, **({'continuation-token': token} if token else {})}).text
        out += re.findall(r'<Key>([^<]+)</Key>.*?<Size>(\d+)</Size>', r)
        token = (re.findall('<NextContinuationToken>([^<]+)', r) or [None])[0]
        if token is None:
            return out


def tile(city, number):
    """(picture, flags) of one satellite tile, roofs as drawn and then moved like the Dutch ones."""
    import tifffile
    base, name = f'{SPACENET}spacenet/SN2_buildings/train/{city}/', f'SN2_buildings_train_{city}_'
    drawn = get(f'{base}geojson_buildings/{name}geojson_buildings_img{number}.geojson', {}, least=0).json()['features']
    with tifffile.TiffFile(io.BytesIO(get(f'{base}PS-RGB/{name}PS-RGB_img{number}.tif', {}).content)) as t:
        raw, page = t.asarray(), t.pages[0]
        scale, origin = page.tags[33550].value, page.tags[33922].value
    lit = raw.max(2) > 0
    if lit.mean() < .5:
        return None
    lo, hi = np.percentile(raw[lit], (1, 99), axis=0)
    # One curve for the three colours, bright enough to look like the map in the app.
    image = np.clip((raw - lo) / np.maximum(1, (hi - lo).mean() * .5 + (hi - lo) * .5), 0, 1) ** .7
    image = (image[..., ::-1] * 255).astype(np.uint8).copy()
    outlines = []
    for f in drawn:
        g = f['geometry']
        for poly in ([g['coordinates']] if g['type'] == 'Polygon' else g['coordinates'] if g['type'] == 'MultiPolygon' else []):
            a = np.array([q[:2] for q in poly[0]])
            shape = Polygon(np.c_[(a[:, 0] - origin[3]) / scale[0], (origin[4] - a[:, 1]) / scale[1]]) if len(a) > 3 else None
            if shape is not None and shape.is_valid and shape.area > 25:
                outlines.append(shape)
    if not outlines:
        return None
    moves, house = lean(image, outlines), np.zeros((TILE, TILE), np.int32)
    unknown = ~lit
    for i in np.argsort([-s.area for s in outlines]):
        dx, dy, fit = moves[i]
        ring = np.array(outlines[i].exterior.coords)
        if fit > 0 and fit < .33:
            paint(doubt := np.zeros((TILE, TILE), np.uint8), [ring], 1)
            unknown |= doubt > 0
        paint(house, [ring + (dx, dy)], int(i) + 1)
    edge, _ = outline_flags(house, lambda axis: np.ones(house.shape, bool))
    return image, ((house > 0) | edge.astype(np.uint8) << 4 | unknown.astype(np.uint8) << 5).astype(np.uint8), moves


def satellite(out, count, workers):
    """One tile in ten is kept for testing. Everything lands in two arrays that both trainings can map into memory."""
    rng, jobs = random.Random(11), []
    for city, share in SATELLITE.items():
        numbers = sorted(int(re.search(r'img(\d+)\.', k)[1]) for k, size in listing(f'spacenet/SN2_buildings/train/{city}/geojson_buildings/') if int(size) > 4000)
        jobs += [(city, n) for n in rng.sample(numbers, min(len(numbers), int(count * share)))]
    rng.shuffle(jobs)

    def work(job):
        try:
            return job, tile(*job)
        except Exception as exc:
            return job, str(exc)[:120]
    pictures, flags = (np.lib.format.open_memmap(out / f'satellite_{n}.npy', 'w+', np.uint8, (len(jobs), TILE, TILE) + s) for n, s in (('image', (3,)), ('flags', ())))
    names, started = [], time.time()
    with ThreadPoolExecutor(workers) as pool:
        for i in range(0, len(jobs), 64):                       # in batches: finished tiles must not pile up in memory
            for job, got in pool.map(work, jobs[i:i + 64]):
                if isinstance(got, tuple):
                    pictures[len(names)], flags[len(names)] = got[:2]
                    names.append(f'{job[0]}_{job[1]}')
            if i % 640 == 0:
                print(f'{i}/{len(jobs)} satellite tiles tried, {len(names)} kept, {time.time() - started:.0f} s', flush=True)
    (out / 'satellite.json').write_text(json.dumps(names))


def area(job):
    folder, name, x, y = job
    try:
        maps_of = make(x, y)
        if maps_of is None:
            return f'{name} {x},{y}: too few roofs'
        for season, maps in maps_of.items():
            moved, fit = maps.pop('moved')
            print(f'  {name} {season}: roofs moved {np.median(moved):.1f} m, {np.percentile(moved, 90):.1f} m for one in ten, {(fit < .36).mean():.0%} left out', flush=True)
            to = Path(folder) / f'{name}_{x}_{y}_{season}'
            to.mkdir()
            for k, v in maps.items():
                np.save(to / f'{k}.npy', v)
        return 'ok'
    except Exception as exc:
        return f'{name} {x},{y}: {type(exc).__name__} {exc}'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out'), ap.add_argument('--areas', type=int, default=80), ap.add_argument('--test', type=int, default=8), ap.add_argument('--workers', type=int, default=6), ap.add_argument('--tiles', type=int, default=4500)
    args = ap.parse_args()
    out, rng, jobs = Path(args.out), random.Random(7), []
    for split, places, count in (('test', TEST, args.test), ('train', TRAIN, args.areas)):
        (out / split).mkdir(parents=True, exist_ok=True)
        taken, names = [], list(places)
        for i in range(count):
            name = names[i % len(names)]
            x, y, r = places[name]
            for _ in range(60):
                at = (int(x + rng.uniform(-r, r) - SPAN / 2), int(y + rng.uniform(-r, r) - SPAN / 2))
                if all(abs(at[0] - a) > SPAN or abs(at[1] - b) > SPAN for a, b in taken):
                    taken.append(at)
                    jobs.append((str(out / split), name, *at))
                    break

    satellite(out, args.tiles, args.workers * 6)
    done, started = 0, time.time()
    with ProcessPoolExecutor(args.workers) as pool:
        for i, f in enumerate(as_completed([pool.submit(area, j) for j in jobs]), 1):
            r = f.result()
            done += r == 'ok'
            print(f'{i}/{len(jobs)} tried, {done} areas, {time.time() - started:.0f} s' + ('' if r == 'ok' else f' · {r}'), flush=True)


if __name__ == '__main__':
    main()
