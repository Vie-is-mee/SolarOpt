"""Train 0.15 m RoofDetail maps; no download unless --download-weights is explicit."""
import argparse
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

from ml.roofdetail.spec import SIZE, GSD, N_CHANNELS, LOGITS, KINDS, FOLD, STEP, RIM, OBJECT, SLOPE_X, SLOPE_Y, bit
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
    t = np.stack([((flags >> c) & 1).astype(np.float32) for c in range(N_CHANNELS)])
    t[SLOPE_X:SLOPE_Y + 1] = slope.transpose(2, 0, 1)
    w = np.stack([((known >> c) & 1).astype(np.float32) for c in range(N_CHANNELS)])
    w[list(KINDS)] *= w[OBJECT:OBJECT + 1] * t[OBJECT:OBJECT + 1]
    return (torch.from_numpy(image[..., ::-1].transpose(2, 0, 1).astype(np.float32).copy()),
            torch.from_numpy(t.copy()), torch.from_numpy(w.copy()))


def loss_of(out, target, known):
    """Unknown pixels have exactly zero influence, including the thin-edge tolerance."""
    target = torch.where(known > 0, target, torch.zeros_like(target))
    total = out.sum() * 0
    for c in LOGITS:
        o, y, m = out[:, c:c + 1], target[:, c:c + 1], known[:, c:c + 1]
        if c in (FOLD, STEP, RIM):
            positive = F.max_pool2d(y * m, 3, 1, 1)
            p = F.max_pool2d(torch.sigmoid(o) * m, 3, 1, 1)
            neg = F.binary_cross_entropy_with_logits(o, torch.zeros_like(y), reduction='none') * (1 - positive) * m
            pos = -torch.log(p.clamp_min(1e-6)) * y * m
            total = total + (neg.sum() + 4 * pos.sum()) / m.sum().clamp_min(1)
        else:
            bce = F.binary_cross_entropy_with_logits(o, y, reduction='none')
            total = total + (bce * m * (1 + 2 * y)).sum() / m.sum().clamp_min(1)
    m = known[:, SLOPE_X:SLOPE_Y + 1]
    err = F.smooth_l1_loss(out[:, SLOPE_X:SLOPE_Y + 1], target[:, SLOPE_X:SLOPE_Y + 1], beta=.15, reduction='none')
    return total / len(LOGITS) + 3 * (err * m).sum() / m.sum().clamp_min(1)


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
    image = image * (1 - haze) + rng.uniform(195, 255, 3) * haze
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
    roof = np.argwhere(data['plane'][::8, ::8] > 0)
    if len(roof):
        cy, cx = roof[int(rng.integers(len(roof)))] * 8
    else:
        cx, cy = w // 2, h // 2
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
    rotation = mat[:, :2] / scale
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


def load_one(area, photo):
    names = ('image', 'flags', 'known', 'slope', 'plane')
    for folder in (Path(area) / ('.labels_' + Path(photo).stem), Path(area)):
        if all((folder / (k + '.npy')).is_file() for k in names):
            return {k: np.load(folder / (k + '.npy'), mmap_mode='r') for k in names}
    from ml.roofdetail.labels import make
    return make(area, photo)


@torch.no_grad()
def evaluate(model, crops, device):
    hit, union, pitch_sum, pitch_n = np.zeros(N_CHANNELS), np.zeros(N_CHANNELS), 0., 0
    model.eval()
    for crop in crops:
        x, t, w = pack(crop['image'], crop['flags'], crop['known'], crop['slope'])
        out = model(x[None].to(device)).cpu().numpy()[0]
        t, w = t.numpy(), w.numpy() > 0
        for c in LOGITS:
            p, y = (out[c] > 0) & w[c], (t[c] > .5) & w[c]
            hit[c] += (p & y).sum(); union[c] += (p | y).sum()
        m = w[SLOPE_X] & w[SLOPE_Y]
        err = abs(np.degrees(np.arctan(np.hypot(out[SLOPE_X], out[SLOPE_Y]))) - np.degrees(np.arctan(np.hypot(t[SLOPE_X], t[SLOPE_Y]))))
        pitch_sum += err[m].sum(); pitch_n += m.sum()
    return dict(iou={str(c): round(float(hit[c] / union[c]), 5) if union[c] else None for c in LOGITS},
                pitch_mae_deg=float(pitch_sum / pitch_n) if pitch_n else None, pictures=len(crops), region='Netherlands; not measured accuracy in Vietnam')


