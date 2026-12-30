"""Metric, supersampled roof objects; synthetic labels are never real-roof accuracy."""
import math

import cv2
import numpy as np

from ml.roofdetail.spec import OBJECT, RIM, TANK, SOLAR_PANEL, SKYLIGHT, STRUCTURE, EQUIPMENT, OBJECT_BITS, bit

# Dimensions are metres, not pixels. Appearance ranges deliberately overlap the roof.
CATALOGUE = {
    'steel_upright': (TANK, (.8, 1.6), (.8, 1.6), (1., 2.2)),
    'steel_lying': (TANK, (.8, 1.3), (1.2, 2.2), (.7, 1.4)),
    'plastic': (TANK, (.8, 1.6), (.8, 1.6), (.8, 2.)),
    'heater': (TANK, (1.8, 1.8), (1.2, 2.2), (.5, 1.4)),
    'ac': (EQUIPMENT, (.8, 1.), (.3, .9), (.5, .9)),
    'vent': (EQUIPMENT, (.3, .6), (.3, .6), (.4, 1.2)),
    'chimney': (EQUIPMENT, (.4, .9), (.4, .9), (.6, 1.8)),
    'skylight': (SKYLIGHT, (.6, 1.4), (.8, 2.), (.05, .15)),
    'clear_strip': (SKYLIGHT, (.6, 1.2), (2., 5.), (.03, .1)),
    'panel': (SOLAR_PANEL, (1.1, 1.1), (2.3, 2.3), (.08, .2)),
    'stairwell': (STRUCTURE, (2., 4.), (3., 6.), (2., 3.)),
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


def _sprite(spec, pixels, rng, ambient, source):
    """All foregrounds and negative controls pass through the same 4x rasterizer."""
    w, h = (max(3, int(round(v * 4))) for v in pixels)
    n, m = h + 8, w + 8
    colour = np.full((n, m, 3), ambient, np.float32)
    alpha = np.zeros((n, m), np.uint8)
    x0, y0, x1, y1 = 4, 4, w + 3, h + 3
    name = spec['name']
    cv2.rectangle(alpha, (x0, y0), (x1, y1), 255, -1)
    c = np.clip(np.asarray(ambient) + rng.uniform(-28, 28, 3), 15, 245)
    if name in ('steel_upright', 'steel_lying', 'plastic', 'vent'):
        alpha[:] = 0
        cv2.ellipse(alpha, ((m - 1) // 2, (n - 1) // 2), (max(1, w // 2), max(1, h // 2)), 0, 0, 360, 255, -1)
        base = np.array([175, 180, 182]) if name != 'plastic' else (np.array([170, 100, 35]) if rng.random() < .6 else np.array([215] * 3))
        xx = np.linspace(-1, 1, m)[None, :, None]
        colour[:] = np.clip(base + 52 * np.cos((xx + .3) * 2.2) + rng.normal(0, 4, (n, m, 1)), 15, 250)
        cv2.line(colour, (m // 3, 5), (m // 3, n - 6), (240., 242., 245.), max(1, w // 14))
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
    elif name in ('ac', 'chimney', 'stairwell'):
        colour[:] = np.clip(c + (40 if name == 'ac' else 8), 5, 240)
        cv2.rectangle(colour, (x0, y0), (x1, y1), tuple((c * .55).tolist()), max(1, w // 15))
        if name == 'ac':
            centre, radius = (m // 2, n // 2), max(2, min(w, h) // 3)
            cv2.circle(colour, centre, radius, (85., 88., 90.), 2)
            for a in range(0, 360, 45):
                q = (int(centre[0] + radius * math.cos(math.radians(a))), int(centre[1] + radius * math.sin(math.radians(a))))
                cv2.line(colour, centre, q, (100., 105., 110.), 1)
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
    colour += rng.normal(0, rng.uniform(1, 4), colour.shape)
    target = (max(3, int(round(m / 4))), max(3, int(round(n / 4))))
    colour = cv2.resize(np.clip(colour, 0, 255).astype(np.uint8), target, interpolation=cv2.INTER_AREA)
    alpha = cv2.resize(alpha, target, interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    alpha = cv2.GaussianBlur(alpha, (0, 0), .45)
    alpha[alpha < .035] = 0
    return colour, alpha


def _sun(image, roof, rng):
    """A dark-side gradient is useful only when it has a clear common direction."""
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    dark = (grey < np.percentile(grey[roof], 15)) & roof
    dx = cv2.Sobel(grey, cv2.CV_32F, 1, 0)[dark]
    dy = cv2.Sobel(grey, cv2.CV_32F, 0, 1)[dark]
    v = np.array([np.mean(dx) if len(dx) else 0, np.mean(dy) if len(dy) else 0])
    a = math.atan2(-v[1], -v[0]) if np.linalg.norm(v) > 12 else float(rng.uniform(-math.pi, math.pi))
    return np.array([math.cos(a), math.sin(a)]), float(rng.uniform(math.radians(30), math.radians(65)))


def paste(image, flags, known, slope, plane, rng, gsd):
    """Return independent arrays. Shadows are clipped at the roof and never become objects."""
    if not np.isfinite(gsd) or gsd <= 0:
        raise ValueError('gsd must be positive')
    image, flags, known = image.copy(), flags.copy(), known.copy()
    roof = (plane > 0) & ((flags & bit(0)) != 0)
    if not roof.any():
        return image, flags, known
    sun, altitude = _sun(image, roof, rng)
    blocked = cv2.dilate(((flags & bit(OBJECT)) != 0).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    names = list(CATALOGUE)
    for pid in np.unique(plane[roof]):
        region = (plane == pid) & roof
        inside = cv2.distanceTransform(region.astype(np.uint8), cv2.DIST_L2, 5)
        ys, xs = np.nonzero(inside > 3)
        if not len(xs):
            continue
        count = int(rng.integers(1, min(12, max(2, int(region.sum() * gsd * gsd / 9))) + 1))
        med = np.median(slope[region], axis=0)
        wall_angle = math.radians(cv2.minAreaRect(np.column_stack((xs, ys)).astype(np.float32))[-1])
        angle = math.atan2(float(med[1]), float(med[0])) if np.linalg.norm(med) > .05 else wall_angle
        previous, name = None, None
        for j in range(count):
            repeated = previous is not None and name in ('panel', 'ac') and rng.random() < .7
            if not repeated:
                name = names[int(rng.integers(len(names)))]
            spec = sample_spec(name, rng)
            for attempt in range(35):
                if repeated and attempt == 0:
                    cx, cy = previous + np.array([math.cos(angle), math.sin(angle)]) * (spec['width_m'] + .35) / gsd
                else:
                    idx = int(rng.integers(len(xs))); cx, cy = float(xs[idx]), float(ys[idx])
                radius = int(math.ceil(math.hypot(spec['width_m'], spec['depth_m']) / gsd / 2 + 4))
                x0, y0, x1, y1 = int(cx) - radius, int(cy) - radius, int(cx) + radius + 1, int(cy) + radius + 1
                if x0 < 0 or y0 < 0 or x1 > image.shape[1] or y1 > image.shape[0]:
                    continue
                source = image[y0:y1, x0:x1]
                ambient = np.median(source.reshape(-1, 3), axis=0)
                sprite, alpha = _sprite(spec, (spec['width_m'] / gsd, spec['depth_m'] / gsd), rng, ambient, source)
                size = 2 * radius + 1
                canvas, mask = np.zeros((size, size, 3), np.uint8), np.zeros((size, size), np.float32)
                sh, sw = alpha.shape
                sy, sx = (size - sh) // 2, (size - sw) // 2
                if sx < 0 or sy < 0:
                    continue
                canvas[sy:sy + sh, sx:sx + sw], mask[sy:sy + sh, sx:sx + sw] = sprite, alpha
                rot = cv2.getRotationMatrix2D((radius, radius), -math.degrees(angle), 1)
                canvas = cv2.warpAffine(canvas, rot, (size, size))
                mask = cv2.warpAffine(mask, rot, (size, size)); mask[mask < .035] = 0
                support = mask > 0
                if not support.any() or not region[y0:y1, x0:x1][support].all() or blocked[y0:y1, x0:x1][support].any():
                    continue
                if spec['height_m'] > 0:
                    shift = sun * spec['height_m'] / math.tan(altitude) / gsd
                    shadow = np.zeros(roof.shape, np.float32)
                    for t in np.linspace(0, 1, max(2, int(np.linalg.norm(shift)) + 1)):
                        mat = np.array([[1., 0, x0 + shift[0] * t], [0, 1., y0 + shift[1] * t]])
                        shadow = np.maximum(shadow, cv2.warpAffine(mask, mat, (image.shape[1], image.shape[0])))
                    shadow *= roof & ~blocked
                    image = np.clip(image.astype(np.float32) * (1 - shadow[..., None] * .38), 0, 255).astype(np.uint8)
                dst = image[y0:y1, x0:x1]
                dst[:] = np.clip(dst.astype(np.float32) * (1 - mask[..., None]) + canvas.astype(np.float32) * mask[..., None], 0, 255).astype(np.uint8)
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
