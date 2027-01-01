"""Train 0.15 m RoofDetail maps; no download unless --download-weights is explicit."""
import argparse
import copy
import gc
import json
import math
import re
import sys
import tempfile
import time
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from torch import nn
from torch.utils.data import DataLoader, Dataset

from ml.roofdetail.spec import (SIZE, GSD, N_CHANNELS, CHANNELS, LOGITS, KINDS, ROOF, FOLD, STEP, RIM,
                                OBJECT, OBJECT_BITS, SLOPE_X, SLOPE_Y, bit)
from ml.roofdetail.objects import paste


class Block(nn.Sequential):
    def __init__(self, a, b):
        super().__init__(nn.Conv2d(a, a, 3, padding=1, groups=a, bias=False), nn.Conv2d(a, b, 1, bias=False), nn.BatchNorm2d(b), nn.ReLU(),
                         nn.Conv2d(b, b, 3, padding=1, groups=b, bias=False), nn.Conv2d(b, b, 1, bias=False), nn.BatchNorm2d(b), nn.ReLU())


class RoofNet(nn.Module):
    """MobileNetV3-Large U-Net, fixed RGB 0..255 input and raw 12-map output."""
    def __init__(self, pretrained=True, download=False):
        super().__init__()
        from torchvision.models import mobilenet_v3_large, MobileNet_V3_Large_Weights
        weights = MobileNet_V3_Large_Weights.IMAGENET1K_V2
        backbone = mobilenet_v3_large(weights=weights if pretrained and download else None)
        cached = Path(torch.hub.get_dir()) / 'checkpoints' / weights.url.rsplit('/', 1)[-1]
        self.pretrained = bool(pretrained and (download or cached.is_file()))
        if pretrained and not download and cached.is_file():
            backbone.load_state_dict(torch.load(cached, map_location='cpu', weights_only=True))
        f = backbone.features
        self.stages = nn.ModuleList([f[0:2], f[2:4], f[4:7], f[7:13], f[13:16]])
        enc, dec, c = [16, 24, 40, 112, 160], [64, 48, 32, 24], 160
        self.up = nn.ModuleList()
        for skip, out in zip(enc[-2::-1], dec):
            self.up.append(Block(c + skip, out)); c = out
        self.head = nn.Sequential(nn.Conv2d(c, 24, 3, padding=1), nn.ReLU(), nn.Conv2d(24, N_CHANNELS, 1))
        self.register_buffer('mean', torch.tensor([.485, .456, .406]).view(1, 3, 1, 1) * 255)
        self.register_buffer('std', torch.tensor([.229, .224, .225]).view(1, 3, 1, 1) * 255)

    def forward(self, rgb):
        x, skips = (rgb - self.mean) / self.std, []
        for stage in self.stages:
            x = stage(x); skips.append(x)
        x = skips.pop()
        for block in self.up:
            skip = skips.pop()
            x = block(torch.cat((F.interpolate(x, size=skip.shape[-2:], mode='bilinear', align_corners=False), skip), 1))
        return F.interpolate(self.head(x), size=rgb.shape[-2:], mode='bilinear', align_corners=False)


def pack(image, flags, known, slope):
    batch = tuple(torch.from_numpy(a[None]) for a in (image, flags, known, slope))
    return tuple(a[0] for a in unpack(batch, 'cpu'))


def unpack(batch, device):
    # Only compact flags cross worker shared memory. Expand the maps on the target device.
    image, flags, known, slope = (a.to(device, non_blocking=True) for a in batch)
    shifts = torch.arange(N_CHANNELS, device=device, dtype=torch.int32).view(1, -1, 1, 1)
    t, w = (((a.int()[:, None] >> shifts) & 1).float() for a in (flags, known))
    t[:, SLOPE_X:SLOPE_Y + 1] = slope.permute(0, 3, 1, 2)
    w[:, KINDS[0]:] *= w[:, OBJECT:OBJECT + 1] * t[:, OBJECT:OBJECT + 1]
    return image.permute(0, 3, 1, 2).flip(1).float(), t, w


THIN = (FOLD, STEP, RIM)
POS_WEIGHT = {ROOF: 1., FOLD: 6., STEP: 8., OBJECT: 5., RIM: 6., **{c: 3. for c in KINDS}}