@torch.no_grad()
def contact_sheet(model, crops, path, device):
    model.eval(); tiles = []
    for i in range(24):
        half = len(crops) // 2
        crop = crops[i % half + (half if i >= 12 else 0)]
        x, _, _ = pack(crop['image'], crop['flags'], crop['known'], crop['slope'])
        pred = model(x[None].to(device)).cpu().numpy()[0]
        im = crop['image'].copy()
        for c, colour in ((FOLD, (20, 220, 240)), (STEP, (40, 60, 240)), (OBJECT, (50, 240, 70))):
            im[pred[c] > 0] = np.clip(im[pred[c] > 0] * .5 + np.array(colour) * .5, 0, 255).astype(np.uint8)
        im = cv2.resize(im, (192, 192))
        cv2.putText(im, 'NL / synthetic' if i >= 12 else 'NL / real labels', (5, 15), cv2.FONT_HERSHEY_SIMPLEX, .36, (255, 255, 255), 1)
        tiles.append(im)
    cv2.imwrite(str(path), np.concatenate([np.concatenate(tiles[y:y + 6], 1) for y in range(0, 24, 6)], 0))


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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('data'); ap.add_argument('out'); ap.add_argument('--minutes', type=float, default=240)
    ap.add_argument('--epochs', type=int, default=400); ap.add_argument('--steps', type=int, default=200)
    ap.add_argument('--lr', type=float, default=.0015); ap.add_argument('--seed', type=int, default=6107)
    ap.add_argument('--smoke', action='store_true'); ap.add_argument('--download-weights', action='store_true')
    ap.add_argument('--dev'); ap.add_argument('--test'); ap.add_argument('--threads', type=int, default=2)
    args = ap.parse_args(argv)
    torch.set_num_threads(max(1, args.threads)); cv2.setNumThreads(1)
    torch.manual_seed(args.seed); rng = np.random.default_rng(args.seed)
    root, out = Path(args.data), Path(args.out); out.mkdir(parents=True, exist_ok=True)
    train, held = split_areas(root, [args.dev or root.parent / 'dev', args.test or root.parent / 'test'])
    device = 'cuda' if torch.cuda.is_available() and not args.smoke else 'cpu'
    started = time.monotonic(); budget = min(args.minutes * 60, 85.) if args.smoke else args.minutes * 60
    if budget <= 0:
        raise ValueError('--minutes must be positive')
    # Label one area at a time, retain only small crops and release before creating the network.
    train_crops, real, synthetic, used_photos, validation_areas = [], [], [], [], []
    cache = tempfile.TemporaryDirectory(prefix='roofdetail-crops-', dir=out)
    photo_names = ('Actueel_orthoHR.jpg', '2023_orthoHR.jpg')
    for i, area in enumerate(train[:1] if args.smoke else train):
        for photo in photo_names:
            if photo == photo_names[1] and not (area / photo).is_file():
                continue
            source = load_one(area, photo)
            used_photos.append(area.name + '/' + photo)
            for _ in range(2 if args.smoke else 8):
                crop, effective_gsd = augment(source, rng)
                if rng.random() < .7:
                    crop['image'], crop['flags'], crop['known'] = paste(crop['image'], crop['flags'], crop['known'], crop['slope'], crop['plane'], rng, effective_gsd)
                crop['image'] = degrade(crop['image'], rng)
                if args.smoke:
                    train_crops.append(crop)
                else:
                    path = Path(cache.name) / (str(len(train_crops)) + '.npz')
                    np.savez_compressed(path, **crop)
                    train_crops.append(path)
            del source; gc.collect()
    for area in held[:1] if args.smoke else held:
        validation_areas.append(area.name)
        source = load_one(area, photo_names[0])
        for j in range(2 if args.smoke else 4):
            vrng = np.random.default_rng(args.seed + 1_000_003 + j + len(real) * 101)
            crop, effective_gsd = augment(source, vrng, training=False)
            real.append(crop)
            synth = {k: v.copy() for k, v in crop.items()}
            synth['image'], synth['flags'], synth['known'] = paste(synth['image'], synth['flags'], synth['known'], synth['slope'], synth['plane'], vrng, effective_gsd)
            painted = ((synth['flags'] & bit(OBJECT)) != 0) & (np.any(synth['image'] != crop['image'], axis=2))
            synth['image'][painted] = np.clip(synth['image'][painted].astype(np.float32) * vrng.uniform(.72, .89, 3) + vrng.uniform(9, 22, 3), 0, 255).astype(np.uint8)
            synth['image'] = degrade(synth['image'], vrng, synthetic_validation=True)
            synthetic.append(synth)
        del source; gc.collect()
        if len(real) >= 12:
            break
    if not real:
        raise ValueError('A disjoint dev/test area is required for real validation')
    model = RoofNet(pretrained=not args.smoke, download=args.download_weights).to(device)
    if args.smoke:
        for p in model.stages.parameters():
            p.requires_grad_(False)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr, weight_decay=.001)
    checkpoint, history, step = out / 'last.pt', [], 0
    used_train_areas = [p.name for p in (train[:1] if args.smoke else train)]
    if checkpoint.is_file():
        saved = torch.load(checkpoint, map_location=device, weights_only=False)
        if saved.get('train_areas') != used_train_areas or saved.get('seed') != args.seed:
            raise ValueError('Resume training area list differs')
        model.load_state_dict(saved['model']); opt.load_state_dict(saved['optimizer'])
        history, step = saved.get('history', []), saved.get('step', 0)
    initial_step = step
    fixed = pack(train_crops[0]['image'], train_crops[0]['flags'], train_crops[0]['known'], train_crops[0]['slope']) if args.smoke else None
    losses = []
    total = min(12, args.steps) if args.smoke else args.epochs * args.steps
    for local_step in range(total):
        if local_step > 1 and time.monotonic() - started >= budget:
            break
        model.train()
        for module in model.modules():
            if isinstance(module, nn.BatchNorm2d):
                module.eval()
        crop = train_crops[int(rng.integers(len(train_crops)))]
        if not args.smoke:
            with np.load(crop) as saved_crop:
                crop = {k: saved_crop[k] for k in saved_crop.files}
        x, t, known = fixed if args.smoke else pack(crop['image'], crop['flags'], crop['known'], crop['slope'])
        share = min(1., max(local_step / max(1, total - 1), (time.monotonic() - started) / budget))
        lr = args.lr * (.01 + .99 * (.5 + .5 * math.cos(math.pi * share)))
        for group in opt.param_groups:
            group['lr'] = lr
        opt.zero_grad(set_to_none=True)
        pred = model(x[None].to(device)); loss = loss_of(pred, t[None].to(device), known[None].to(device))
        if not torch.isfinite(loss):
            raise RuntimeError('Nonfinite training loss')
        loss.backward(); nn.utils.clip_grad_norm_(model.parameters(), 5); opt.step()
        value = float(loss.detach()); losses.append(value); step += 1
        if local_step == 0 or local_step % args.steps == args.steps - 1:
            print(json.dumps(dict(step=step, loss=value, seconds=round(time.monotonic() - started, 1))), flush=True)
    for group in opt.param_groups:
        group['lr'] = args.lr * .01
    validation = dict(real_labels=evaluate(model, real, device), pasted_objects=evaluate(model, synthetic, device))
    history.append(dict(first_step=initial_step, step=step, loss=losses, validation=validation))
    torch.save(dict(model=model.state_dict(), optimizer=opt.state_dict(), history=history, step=step, train_areas=used_train_areas, seed=args.seed), checkpoint)
    # Export before the sheet to fail promptly on incompatible OpenCV operators.
    del pred, loss; gc.collect()
    export_info = export(model, out)
    contact_sheet(model, real + synthetic, out / 'validation.jpg', 'cpu')
    log = dict(args=vars(args), seed=args.seed, validation_seed=args.seed + 1_000_003, train_areas=used_train_areas,
               held_areas=[p.name for p in held], validation_areas=validation_areas, photos=used_photos, pretrained=model.pretrained, steps=step, history=history,
               validation=validation, export=export_info, seconds=round(time.monotonic() - started, 2),
               caveat='Dutch labels are not Vietnamese roof accuracy; pasted-object scores are synthetic only.')
    (out / 'log.json').write_text(json.dumps(log, indent=2), encoding='utf-8')
    cache.cleanup()
    print(json.dumps(dict(validation=validation, export=export_info, seconds=log['seconds'])), flush=True)
    if args.smoke and (len(losses) < 2 or losses[-1] >= losses[0]):
        raise RuntimeError('Smoke loss did not fall')
    for name in ('last.pt', 'log.json', 'roofdetail.onnx', 'validation.jpg'):
        if not (out / name).is_file() or (out / name).stat().st_size == 0:
            raise RuntimeError('Required training output missing: ' + name)


if __name__ == '__main__':
    main()
