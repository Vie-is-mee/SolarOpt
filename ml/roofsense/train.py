"""Train the roof reader: one satellite picture in, eight maps out.

  0 roof   1 tree   2 object on the roof   3 border between roof planes   (logits)
  4,5 downhill slope vector (tan of pitch, x right / y down)   6 log(1 + height above ground in metres)
  7 outline of each house, which parts houses standing wall to wall   (logit)

Dutch areas teach everything; the hand-drawn satellite tiles teach only what was drawn there: roofs and outlines.

  python train.py DATA OUT --encoder mobilenet --epochs 40 --crop 320 --batch 16               (light)
  python train.py DATA OUT --encoder resnet50 --epochs 40 --crop 320 --batch 16                (heavy)
"""
import argparse, json, math, time
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from torch import nn
from torch.utils.data import DataLoader, Dataset

MEAN, STD = (.485, .456, .406), (.229, .224, .225)


class Block(nn.Sequential):
    def __init__(self, a, b):
        super().__init__(nn.Conv2d(a, a, 3, padding=1, groups=a, bias=False), nn.Conv2d(a, b, 1, bias=False), nn.BatchNorm2d(b), nn.ReLU(),
                         nn.Conv2d(b, b, 3, padding=1, groups=b, bias=False), nn.Conv2d(b, b, 1, bias=False), nn.BatchNorm2d(b), nn.ReLU())


class RoofNet(nn.Module):
    """U-Net on an ImageNet encoder. Input: RGB 0..255, NCHW; normalisation is inside so callers cannot get it wrong."""
    def __init__(self, encoder='mobilenet', pretrained=True):
        super().__init__()
        import torchvision.models as tv
        if encoder == 'mobilenet':
            f = tv.mobilenet_v3_large(weights='IMAGENET1K_V2' if pretrained else None).features
            self.stages = nn.ModuleList([f[0:2], f[2:4], f[4:7], f[7:13], f[13:16]])
            enc, dec = [16, 24, 40, 112, 160], [96, 64, 48, 32]
        else:
            m = tv.resnet50(weights='IMAGENET1K_V2' if pretrained else None)
            self.stages = nn.ModuleList([nn.Sequential(m.conv1, m.bn1, m.relu), nn.Sequential(m.maxpool, m.layer1), m.layer2, m.layer3, m.layer4])
            enc, dec = [64, 256, 512, 1024, 2048], [256, 128, 96, 64]
        self.up = nn.ModuleList()
        c = enc[-1]
        for skip, out in zip(enc[-2::-1], dec):
            self.up.append(Block(c + skip, out))
            c = out
        self.head = nn.Sequential(nn.Conv2d(c, 32, 3, padding=1), nn.ReLU(), nn.Conv2d(32, 8, 1))
        self.register_buffer('mean', torch.tensor(MEAN).view(1, 3, 1, 1) * 255)
        self.register_buffer('std', torch.tensor(STD).view(1, 3, 1, 1) * 255)

    def forward(self, x):
        x, skips = (x - self.mean) / self.std, []
        for s in self.stages:
            x = s(x)
            skips.append(x)
        x = skips.pop()
        for block in self.up:
            x = block(torch.cat([F.interpolate(x, scale_factor=2., mode='bilinear', align_corners=False), skips.pop()], 1))
        return F.interpolate(self.head(x), scale_factor=2., mode='bilinear', align_corners=False)


def load(folder):
    """Arrays stay on disk and are shared through the page cache: two trainings run side by side."""
    return [(p.name, {k: np.load(p / f'{k}.npy', mmap_mode='r') for k in ('image', 'flags', 'slope', 'height')}) for p in sorted(Path(folder).iterdir()) if (p / 'height.npy').exists()]


def load_tiles(folder):
    names = json.loads((Path(folder) / 'satellite.json').read_text())
    pictures, flags = (np.load(Path(folder) / f'satellite_{k}.npy', mmap_mode='r') for k in ('image', 'flags'))
    held = [i for i in range(len(names)) if i % 10 == 0]
    return (pictures, flags, [i for i in range(len(names)) if i % 10], names), (pictures, flags, held, names)