def loss_of(out, target, known):
    """Unknown pixels have exactly zero influence, including the thin-edge tolerance."""
    target = target.masked_fill(known == 0, 0.)
    total = 0.
    for c in LOGITS:
        o, y, m = out[:, c:c + 1], target[:, c:c + 1], known[:, c:c + 1]
        p = o.sigmoid() * m
        # Symmetric tolerances reward a shifted line without rewarding thick predictions.
        near = F.max_pool2d(y, 3, 1, 1) if c in THIN else y
        best = F.max_pool2d(o.masked_fill(m == 0, -1e4), 3, 1, 1) if c in THIN else o
        neg = (F.softplus(o) * (1 - near) * m).sum()
        pos = (F.softplus(-best) * y).sum()
        hit = torch.minimum((p * near).sum(), (best.sigmoid() * y).sum())
        dice = 1 - (2 * hit + 1) / (p.sum() + y.sum() + 1)
        total = total + 1.25 * (neg + POS_WEIGHT[c] * pos) / (m.sum() + 1000) + dice
    m = known[:, SLOPE_X:SLOPE_Y + 1]
    err = F.smooth_l1_loss(out[:, SLOPE_X:SLOPE_Y + 1], target[:, SLOPE_X:SLOPE_Y + 1], beta=.15, reduction='none')
    return total / len(LOGITS) + 3 * (err * m).sum() / (m.sum() + 1000)


def degrade(image, rng, synthetic_validation=False):
    image = image.copy()
    # A sharp share is retained for drone imagery; the rest spans Vietnam's actual pixel quality.
    if rng.random() < .8:
        resolution = rng.uniform(.23, .42) if synthetic_validation else rng.uniform(.2, .45)
        ratio = GSD / resolution
        kernels = [cv2.INTER_AREA, cv2.INTER_LINEAR, cv2.INTER_CUBIC]
        small = cv2.resize(image, None, fx=ratio, fy=ratio, interpolation=kernels[int(rng.integers(3))])
        image = cv2.resize(small, (image.shape[1], image.shape[0]), interpolation=kernels[int(rng.integers(3))])
    image = image.astype(np.float32)
    image = (image - 128) * rng.uniform(.65, 1.65) + 128
    image *= rng.uniform(.8, 1.2, 3)
    haze = rng.uniform(0, .25)
    image *= 1 - haze
    image += rng.uniform(195, 255, 3) * haze
    if rng.random() < .25:
        image += np.maximum(image - 150, 0) * rng.uniform(.3, 1.2)
    image = np.clip(image, 0, 255).astype(np.uint8)
    if rng.random() < .7:
        image = cv2.imdecode(cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, int(rng.integers(35, 91))])[1], cv2.IMREAD_COLOR)
    return image


