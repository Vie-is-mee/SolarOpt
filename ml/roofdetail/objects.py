"""Metric, supersampled roof objects; synthetic labels are never real-roof accuracy."""
import argparse
import math
import sys
from pathlib import Path

import cv2
import numpy as np

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ml.roofdetail.spec import GSD, ROOF, OBJECT, RIM, TANK, SOLAR_PANEL, SKYLIGHT, STRUCTURE, EQUIPMENT, OBJECT_BITS, bit

# Dimensions are metres, not pixels. Appearance ranges deliberately overlap the roof.
CATALOGUE = {
    'steel_upright': (TANK, (.9, 1.6), (.9, 1.6), (1., 2.2)),
    'steel_lying': (TANK, (1., 1.3), (1.5, 2.2), (.7, 1.4)),
    'plastic': (TANK, (.8, 1.6), (.8, 1.6), (.8, 2.)),
    'heater': (TANK, (1.5, 2.), (1.5, 2.5), (.5, 1.4)),
    'ac': (EQUIPMENT, (.8, 1.), (.3, .9), (.5, .9)),
    'vent': (EQUIPMENT, (.4, .6), (.4, .6), (.4, 1.2)),
    'chimney': (EQUIPMENT, (.4, .9), (.4, .9), (.6, 1.8)),
    'skylight': (SKYLIGHT, (.6, 1.4), (.8, 2.), (0., 0.)),
    'clear_strip': (SKYLIGHT, (.6, 1.2), (2., 5.), (0., 0.)),
    'panel': (SOLAR_PANEL, (1.1, 1.1), (2.3, 2.3), (.08, .2)),
    'stairwell': (STRUCTURE, (2., 4.), (3., 6.), (2., 3.)),
    'dish': (EQUIPMENT, (.7, 1.5), (.7, 1.5), (.6, 1.5)),
    'antenna': (EQUIPMENT, (.6, .9), (.6, .9), (2., 5.)),
    'pots': (EQUIPMENT, (.7, 1.5), (.7, 1.5), (.3, .8)),
    'clothes': (EQUIPMENT, (1.2, 2.4), (1., 2.), (1., 1.8)),
    'rust': (None, (.8, 2.5), (.8, 3.), (0., 0.)),
    'tree_shadow': (None, (1., 4.), (1., 4.), (0., 0.)),
    'ribs': (None, (1., 3.), (1., 3.), (0., 0.)),
    'parapet_corner': (None, (1., 3.), (1., 3.), (0., 0.)),
    'puddle': (None, (.8, 2.5), (.8, 3.), (0., 0.)),
    'stain': (None, (.8, 2.5), (.8, 3.), (0., 0.)),
    'repair': (None, (.8, 2.5), (.8, 3.), (0., 0.)),
    'same_roof': (None, (.8, 2.5), (.8, 3.), (0., 0.)),
}


def sample_spec(name, rng):
    channel, xr, yr, zr = CATALOGUE[name]
    w, h, z = (float(rng.uniform(*r)) for r in (xr, yr, zr))
    if name in ('steel_upright', 'plastic', 'vent'):
        h = w
    return dict(name=name, channel=channel, width_m=w, depth_m=h, height_m=z)