def pack(image, flags, slope, height, drawn_only):
    """Picture, 8 targets and 8 masks: a masked pixel says nothing about that map."""
    bit = lambda b: ((flags >> b) & 1).astype(np.float32)
    known, roof = 1 - bit(5), bit(0)
    t = np.stack([roof, bit(1), bit(2), bit(3), slope[..., 0], slope[..., 1], np.log1p(height), bit(4)]).astype(np.float32)
    if drawn_only:
        zero = np.zeros_like(roof)
        w = np.stack([known, known * roof, known * (1 - roof), zero, zero, zero, zero, known])
    else:
        w = np.stack([known, known, known, known, known * roof, known * roof, known, known * (1 - bit(6))])
    return torch.from_numpy(image[..., ::-1].transpose(2, 0, 1).astype(np.float32).copy()), torch.from_numpy(t.copy()), torch.from_numpy(w.astype(np.float32).copy())


class Crops(Dataset):
    """Training: random turned, scaled and mirrored crops, mostly around roofs. Testing: a fixed grid."""
    def __init__(self, areas, tiles, crop, train, count=6000, share=.4):
        self.areas, self.tiles, self.crop, self.train, self.count, self.share = areas, tiles, crop, train, count, share
        if not train:
            n = areas[0][1]['flags'].shape[0]
            grid = [(i, x, y) for i, (_, d) in enumerate(areas) for y in range(0, n - 319, 320) for x in range(0, n - 319, 320)]
            grid = [g for g in grid if (self.areas[g[0]][1]['flags'][g[2]:g[2] + 320:3, g[1]:g[1] + 320:3] & 1).mean() > .08]
            self.grid = grid[::max(1, len(grid) // count)][:count]
            self.count = len(self.grid)

    def __len__(self):
        return self.count

    def __getitem__(self, i):
        if not self.train:
            j, x, y = self.grid[i]
            d = self.areas[j][1]
            cut = lambda k: d[k][y:y + 320, x:x + 320]
            return pack(cut('image'), cut('flags'), cut('slope').astype(np.float32) / 40, cut('height').astype(np.float32) / 8, False)
        n, rng = self.crop, np.random.default_rng()
        satellite = rng.random() < self.share
        # Any rotation and a mirror: the sun may stand on either side and houses face every way.
        a, k, flip = rng.uniform(-180, 180), rng.uniform(.75, 1.4), rng.random() < .5
        r = int(n / k * .72) + 2
        for _ in range(8):
            if satellite:
                pictures, marks, ids, _names = self.tiles
                j = ids[rng.integers(len(ids))]
                source = dict(image=pictures[j], flags=marks[j])
            else:
                source = self.areas[rng.integers(len(self.areas))][1]
            size = source['flags'].shape[0]
            cx, cy = rng.integers(min(r, size // 2), max(size - r, size // 2) + 1, 2)
            y0, y1, x0, x1 = max(0, cy - r), min(size, cy + r), max(0, cx - r), min(size, cx + r)
            if (source['flags'][y0:y1:4, x0:x1:4] & 1).mean() > .1:
                break
        cut = {k_: np.asarray(v[y0:y1, x0:x1]) for k_, v in source.items()}
        M = cv2.getRotationMatrix2D((float(cx - x0), float(cy - y0)), a, k)
        M[:, 2] += n / 2 - np.array((cx - x0, cy - y0))
        def warp(v, inter, border=cv2.BORDER_CONSTANT, value=0):
            return cv2.warpAffine(v, M, (n, n), flags=inter, borderMode=border, borderValue=value)
        image, flags = warp(cut['image'], cv2.INTER_LINEAR, cv2.BORDER_REFLECT_101), warp(cut['flags'], cv2.INTER_NEAREST, value=32)      # 32: nothing known outside
        if satellite:
            slope, height = np.zeros((n, n, 2), np.float32), np.zeros((n, n), np.float32)
        else:
            slope, height = warp(cut['slope'].astype(np.float32) / 40, cv2.INTER_NEAREST), warp(cut['height'].astype(np.float32) / 8, cv2.INTER_LINEAR)
            c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
            slope = np.stack([c * slope[..., 0] + s * slope[..., 1], -s * slope[..., 0] + c * slope[..., 1]], -1)
        if flip:
            image, flags, slope, height = image[:, ::-1], flags[:, ::-1], slope[:, ::-1] * (-1, 1), height[:, ::-1]
        return pack(degrade(image, rng), flags, slope, height, satellite)


def degrade(im, rng):
    """Dutch survey photos are cleaner than satellite pictures: blur, haze, colour cast and JPEG close the distance."""
    im = im.astype(np.float32)
    if rng.random() < .6:
        im = cv2.GaussianBlur(im, (0, 0), rng.uniform(.4, 1.5))
    im = (im - 128) * rng.uniform(.65, 1.45) + 128 + rng.uniform(-35, 35)
    im *= rng.uniform(.85, 1.15, 3)
    if rng.random() < .3:
        im += rng.normal(0, rng.uniform(2, 7), im.shape)
    im = np.clip(im, 0, 255).astype(np.uint8)
    if rng.random() < .4:
        hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
        hsv[..., 0] = (hsv[..., 0].astype(int) + int(rng.integers(-10, 11))) % 180
        im = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    if rng.random() < .5:
        im = cv2.imdecode(cv2.imencode('.jpg', im, [cv2.IMWRITE_JPEG_QUALITY, int(rng.integers(45, 92))])[1], cv2.IMREAD_COLOR)
    return im


LOGITS = [0, 1, 2, 3, 7]


def loss_of(out, t, w):
    weight = torch.tensor([1., 1.5, 5., 3., 3.], device=out.device).view(1, 5, 1, 1)
    o, y, m = out[:, LOGITS], t[:, LOGITS], w[:, LOGITS]
    bce = (F.binary_cross_entropy_with_logits(o, y, pos_weight=weight, reduction='none') * m).sum((0, 2, 3)) / (m.sum((0, 2, 3)) + 1000)
    p = torch.sigmoid(o)
    dice = 1 - (2 * (p * y * m).sum((0, 2, 3)) + 1) / (((p + y) * m).sum((0, 2, 3)) + 1)
    slope = (F.smooth_l1_loss(out[:, 4:6], t[:, 4:6], reduction='none', beta=.2) * w[:, 4:6]).sum() / (w[:, 4:6].sum() + 1000)
    height = (F.smooth_l1_loss(out[:, 6], t[:, 6], beta=.2, reduction='none') * w[:, 6]).sum() / (w[:, 6].sum() + 1000)
    return 1.25 * bce.mean() + dice.mean() + 4 * slope + .8 * height


@torch.no_grad()
def evaluate(model, loader, device):
    """Pooled over whole test cities. Direction is scored on roof pixels steeper than 10 degrees."""
    model.eval()
    hit, tot = np.zeros(5), np.zeros(5)
    ang, flat_ok, flat_n, pitch, steep_found, steep_n, h_err, h_n = [], 0, 0, [], 0, 0, 0., 0
    for x, t, w in loader:
        o, t, w = model(x.to(device)).float().cpu().numpy(), t.numpy(), w.numpy() > 0
        m = w[:, LOGITS]
        p, y = (o[:, LOGITS] > 0) & m, (t[:, LOGITS] > .5) & m
        hit += (p & y).sum((0, 2, 3)); tot += (p | y).sum((0, 2, 3))
        both = y[:, 0] & p[:, 0]
        gt, pr = t[:, 4:6].transpose(0, 2, 3, 1)[both], o[:, 4:6].transpose(0, 2, 3, 1)[both]
        mg, mp = np.hypot(*gt.T), np.hypot(*pr.T)
        steep = mg > .176
        d = np.degrees(np.arctan2(gt[:, 1], gt[:, 0]) - np.arctan2(pr[:, 1], pr[:, 0]))
        ang.append(np.abs((d + 180) % 360 - 180)[steep & (mp > .1)])
        pitch.append(np.abs(np.degrees(np.arctan(mg)) - np.degrees(np.arctan(mp)))[steep])
        steep_found += ((mp > .176) & steep).sum(); steep_n += steep.sum()
        flat_ok += ((mp < .176) & ~steep).sum(); flat_n += (~steep).sum()
        up = y[:, 0] | y[:, 1]
        h_err += np.abs(np.expm1(t[:, 6]) - np.expm1(np.clip(o[:, 6], 0, 5)))[up].sum(); h_n += up.sum()
    a, q = np.concatenate(ang), np.concatenate(pitch)
    iou = hit / np.maximum(tot, 1)
    return dict(iou_roof=iou[0], iou_tree=iou[1], iou_object=iou[2], iou_border=iou[3], iou_outline=iou[4], direction_median_deg=float(np.median(a)), direction_within_30=float((a < 30).mean()),
                pitch_mae_deg=float(q.mean()), sloped_recall=steep_found / max(1, steep_n), flat_recall=flat_ok / max(1, flat_n), height_mae_m=h_err / max(1, h_n))


def separate(roof, outline):
    """Single houses from the two maps: seeds are roof well inside the outlines, then they grow back over them."""
    from scipy.ndimage import distance_transform_edt
    seeds = cv2.connectedComponents(((roof > .5) & (outline < .4)).astype(np.uint8), connectivity=4)[1]
    size = np.bincount(seeds.ravel())
    seeds[size[seeds] < 25] = 0
    if not seeds.any():
        return seeds
    d, at = distance_transform_edt(seeds == 0, return_indices=True)
    return np.where((roof > .5) & (d < 4), seeds[tuple(at)], 0)


@torch.no_grad()
def evaluate_tiles(model, tiles, device, most=150):
    """Held-out satellite tiles, per city: roof IoU, houses found (IoU of single houses at least 0.5) and how far the
    drawn outline of a found house is from the roof in the label."""
    model.eval()
    pictures, marks, ids, names = tiles
    score = {}
    for i in ids[:most]:
        x = torch.from_numpy(np.asarray(pictures[i][5:645, 5:645, ::-1]).transpose(2, 0, 1)[None].astype(np.float32).copy())
        o = torch.sigmoid(model(x.to(device)).float()[0, [0, 7]]).cpu().numpy()
        f = marks[i][5:645, 5:645]
        known, truth = (f >> 5 & 1) == 0, (f & 1) > 0
        s = score.setdefault(names[i].split('_')[2], dict(hit=0, tot=0, tp=0, found=0, drawn=0, off=[]))
        p = (o[0] > .5) & known
        s['hit'] += (p & truth & known).sum(); s['tot'] += (p | (truth & known)).sum()
        mine, real = separate(o[0], o[1]), separate(truth.astype(np.float32), ((f >> 4) & 1).astype(np.float32))
        n_real = [k for k in np.unique(real) if k and (real == k).sum() > 90]
        n_mine = [k for k in np.unique(mine) if k and (mine == k).sum() > 90]
        s['found'] += len(n_mine); s['drawn'] += len(n_real)
        for k in n_real:
            a = real == k
            j = np.bincount(mine[a]); j[0] = 0
            if j.sum() == 0:
                continue
            b = mine == j.argmax()
            if (a & b).sum() / (a | b).sum() >= .5:
                s['tp'] += 1
                (ya, xa), (yb, xb) = np.nonzero(a), np.nonzero(b)
                s['off'].append(math.hypot(xa.mean() - xb.mean(), ya.mean() - yb.mean()) * .3)
    return {c: dict(iou_roof=round(float(s['hit'] / max(1, s['tot'])), 3), houses_f1=round(2 * s['tp'] / max(1, s['found'] + s['drawn']), 3), houses=s['drawn'],
                    offset_median_m=round(float(np.median(s['off'])), 2) if s['off'] else None) for c, s in sorted(score.items())}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('data'), ap.add_argument('out'), ap.add_argument('--encoder', default='mobilenet'), ap.add_argument('--epochs', type=int, default=12)
    ap.add_argument('--crop', type=int, default=320), ap.add_argument('--batch', type=int, default=16), ap.add_argument('--lr', type=float, default=1.5e-3)
    ap.add_argument('--samples', type=int, default=6000), ap.add_argument('--threads', type=int, default=0), ap.add_argument('--workers', type=int, default=0), ap.add_argument('--minutes', type=float, default=1e9)
    ap.add_argument('--satellite', type=float, default=.4, help='share of satellite crops')
    a = ap.parse_args()
    if a.threads:
        torch.set_num_threads(a.threads)
        cv2.setNumThreads(1)
    torch.manual_seed(7)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    train, test = load(Path(a.data) / 'train'), load(Path(a.data) / 'test')
    tiles, held = load_tiles(a.data)
    dl = DataLoader(Crops(train, tiles, a.crop, True, a.samples, a.satellite), a.batch, drop_last=True, num_workers=a.workers, persistent_workers=a.workers > 0)
    tl = DataLoader(Crops(test, None, 320, False, 500), 8)
    print(f'{len(train)} train areas and {len(tiles[2])} satellite tiles, {len(test)} test areas ({len(tl.dataset)} test pictures) and {len(held[2])} tiles on {device}', flush=True)
    model = RoofNet(a.encoder).to(device)
    enc = list(model.stages.parameters()); ids = {id(p) for p in enc}
    opt = torch.optim.AdamW([dict(params=enc, lr=a.lr * .25), dict(params=[p for p in model.parameters() if id(p) not in ids], lr=a.lr)], weight_decay=1e-3)
    # One-cycle by elapsed share, so a run stopped by --minutes still ends with a small step size.
    base, started, best, log = [g['lr'] for g in opt.param_groups], time.time(), 1e9, []
    scaler, total, step = torch.amp.GradScaler(enabled=device == 'cuda'), a.epochs * len(dl), 0
    for epoch in range(a.epochs):
        model.train()
        for m in model.stages.modules():
            if isinstance(m, nn.BatchNorm2d) and a.batch < 12:
                m.eval()          # small batches: keep the ImageNet statistics
        run = 0.
        for x, t, w in dl:
            share = min(1., max(step / total, (time.time() - started) / 60 / a.minutes))
            k = min(1, share / .06 + .05) * (.5 + .5 * math.cos(math.pi * share)) + .01
            for g, b in zip(opt.param_groups, base):
                g['lr'] = b * k
            with torch.autocast(device, enabled=device == 'cuda'):
                o = model(x.to(device))
            loss = loss_of(o.float(), t.to(device), w.to(device))
            opt.zero_grad(); scaler.scale(loss).backward(); scaler.unscale_(opt)
            nn.utils.clip_grad_norm_(model.parameters(), 5.); scaler.step(opt); scaler.update()
            run += loss.item(); step += 1
        last = epoch + 1 == a.epochs or (time.time() - started) / 60 >= a.minutes
        r = {k: round(float(v), 4) for k, v in evaluate(model, tl, device).items()} if last or epoch % 4 == 3 else {}
        if r:
            r['satellite'] = evaluate_tiles(model, held, device, 10 ** 6 if last else 120)
        r.update(epoch=epoch + 1, loss=round(run / len(dl), 4), minutes=round((time.time() - started) / 60, 1))
        log.append(r); print(json.dumps(r), flush=True)
        torch.save(model.state_dict(), out / 'last.pt')
        (out / 'log.json').write_text(json.dumps(dict(args=vars(a), train_areas=len(train), test_areas=len(test), test_pictures=len(tl.dataset), satellite_train=len(tiles[2]), satellite_test=len(held[2]), epochs=log), indent=1))
        if last:
            break
    model.eval().cpu()
    torch.onnx.export(model, torch.zeros(1, 3, 320, 320), str(out / 'roofsense.onnx'), input_names=['rgb'], output_names=['maps'], opset_version=13, dynamo=False)
    print('exported', round((out / 'roofsense.onnx').stat().st_size / 1e6, 1), 'MB')


if __name__ == '__main__':
    main()