def augment(data, rng, size=SIZE, training=True):
    """Crop locally before affine resampling so a whole survey area never doubles in memory."""
    h, w = data['flags'].shape
    angle, scale, mirror = (float(rng.uniform(-180, 180)), float(rng.uniform(.8, 1.3)), bool(rng.integers(2))) if training else (0., 1., False)
    radius = int(math.ceil(size / scale * .72)) + 2
    # Probe small windows, not every page of the memory map for each sample.
    for _ in range(12):
        cx, cy = [int(rng.integers(min(radius, n // 2), max(n - radius, n // 2) + 1)) for n in (w, h)]
        sample = np.s_[max(0, cy-100):cy+100:6, max(0, cx-100):cx+100:6]
        if ((data['flags'][sample] & data['known'][sample] & bit(ROOF)) != 0).mean() > .1:
            break
    x0, y0, x1, y1 = max(0, cx - radius), max(0, cy - radius), min(w, cx + radius), min(h, cy + radius)
    mat = cv2.getRotationMatrix2D((float(cx - x0), float(cy - y0)), angle, scale)
    mat[:, 2] += size / 2 - np.array((cx - x0, cy - y0))
    crop = {}
    for k in ('image', 'flags', 'known', 'slope', 'plane'):
        src = np.asarray(data[k][y0:y1, x0:x1])
        if src.dtype in (np.float16, np.int32):
            src = src.astype(np.float32)
        crop[k] = cv2.warpAffine(src, mat, (size, size), flags=cv2.INTER_LINEAR if k == 'image' else cv2.INTER_NEAREST,
                                 borderMode=cv2.BORDER_REFLECT_101 if k == 'image' else cv2.BORDER_CONSTANT)
        if k in ('flags', 'known'):
            crop[k] = crop[k].astype(np.uint16)
        if k == 'plane':
            crop[k] = crop[k].astype(np.int32)
    rotation = (mat[:, :2] / scale).astype(np.float32)
    crop['slope'] = crop['slope'] @ rotation.T
    if mirror:
        crop = {k: v[:, ::-1].copy() for k, v in crop.items()}
        crop['slope'][..., 0] *= -1
    return crop, GSD / scale


def city(area):
    area = Path(area)
    metadata = json.loads((area / 'area.json').read_text(encoding='utf-8')) if (area / 'area.json').is_file() else {}
    name = metadata.get('city') or metadata.get('name') or area.name
    name = re.sub(r'[-_]\d+$', '', str(name).strip().casefold())
    return re.sub(r'[-_](?:nieuw[-_])?(?:north|south|east|west|noord|zuid|oost|centrum|[nzeswo])$', '', name)


def split_areas(train_root, held_roots=()):
    train_root = Path(train_root)
    areas = sorted(p for p in train_root.iterdir() if p.is_dir() and ((p / 'area.json').is_file() or (p / 'flags.npy').is_file()))
    held = []
    for folder in held_roots:
        folder = Path(folder)
        if folder.is_dir():
            held += sorted(p for p in folder.iterdir() if p.is_dir() and ((p / 'area.json').is_file() or (p / 'flags.npy').is_file()))
    overlap = {city(p) for p in areas} & {city(p) for p in held}
    if overlap:
        raise ValueError('Training cities also occur in dev/test: ' + ', '.join(sorted(overlap)))
    if not areas:
        raise ValueError('No labelled training areas')
    return areas, held


LABELS = ('image', 'flags', 'known', 'slope', 'plane')
PHOTOS = ('Actueel_orthoHR.jpg', '2023_orthoHR.jpg')


def prepare_photos(areas, cache, smoke):
    """Use prepared Kaggle maps directly. Locally build missing maps outside read-only lab/."""
    photos = []
    for area in (areas[:1] if smoke else areas):
        for photo in (PHOTOS[:1] if smoke else PHOTOS):
            path = area / ('.labels_' + Path(photo).stem)
            if not path.is_dir() and photo == PHOTOS[0] and (area / 'flags.npy').is_file():
                path = area
            if not all((path / f'{k}.npy').is_file() for k in LABELS):
                if not (area / photo).is_file() and photo == PHOTOS[1]:
                    continue
                from ml.roofdetail.labels import make
                path = cache / area.name / Path(photo).stem
                path.mkdir(parents=True, exist_ok=True)
                data = make(area, photo)
                for key in LABELS:
                    np.save(path / (key + '.npy'), data[key])
                del data
                gc.collect()
            photos.append((area.name + '/' + photo, path))
    return photos


def street_bank(folder, count, seed, workers):
    """Drawing a scene costs more than reading one, so draw them all once before training."""
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    from ml.roofdetail.streets import row_of
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    arrays = {}
    with ProcessPoolExecutor(workers, multiprocessing.get_context('spawn')) as pool:
        for i, row in enumerate(pool.map(row_of, range(seed, seed + count), chunksize=8)):
            for k, v in row.items():
                if k not in arrays:
                    arrays[k] = np.lib.format.open_memmap(folder / f'{k}.npy', 'w+', v.dtype, (count, *v.shape))
                arrays[k][i] = v
    for v in arrays.values():
        v.flush()
    return folder


def turned(crop, rng):
    """One of the eight exact symmetries; the slope vector (x right, y down) turns along."""
    k, mirror = int(rng.integers(4)), bool(rng.integers(2))
    crop = {name: np.rot90(v, k) for name, v in crop.items()}
    x, y = crop['slope'][..., 0], crop['slope'][..., 1]
    x, y = [(x, y), (y, -x), (-x, -y), (-y, x)][k]
    if mirror:
        crop, x, y = {name: v[:, ::-1] for name, v in crop.items()}, -x[:, ::-1], y[:, ::-1]
    crop['slope'] = np.stack((x, y), -1)
    return {name: np.ascontiguousarray(v) for name, v in crop.items()}


BANK = ('image', 'flags', 'known', 'slope')


class Crops(Dataset):
    """No materialized crop bank. Validation uses matching sites on both passes."""
    def __init__(self, photos, count, seed, mode='train', streets=.35, bank=None):
        self.photos, self.count, self.seed, self.mode = photos, count, seed, mode
        self.streets, self.bank, self.scenes = streets, bank, None
        self.path = self.data = None

    def __len__(self):
        return self.count

    def __getitem__(self, i):
        train = self.mode in ('train', 'smoke')
        seed = int(torch.randint(2**31, ()).item()) if self.mode == 'train' else self.seed + i
        rng = np.random.default_rng(seed)
        if self.mode == 'streets' or (train and rng.random() < self.streets):
            if self.bank:
                if self.scenes is None:
                    self.scenes = {k: np.load(Path(self.bank) / f'{k}.npy', mmap_mode='r') for k in BANK}
                j = int(rng.integers(len(self.scenes['image']))) if train else i
                crop = {k: v[j] for k, v in self.scenes.items()}
                if train:
                    crop = turned(crop, rng)
            else:
                from ml.roofdetail.streets import scene
                crop = scene(rng)
            if train:
                crop['image'] = degrade(crop['image'], rng)
            return tuple(np.ascontiguousarray(crop[k]) for k in BANK)
        _, path = self.photos[int(rng.integers(len(self.photos))) if train else i % len(self.photos)]
        if self.path != path:
            self.data = {k: np.load(path / f'{k}.npy', mmap_mode='r') for k in LABELS}
            self.path = path
        crop, gsd = augment(self.data, rng, training=train)
        synthetic = self.mode == 'pasted_objects'
        if synthetic or (train and rng.random() < .7):
            original = (crop['flags'] & bit(OBJECT)) > 0
            # A poor photo alignment cannot justify placing a new object on this plane.
            crop['plane'][(crop['known'] & bit(ROOF)) == 0] = 0
            image, flags, known = paste(*(crop[k] for k in LABELS), rng, gsd)
            if synthetic:
                # Pasted-object scores exclude real positives but retain known empty roof.
                known[original] &= np.uint16(65535 ^ OBJECT_BITS)
                painted = (flags & bit(OBJECT) != 0) & ~original
                image[painted] = np.clip(image[painted] * rng.uniform(.72, .89, 3) + rng.uniform(9, 22, 3), 0, 255)
            crop.update(image=image, flags=flags, known=known)
        if train or synthetic:
            crop['image'] = degrade(crop['image'], rng, synthetic_validation=synthetic)
        return crop['image'], crop['flags'], crop['known'], crop['slope'].astype(np.float16)


def _instances(mask, rim):
    """Separate touching shapes by their interiors. Tiny all-rim shapes still count."""
    n, groups = cv2.connectedComponents(mask.astype(np.uint8), connectivity=4)
    if n == 1 or not (mask & rim).any():
        return groups
    core = mask & ~rim
    has_core = np.bincount(groups[core], minlength=n) > 0
    core |= mask & ~has_core[groups]
    _, nearest = cv2.distanceTransformWithLabels((~core).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_CCOMP)
    nearest[~mask] = 0
    return nearest


def object_counts(pred, truth, pred_rim, true_rim):
    """Rows by area, columns labelled / found (IoU >= .5) / false, one match each."""
    a, b = _instances(truth, true_rim), _instances(pred, pred_rim)
    sa, sb = np.bincount(a.ravel()), np.bincount(b.ravel())
    ia, ib = np.ones(len(sa), bool), np.ones(len(sb), bool)
    overlap = truth & pred
    if overlap.any():
        pair, inter = np.unique(a[overlap].astype(np.int64) * len(sb) + b[overlap], return_counts=True)
        x, y = np.divmod(pair, len(sb))
        iou = inter / (sa[x] + sb[y] - inter)
        for j in np.flatnonzero(iou >= .5):
            if ia[x[j]] and ib[y[j]]:
                ia[x[j]] = ib[y[j]] = False
    def sizes(counts):
        return np.histogram(counts[counts > 0] * GSD**2, bins=[0, 1, 4, np.inf])[0]
    return np.array([sizes(sa[1:]), sizes(sa[~ia]), sizes(sb[1:][ib[1:]])]).T


@torch.no_grad()
def evaluate(model, loader, device, mode, tiles):
    hit, union = np.zeros(N_CHANNELS), np.zeros(N_CHANNELS)
    pitch_sum = pitch_n = angle_sum = angle_n = pictures = area = 0
    objects = np.zeros((3, 3), dtype=np.int64)
    model.eval()
    for batch in loader:
        x, t, w = unpack(batch, device)
        with torch.autocast(device, enabled=device == 'cuda'):
            out = model(x).float()
        for image, o, y, m in zip(batch[0].numpy(), out.cpu().numpy(), t.cpu().numpy(), w.cpu().numpy() > 0):
            pictures += 1
            p, truth = (o > 0) & m, (y > .5) & m
            for c in LOGITS:
                if c in THIN:
                    dilate = lambda mask: cv2.dilate(mask.astype(np.uint8), np.ones((3, 3), np.uint8))
                    matched = min((p[c] & dilate(truth[c])).sum(), (truth[c] & dilate(p[c])).sum())
                else:
                    matched = (p[c] & truth[c]).sum()
                hit[c] += matched
                union[c] += p[c].sum() + truth[c].sum() - matched
            objects += object_counts(p[OBJECT], truth[OBJECT], p[RIM], truth[RIM])
            area += m[OBJECT].sum() * GSD**2
            valid = m[SLOPE_X] & m[SLOPE_Y]
            gx, gy = y[SLOPE_X:SLOPE_Y+1, valid]
            px, py = o[SLOPE_X:SLOPE_Y+1, valid]
            g, r = np.hypot(gx, gy), np.hypot(px, py)
            pitch_sum += np.abs(np.degrees(np.arctan(g) - np.arctan(r))).sum()
            pitch_n += len(g)
            steep = g > math.tan(math.radians(10))
            delta = np.degrees(np.arctan2(gy, gx) - np.arctan2(py, px))
            angle_sum += np.abs((delta[steep] + 180) % 360 - 180).sum()
            angle_n += steep.sum()
            if len(tiles) < 12:
                tile = image.copy()
                for c, colour in ((FOLD, (20, 220, 240)), (STEP, (40, 60, 240)), (OBJECT, (50, 240, 70))):
                    mask = o[c] > 0
                    tile[mask] = tile[mask] * .5 + np.array(colour) * .5
                tile = cv2.resize(tile, (192, 192))
                cv2.putText(tile, ('DRAWN / ' if mode == 'streets' else 'NL / ') + mode, (5, 15), cv2.FONT_HERSHEY_SIMPLEX, .36, (255, 255, 255), 1)
                tiles.append(tile)
    def ratio(a, b):
        return round(float(a / b), 5) if b else None
    return dict(iou={CHANNELS[c]: ratio(hit[c], union[c]) for c in LOGITS},
                pitch_mae_deg=ratio(pitch_sum, pitch_n), direction_mae_deg=ratio(angle_sum, angle_n),
                object_area_m2=round(float(area), 2), objects={
                    name: dict(labelled=int(n), found=int(found), false=int(false),
                               found_per_100m2=ratio(100 * found, area), false_per_100m2=ratio(100 * false, area))
                    for name, (n, found, false) in zip(('<1m2', '1-4m2', '>=4m2'), objects)},
                pictures=pictures, region='Drawn streets, synthetic only' if mode == 'streets' else 'Netherlands, not Vietnam', labels=mode)


def score(validation):
    real, synth = validation['real_labels'], validation['pasted_objects']
    total = sum(real['iou'][CHANNELS[c]] or 0 for c in (ROOF, FOLD, STEP, OBJECT, RIM))
    total += sum(synth['iou'][CHANNELS[c]] or 0 for c in (OBJECT, RIM))
    total += sum(synth['iou'][CHANNELS[c]] or 0 for c in KINDS) / len(KINDS)
    for key, scale in [('pitch_mae_deg', 90), ('direction_mae_deg', 180)]:
        total -= real[key] / scale if real[key] is not None else 1
    return total


def export(model, out):
    model = model.eval().cpu()
    sample = torch.from_numpy(np.random.default_rng(6107).uniform(0, 255, (1, 3, SIZE, SIZE)).astype(np.float32))
    path = Path(out) / 'roofdetail.onnx'
    torch.onnx.export(model, sample, str(path), input_names=['rgb'], output_names=['maps'], opset_version=13, dynamo=False)
    if path.stat().st_size > 14_000_000:
        raise RuntimeError('ONNX exceeds 14 MB')
    net = cv2.dnn.readNetFromONNX(str(path)); net.setInput(sample.numpy())
    actual = net.forward()
    with torch.no_grad():
        truth = model(sample).numpy()
    error = float(np.max(np.abs(actual - truth)))
    if actual.shape != (1, N_CHANNELS, SIZE, SIZE) or not np.isfinite(actual).all() or error > 1e-3:
        raise RuntimeError(f'cv2.dnn export mismatch: {error}')
    return dict(bytes=path.stat().st_size, max_abs_error=error, shape=list(actual.shape), opset=13)


@torch.no_grad()
def update_ema(ema, model, step):
    # Include learned running means and variances, and copy integer counters verbatim.
    rate = max(.005, 2 / (step + 1))
    for avg, current in zip(ema.state_dict().values(), model.state_dict().values()):
        if avg.is_floating_point():
            avg.lerp_(current, rate)
        else:
            avg.copy_(current)


def schedule(share):
    if share < .06:
        return .05 + .95 * share / .06
    return .01 + .495 * (1 + math.cos(math.pi * (min(share, 1.) - .06) / .94))


def preflight(batch=16):
    """One real step on random pictures, before hours of downloads. Falls back to PyTorch's own convolutions."""
    print(torch.__version__, torch.version.cuda, torch.backends.cudnn.version(), torch.cuda.get_device_name(0), flush=True)
    for fast in (True, False):
        torch.backends.cudnn.enabled = fast
        try:
            model, scaler = RoofNet(pretrained=False).cuda().train(), torch.amp.GradScaler()
            opt = torch.optim.AdamW(model.parameters(), lr=1e-4)
            target = torch.zeros(batch, N_CHANNELS, SIZE, SIZE, device='cuda')
            for _ in range(3):
                opt.zero_grad(set_to_none=True)
                with torch.autocast('cuda'):
                    pred = model(torch.rand(batch, 3, SIZE, SIZE, device='cuda') * 255)
                scaler.scale(loss_of(pred.float(), target, target + 1)).backward()
                scaler.step(opt); scaler.update()
            torch.cuda.synchronize()
            print('GPU preflight passed, cuDNN', fast, flush=True)
            return fast
        except RuntimeError as error:
            print('GPU preflight failed, cuDNN', fast, str(error)[:300], flush=True)
    raise RuntimeError('The GPU cannot run one training step')


def train(args, out, photos, dev, started, bank_folder=None):
    device = 'cuda' if torch.cuda.is_available() and not args.smoke else 'cpu'
    gpu = device == 'cuda'
    if gpu:
        torch.backends.cudnn.enabled = preflight(args.batch)
        torch.cuda.empty_cache()
    batch = 2 if args.smoke else args.batch
    workers = 0 if args.smoke else (args.workers if args.workers is not None else (4 if gpu else 0))
    steps = min(8, args.steps) if args.smoke else args.steps
    epochs = 1 if args.smoke else args.epochs
    validation_seed = args.seed + 1_000_003
    bank = None if args.smoke or not args.bank or not args.streets else street_bank(Path(bank_folder) / 'train', args.bank, args.seed + 7_000_000, max(1, workers))
    bank_dev = bank and street_bank(Path(bank_folder) / 'dev', 256, validation_seed, max(1, workers))
    loader = DataLoader(Crops(photos, batch if args.smoke else steps * batch, args.seed, 'smoke' if args.smoke else 'train', args.streets, bank),
                        batch_size=batch, num_workers=workers, persistent_workers=workers > 0, pin_memory=gpu,
                        prefetch_factor=1 if workers else None)
    checks = {mode: DataLoader(Crops(dev, (2 if args.smoke else 256) if mode == 'streets' else (2 if args.smoke else args.validation), validation_seed, mode, bank=bank_dev if mode == 'streets' else None),
                              batch_size=min(8, batch), num_workers=min(workers, 2), pin_memory=gpu)
              for mode in ('real_labels', 'pasted_objects', 'streets')}
    model = RoofNet(pretrained=not args.smoke, download=args.download_weights).to(device)
    if args.smoke:
        model.stages.requires_grad_(False)
    ema = copy.deepcopy(model).eval().requires_grad_(False)
    opt = torch.optim.AdamW([dict(params=model.stages.parameters()), dict(params=model.up.parameters()),
                             dict(params=model.head.parameters())], lr=args.lr, weight_decay=.001)
    scaler = torch.amp.GradScaler(enabled=gpu)
    checkpoint, best_file = out / 'last.pt', out / 'best.pt'
    log = dict(args=vars(args), seed=args.seed, validation_seed=validation_seed, batch=batch,
               train_areas=sorted({n.split('/')[0] for n, _ in photos}), photos=[n for n, _ in photos],
               validation_areas=sorted({n.split('/')[0] for n, _ in dev}), validation_photos=[n for n, _ in dev],
               pretrained=model.pretrained, steps=0, history=[], best_score=None,
               caveat='Dutch labels are not Vietnamese roof accuracy. Pasted-object scores are synthetic only.')
    if checkpoint.is_file():
        saved = torch.load(checkpoint, map_location='cpu', weights_only=True)
        if 'ema' not in saved or any(saved['log'][k] != log[k] for k in ('seed', 'photos', 'validation_photos')):
            raise ValueError('Resume needs the same trainer, photos and seed. Choose a new output folder.')
        old = saved['log']
        if old['best_score'] is not None and not best_file.is_file():
            raise ValueError('Missing best.pt for resume')
        model.load_state_dict(saved['model']); ema.load_state_dict(saved['ema'])
        opt.load_state_dict(saved['optimizer'])
        if gpu and saved['scaler']:
            scaler.load_state_dict(saved['scaler'])
        log.update({k: old[k] for k in ('history', 'steps', 'best_score', 'best_step', 'validation') if k in old})
        torch.manual_seed(args.seed + log['steps'])
        del saved
    # One GPU only: DataParallel with half precision crashed inside cuDNN on Kaggle's pair of T4s.
    net = model
    fixed = next(iter(loader)) if args.smoke else None
    begin = last_save = last_print = time.monotonic()
    seconds = min(85., args.minutes * 60) if args.smoke else args.minutes * 60
    initial = log['steps']
    waited = active = 0.
    print(f'{len(photos)} train and {len(dev)} dev photos, {device}, batch {batch}, {workers} workers. Netherlands, not Vietnam. Pasted objects are synthetic.', flush=True)

    def save():
        nonlocal last_save
        log['seconds'] = round(time.monotonic() - started, 2)
        torch.save(dict(model=model.state_dict(), ema=ema.state_dict(), optimizer=opt.state_dict(),
                        scaler=scaler.state_dict(), log=log), out / 'last.tmp')
        (out / 'last.tmp').replace(checkpoint)
        (out / 'log.tmp').write_text(json.dumps(log, indent=2, allow_nan=False), encoding='utf-8')
        (out / 'log.tmp').replace(out / 'log.json')
        last_save = time.monotonic()

    for epoch in range(1, epochs + 1):
        net.train()
        losses = []
        now = time.monotonic()
        stream = iter(loader) if not args.smoke else None
        for _ in range(steps):
            batch_data = fixed if args.smoke else next(stream)
            ready = time.monotonic()
            waited += ready - now
            share = max((ready - begin) / seconds, (log['steps'] - initial) / max(1, epochs * steps - 1))
            for group, factor in zip(opt.param_groups, (.25, 1., 1.)):
                group['lr'] = args.lr * factor * schedule(share)
            x, t, w = unpack(batch_data, device)
            opt.zero_grad(set_to_none=True)
            with torch.autocast(device, enabled=gpu):
                pred = net(x)
            loss = loss_of(pred.float(), t, w)
            scaler.scale(loss).backward(); scaler.unscale_(opt)
            nn.utils.clip_grad_norm_(model.parameters(), 5.)
            scaler.step(opt); scaler.update()
            value = loss.item()
            if not math.isfinite(value):
                raise RuntimeError('Nonfinite training loss')
            log['steps'] += 1
            losses.append(value)
            update_ema(ema, model, log['steps'])
            del x, t, w, pred, loss, batch_data
            current = time.monotonic()
            active += current - now
            count = log['steps'] - initial
            log.update(seconds_per_step=round(active / count, 4), data_wait_pct=round(100 * waited / active, 2),
                       last_loss=value, lr=opt.param_groups[-1]['lr'])
            if count == 1 or current - last_print >= 30:
                print(f"step {log['steps']}, loss {value:.5f}, {log['seconds_per_step']} s/step, data wait {log['data_wait_pct']}%", flush=True)
                last_print = current
            if current - last_save >= 600:
                save()
            now = time.monotonic()
            if now - begin >= seconds and (not args.smoke or count >= 2):
                break
        final = epoch == epochs or time.monotonic() - begin >= seconds
        record = dict(epoch=len(log['history']) + 1, step=log['steps'], first_loss=losses[0], last_loss=losses[-1],
                      loss=sum(losses) / len(losses), seconds_per_step=log['seconds_per_step'], data_wait_pct=log['data_wait_pct'])
        if record['epoch'] % 4 == 0 or final:
            validation, tiles = {}, []
            for mode, check in checks.items():
                examples = []
                validation[mode] = evaluate(ema, check, device, mode, examples)
                tiles.extend(examples[i % len(examples)] for i in range(12))
                if time.monotonic() - last_save >= 600:
                    save()
            rank = score(validation)
            record.update(score=rank, validation=validation)
            if log['best_score'] is None or rank > log['best_score']:
                log.update(best_score=rank, best_step=log['steps'], validation=validation)
                torch.save(ema.state_dict(), out / 'best.tmp')
                (out / 'best.tmp').replace(best_file)
                if not cv2.imwrite(str(out / 'validation.jpg'), np.vstack([np.hstack(tiles[j:j+6]) for j in range(0, len(tiles), 6)])):
                    raise RuntimeError('Validation sheet not saved')
            final |= time.monotonic() - begin >= seconds
        log['history'].append(record)
        print(json.dumps(record, allow_nan=False), flush=True)
        if 'score' in record or time.monotonic() - last_save >= 600:
            save()
        if final:
            break
    if args.smoke and (len(losses) < 2 or losses[-1] >= losses[0]):
        raise RuntimeError('Smoke loss did not fall')
    del opt, net, model, fixed, loader, stream, checks
    gc.collect()
    ema.load_state_dict(torch.load(best_file, map_location='cpu', weights_only=True))
    log['export'] = export(ema, out)
    log['seconds'] = round(time.monotonic() - started, 2)
    (out / 'log.tmp').write_text(json.dumps(log, indent=2, allow_nan=False), encoding='utf-8')
    (out / 'log.tmp').replace(out / 'log.json')
    print(json.dumps(dict(best_step=log['best_step'], export=log['export'], seconds=log['seconds'])), flush=True)
    for name in ('last.pt', 'best.pt', 'log.json', 'roofdetail.onnx', 'validation.jpg'):
        if not (out / name).is_file() or not (out / name).stat().st_size:
            raise RuntimeError('Required training output missing: ' + name)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('data'); ap.add_argument('out'); ap.add_argument('--minutes', type=float, default=240)
    ap.add_argument('--epochs', type=int, default=400); ap.add_argument('--steps', type=int, default=200)
    ap.add_argument('--batch', type=int, default=16); ap.add_argument('--workers', type=int)
    ap.add_argument('--validation', type=int, default=384, help='fixed dev crops per table')
    ap.add_argument('--streets', type=float, default=.35, help='share of drawn street training crops; synthetic validation never selects weights')
    ap.add_argument('--bank', type=int, default=4000, help='street scenes drawn once before training, 1.6 MB each; 0 draws every sample anew')
    ap.add_argument('--lr', type=float, default=.0015); ap.add_argument('--seed', type=int, default=6107)
    ap.add_argument('--smoke', action='store_true'); ap.add_argument('--download-weights', action='store_true')
    ap.add_argument('--dev'); ap.add_argument('--test'); ap.add_argument('--threads', type=int, default=2)
    args = ap.parse_args(argv)
    if not 0 <= args.streets <= 1:
        raise ValueError('--streets must be between zero and one')
    if min(args.steps, args.epochs, args.batch, args.validation, args.minutes, args.lr) <= 0 or (args.workers or 0) < 0:
        raise ValueError('Expected positive training sizes and nonnegative workers')
    torch.set_num_threads(max(1, args.threads)); cv2.setNumThreads(1)
    torch.manual_seed(args.seed)
    started = time.monotonic()
    root, out = Path(args.data), Path(args.out); out.mkdir(parents=True, exist_ok=True)
    dev_root = Path(args.dev or root.parent / 'dev')
    areas, held = split_areas(root, [dev_root, args.test or root.parent / 'test'])
    dev = [p for p in held if p.parent == dev_root]
    if not dev:
        raise ValueError('A disjoint dev area is required. Test cities are held out from model selection.')
    with tempfile.TemporaryDirectory(prefix='roofdetail-labels-', dir=out) as cache:
        train_photos = prepare_photos(areas, Path(cache), args.smoke)
        dev_photos = prepare_photos(dev, Path(cache), args.smoke)
        with tempfile.TemporaryDirectory(prefix='street-bank-') as bank:  # the output disk of Kaggle is small
            train(args, out, train_photos, dev_photos, started, bank)


if __name__ == '__main__':
    main()