def _sprite(spec, pixels, rng, ambient, source, shade):
    """All foregrounds and negative controls pass through the same 4x rasterizer."""
    w, h = (max(3, int(round(v * 4))) for v in pixels)
    n, m = h + 8, w + 8
    colour = np.full((n, m, 3), ambient, np.float32)
    alpha = np.zeros((n, m), np.uint8)
    x0, y0, x1, y1 = 4, 4, w + 3, h + 3
    name = spec['name']
    cv2.rectangle(alpha, (x0, y0), (x1, y1), 255, -1)
    c = np.clip(np.asarray(ambient) + rng.uniform(-22, 22) + rng.uniform(-8, 8, 3), 15, 245)
    if name in ('steel_upright', 'steel_lying', 'plastic', 'vent'):
        alpha[:] = 0
        cv2.ellipse(alpha, ((m - 1) // 2, (n - 1) // 2), (max(1, w // 2), max(1, h // 2)), 0, 0, 360, 255, -1)
        base = np.array([175, 180, 182]) if name != 'plastic' else (np.array([170, 100, 35]) if rng.random() < .6 else np.array([215] * 3))
        xx, yy = np.linspace(-1, 1, m)[None, :], np.linspace(-1, 1, n)[:, None]
        side = xx * shade[0] + yy * shade[1]
        gloss = 62 * np.exp(-((side + .32) / .12) ** 2)
        colour[:] = np.clip(base + (gloss - 84 * side)[..., None] + rng.normal(0, 4, (n, m, 1)), 15, 250)
        if name in ('steel_lying', 'steel_upright'):
            for y in (n // 4, n * 3 // 4):
                cv2.line(colour, (4, y), (m - 5, y), (95., 100., 105.), max(1, h // 35))
    elif name in ('panel', 'heater', 'skylight', 'clear_strip'):
        colour[:] = ([50, 38, 26] if name == 'panel' else [112, 105, 86])
        cv2.rectangle(colour, (x0, y0), (x1, y1), (185., 187., 190.), 2)
        step = max(3, w // (8 if name == 'heater' else 4))
        for x in range(5, m - 4, step):
            cv2.line(colour, (x, y0), (x, y1), (135., 127., 108.), 1 if name != 'heater' else 2)
        if name == 'heater':
            cv2.rectangle(colour, (x0, y0), (x1, min(y1, y0 + max(3, h // 5))), (200., 203., 205.), -1)
        if name in ('skylight', 'clear_strip'):
            colour = colour * .4 + cv2.resize(source, (m, n)).astype(np.float32) * .6
            cv2.line(colour, (x0, y1), (x1, y0), (220., 220., 215.), 2)
    elif name in ('dish', 'antenna', 'pots', 'clothes'):
        alpha[:] = 0
        colour[:] = c
        if name == 'dish':
            cv2.ellipse(alpha, (m // 2, n // 2), (max(2,w // 2), max(2,h // 2)), 0, 0, 360, 255, -1)
            colour[:] = (185, 188, 190)
            cv2.line(colour, (m//2,n//2), (m-4,n//2), (85.,90.,95.), 3)
        elif name == 'pots':
            for dx,dy in ((-1,-1),(1,-1),(-1,1),(1,1)):
                p=(m//2+dx*w//4,n//2+dy*h//4); radius=max(2,min(w,h)//5)
                cv2.circle(alpha,p,radius,255,-1); cv2.circle(colour,p,radius,(55.,85.,45.),-1)
        else:
            cv2.line(alpha,(m//2,4),(m//2,n-5),255,max(3,w//14))
            for y in range(5,n-4,max(4,h//4)):
                cv2.line(alpha,(4,y),(m-5,y),255,max(2,h//20))
            colour[:] = (125,130,135) if name == 'antenna' else (170,150,135)
    elif name in ('ac', 'chimney', 'stairwell'):
        colour[:] = np.clip(c + (40 if name == 'ac' else 8), 5, 240)
        cv2.rectangle(colour, (x0, y0), (x1, y1), tuple((c * .55).tolist()), max(1, w // 15))
        if name == 'ac':
            centre, radius = (m // 2, n // 2), max(2, min(w, h) // 3)
            cv2.circle(colour, centre, radius, (85., 88., 90.), 2)
            for a in range(0, 360, 45):
                q = (int(centre[0] + radius * math.cos(math.radians(a))), int(centre[1] + radius * math.sin(math.radians(a))))
                cv2.line(colour, centre, q, (100., 105., 110.), 1)
        elif name == 'stairwell':
            colour = colour * .64 + cv2.resize(source, (m, n)).astype(np.float32) * .36
    else:
        colour = cv2.resize(source, (m, n)).astype(np.float32)
        if name == 'puddle':
            colour = colour * rng.uniform(.5, .8) + np.array([12, 5, 0])
            alpha[:] = 0
            cv2.ellipse(alpha, (m // 2, n // 2), (max(1, w // 2), max(1, h // 2)), float(rng.uniform(-15, 15)), 0, 360, 210, -1)
        elif name == 'stain':
            colour *= rng.uniform(.65, .85)
        elif name == 'repair':
            colour = colour * rng.uniform(.7, 1.15) + rng.uniform(-20, 20, 3)
        elif name == 'rust':
            colour = colour * .65 + np.array([4, 23, 48])
        elif name == 'tree_shadow':
            alpha[:] = 0
            for _ in range(12):
                cv2.circle(alpha,(int(rng.integers(4,m-4)),int(rng.integers(4,n-4))),max(2,min(w,h)//4),150,-1)
            colour *= .48
        elif name in ('ribs','parapet_corner'):
            alpha[:] = 0
            for x in (range(4,m-4,max(4,w//6)) if name=='ribs' else (4,m-6)):
                cv2.line(alpha,(x,4),(x,n-5),190,2)
            if name=='parapet_corner':
                cv2.line(alpha,(4,4),(m-5,4),190,2)
            colour *= .7
    # Reflective material stays brighter than the roof but shares its local exposure and cast.
    if name in ('steel_upright', 'steel_lying', 'plastic', 'vent', 'panel', 'heater'):
        exposure = np.clip(.34 + ambient.mean() / 195, .48, 1.1)
        colour *= exposure * rng.uniform(.84, 1.06)
        colour += (ambient - ambient.mean()) * .22
    colour += rng.normal(0, rng.uniform(1, 4), colour.shape)
    target = (max(3, int(round(m / 4))), max(3, int(round(n / 4))))
    colour = cv2.resize(np.clip(colour, 0, 255).astype(np.uint8), target, interpolation=cv2.INTER_AREA)
    alpha = cv2.resize(alpha, target, interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    alpha = cv2.GaussianBlur(alpha, (0, 0), .45)
    alpha[alpha < .035] = 0
    return colour, alpha


def _sun(image, roof, rng):
    """Look for dark ground along outward-facing eaves, after any turn or mirror."""
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    distance = cv2.distanceTransform((~roof).astype(np.uint8), cv2.DIST_L2, 3)
    band = (distance >= 2) & (distance <= 10)
    v = np.zeros(2)
    if band.sum() > 100:
        dark = np.mean(grey[band]) - grey[band]
        v = [np.mean(cv2.Sobel(distance, cv2.CV_32F, i, 1 - i, scale=.125)[band] * dark) for i in (1, 0)]
    a = math.atan2(v[1], v[0]) if np.linalg.norm(v) > 3 else float(rng.uniform(-math.pi, math.pi))
    return np.array([math.cos(a), math.sin(a)]), float(rng.uniform(math.radians(30), math.radians(65)))


def paste(image, flags, known, slope, plane, rng, gsd, *, sun=None, names=None, max_objects=None, max_planes=8):
    """Return independent arrays. Shadows are clipped at the roof and never become objects."""
    if not np.isfinite(gsd) or gsd <= 0:
        raise ValueError('gsd must be positive')
    image, flags, known = image.copy(), flags.copy(), known.copy()
    roof = (plane > 0) & ((flags & bit(ROOF)) != 0)
    if not roof.any():
        return image, flags, known
    sun, altitude = _sun(image, roof, rng) if sun is None else sun
    sun = np.asarray(sun, float)
    blocked = cv2.dilate(((flags & bit(OBJECT)) != 0).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    # A single erosion across plane boundaries avoids a full-image transform per tiny face.
    names, kernel = list(CATALOGUE) if names is None else list(names), np.ones((7, 7), np.uint8)
    ids = plane.astype(np.float32)
    free = roof & ~blocked & (cv2.erode(ids, kernel) == cv2.dilate(ids, kernel))
    planes, sizes = np.unique(plane[free], return_counts=True)
    if len(planes) > max_planes:
        planes = rng.choice(planes, max_planes, replace=False, p=sizes / sizes.sum())
    for pid in planes:
        region = (plane == pid) & roof
        ys, xs = np.nonzero(region & free)
        count = int(rng.integers(1, min(30, max(2, int(len(xs) * gsd * gsd / 20))) + 1))
        if max_objects is not None:
            count = min(count, max_objects)
        med = np.median(slope[ys, xs], axis=0)
        wall_angle = math.radians(cv2.minAreaRect(np.column_stack((xs, ys)).astype(np.float32))[-1])
        angle = math.atan2(float(med[1]), float(med[0])) if np.linalg.norm(med) > .05 else wall_angle
        previous, name = None, None
        for j in range(count):
            repeated = previous is not None and name in ('panel', 'ac', 'steel_upright', 'steel_lying', 'plastic') and rng.random() < .7
            if not repeated:
                name = names[int(rng.integers(len(names)))]
            spec = sample_spec(name, rng)
            radius = int(math.ceil(math.hypot(spec['width_m'], spec['depth_m']) / gsd / 2 + 4))
            size = 2 * radius + 1
            rot = cv2.getRotationMatrix2D((radius, radius), -math.degrees(angle), 1)
            canvas = None
            for attempt in range(12):
                if repeated and attempt == 0:
                    cx, cy = previous + np.array([math.cos(angle), math.sin(angle)]) * (spec['width_m'] + .35) / gsd
                else:
                    idx = int(rng.integers(len(xs))); cx, cy = float(xs[idx]), float(ys[idx])
                x0, y0, x1, y1 = int(cx) - radius, int(cy) - radius, int(cx) + radius + 1, int(cy) + radius + 1
                if x0 < 0 or y0 < 0 or x1 > image.shape[1] or y1 > image.shape[0]:
                    continue
                if canvas is None:
                    source = image[y0:y1, x0:x1]
                    local = source[region[y0:y1, x0:x1]]
                    if not len(local):
                        continue
                    ambient = np.median(local, axis=0)
                    sprite, alpha = _sprite(spec, (spec['width_m'] / gsd, spec['depth_m'] / gsd / math.sqrt(1 + float(med @ med))), rng, ambient, source, rot[:, :2].T @ sun)
                    sh, sw = alpha.shape
                    turn = rot.copy()
                    turn[:, 2] += turn[:, :2] @ np.array([radius - (sw - 1) / 2, radius - (sh - 1) / 2])
                    # Premultiply so rotated edges sample no black padding.
                    canvas = cv2.warpAffine(sprite * alpha[..., None], turn, (size, size))
                    mask = cv2.warpAffine(alpha, turn, (size, size))
                    support = mask >= .035
                    mask[~support] = 0; canvas[~support] = 0
                support &= region[y0:y1, x0:x1]
                mask *= region[y0:y1, x0:x1]; canvas *= region[y0:y1, x0:x1,None]
                if not support.any() or blocked[y0:y1, x0:x1][support].any():
                    continue
                if spec['height_m'] > 0:
                    shift = sun * spec['height_m'] / math.tan(altitude) / gsd
                    l, t0 = max(0, x0 + math.floor(min(0, shift[0]))), max(0, y0 + math.floor(min(0, shift[1])))
                    r, b = min(image.shape[1], x1 + math.ceil(max(0, shift[0]))), min(image.shape[0], y1 + math.ceil(max(0, shift[1])))
                    shadow = np.zeros((b - t0, r - l), np.float32)
                    for t in np.linspace(0, 1, max(2, int(np.linalg.norm(shift)) + 1)):
                        mat = np.array([[1., 0, x0 - l + shift[0] * t], [0, 1., y0 - t0 + shift[1] * t]])
                        np.maximum(shadow, cv2.warpAffine(mask, mat, (r - l, b - t0)), out=shadow)
                    shadow *= region[t0:b, l:r] & ~blocked[t0:b, l:r]
                    image[t0:b, l:r] = np.rint(image[t0:b, l:r] * (1 - shadow[..., None] * .38))
                dst = image[y0:y1, x0:x1]
                dst[:] = np.clip(dst * (1 - mask[..., None]) + canvas, 0, 255).astype(np.uint8)
                f, k = flags[y0:y1, x0:x1], known[y0:y1, x0:x1]
                f[support] &= np.uint16(65535 ^ OBJECT_BITS)
                k[support] |= np.uint16(OBJECT_BITS)
                if spec['channel'] is not None:
                    f[support] |= np.uint16(bit(OBJECT) | bit(spec['channel']))
                    rim = support & ~cv2.erode(support.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
                    f[rim] |= np.uint16(bit(RIM))
                    blocked[y0:y1, x0:x1] |= support
                previous = np.array([cx, cy])
                break
    return image, flags, known


def contact_sheet(folder, path, seed=6107):
    """Forty-eight different crops with context, resampled to satellite sharpness."""
    from ml.roofdetail.labels import make
    areas = sorted(a for a in Path(folder).iterdir() if (a / 'area.json').is_file())
    if not areas:
        raise ValueError('No areas for contact sheet')
    rng, tiles = np.random.default_rng(seed), []
    for i, area in enumerate(areas[:24]):
        data = make(area)
        inputs = None
        ys, xs = np.nonzero(data['plane'][::4, ::4])
        for _ in range(240):
            if len(tiles) >= math.ceil(24 * (i + 1) / min(24, len(areas))) or not len(xs):
                break
            j = rng.integers(len(xs))
            x, y = [int(np.clip(c * 4 - 144, 0, n - 288)) for c, n in zip((xs[j], ys[j]), data['plane'].shape[::-1])]
            inputs = [data[k][y:y + 288, x:x + 288] for k in ('image', 'flags', 'known', 'slope', 'plane')]
            im, flags, _ = paste(*inputs, rng, GSD)
            yy, xx = np.nonzero((flags ^ inputs[1]) & bit(OBJECT))
            if not len(xx):
                continue
            j = rng.integers(len(xx)); x, y = np.clip([xx[j] - 80, yy[j] - 80], 0, 128)
            side = round(160 * GSD / rng.uniform(.2, .3))
            small = cv2.resize(im[y:y + 160, x:x + 160], (side, side), interpolation=cv2.INTER_AREA)
            tiles.append(cv2.resize(small, (160, 160), interpolation=cv2.INTER_CUBIC))
        del inputs, data
    from ml.roofdetail.streets import scene
    for _ in range(24):
        data = scene(rng)
        im = data['image']
        yy,xx=np.nonzero(data['flags'] & bit(OBJECT))
        j=int(rng.integers(len(xx))) if len(xx) else 0
        x,y=np.clip([xx[j]-80,yy[j]-80],0,len(im)-160) if len(xx) else (112,112)
        tiles.append(im[y:y+160,x:x+160].copy())
    path = Path(path); path.parent.mkdir(exist_ok=True, parents=True)
    if len(tiles) != 48 or not cv2.imwrite(str(path), np.vstack([np.hstack(tiles[j:j+8]) for j in range(0, 48, 8)]), [cv2.IMWRITE_JPEG_QUALITY, 80]):
        raise RuntimeError('Could not save all 48 pasted crops')
    print(f'{path}: 48 synthetic crops (24 pasted Netherlands, 24 drawn streets); not real-roof accuracy in Vietnam.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder'); parser.add_argument('path')
    args = parser.parse_args()
    cv2.setNumThreads(1)
    contact_sheet(args.folder, args.path)
