"""Synthetic-object geometry and negative controls, independent of model weights."""
import ast
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ml.roofdetail import objects
from ml.roofdetail.spec import OBJECT, RIM, KINDS, OBJECT_BITS, bit


def fixture():
    image = np.full((256, 256, 3), (135, 140, 145), np.uint8)
    flags = np.zeros((256, 256), np.uint16)
    plane = np.zeros((256, 256), np.int32)
    plane[24:232, 24:128] = 1; plane[24:232, 128:232] = 2
    flags[plane > 0] = bit(0)
    known = np.zeros_like(flags)
    slope = np.zeros((256, 256, 2), np.float16)
    return image, flags, known, slope, plane


def test_no_roofs_is_unchanged():
    image, flags, known, slope, plane = fixture(); plane[:] = 0
    result = objects.paste(image, flags, known, slope, plane, np.random.default_rng(7), .15)
    for actual, expected in zip(result, (image, flags, known)):
        assert np.array_equal(actual, expected)


def test_seed_reproduces_pixels_labels_and_keeps_inputs():
    arrays = fixture(); originals = [a.copy() for a in arrays]
    a = objects.paste(*arrays, np.random.default_rng(19), .15)
    b = objects.paste(*arrays, np.random.default_rng(19), .15)
    assert all(np.array_equal(x, y) for x, y in zip(a, b))
    assert all(np.array_equal(x, y) for x, y in zip(arrays, originals))
    assert np.any(a[0] != arrays[0])


@pytest.mark.parametrize('name', list(objects.CATALOGUE))
def test_all_kind_sizes_are_in_metres(name):
    channel, widths, depths, heights = objects.CATALOGUE[name]
    rng = np.random.default_rng(44)
    for _ in range(100):
        sample = objects.sample_spec(name, rng)
        assert widths[0] <= sample['width_m'] <= widths[1]
        assert depths[0] <= sample['depth_m'] <= depths[1]
        assert heights[0] <= sample['height_m'] <= heights[1]
        assert sample['channel'] == channel


@pytest.mark.parametrize('name', list(objects.CATALOGUE))
def test_pasted_labels_are_on_changed_pixels_on_one_plane(name, monkeypatch):
    arrays = fixture(); image, flags, known, slope, plane = arrays
    monkeypatch.setattr(objects, 'CATALOGUE', {name: objects.CATALOGUE[name]})
    out, f, k = objects.paste(*arrays, np.random.default_rng(10), .15)
    changed = np.any(out != image, axis=2)
    positive = (f & bit(OBJECT)) > 0
    assert changed.any()
    assert not changed[plane == 0].any()
    assert not positive[plane == 0].any()
    assert np.all((k[positive] & OBJECT_BITS) == OBJECT_BITS)
    assert not ((f & bit(RIM) > 0) & ~positive).any()
    if objects.CATALOGUE[name][0] is None:
        assert not positive.any()
        assert ((k & bit(OBJECT)) > 0).any()
    else:
        assert positive.any()
        assert changed[positive].mean() > .95
        assert np.all(sum(((f[positive] >> c) & 1) for c in KINDS) == 1)
        assert np.any((f & bit(RIM)) > 0)


def test_existing_laser_objects_are_not_painted_over():
    image, flags, known, slope, plane = fixture()
    flags[plane > 0] |= bit(OBJECT)
    out, f, k = objects.paste(image, flags, known, slope, plane, np.random.default_rng(1), .15)
    assert np.array_equal(out, image) and np.array_equal(f, flags) and np.array_equal(k, known)


def test_shadow_has_one_direction_and_metric_length(monkeypatch):
    image, flags, known, slope, plane = fixture()
    plane[:] = 1; flags[:] = bit(0)
    monkeypatch.setattr(objects, 'CATALOGUE', {'stairwell': objects.CATALOGUE['stairwell']})
    monkeypatch.setattr(objects, '_sun', lambda *_: (np.array([1., 0.]), math.pi / 4))
    out, f, _ = objects.paste(image, flags, known, slope, plane, np.random.default_rng(72), .15)
    positive = (f & bit(OBJECT)) > 0
    shadow = np.any(out != image, axis=2) & ~positive
    assert shadow.any()
    # Every shadow pixel has a foreground donor at its own y, up to height/tan(45) away to its left.
    swept = np.zeros_like(positive)
    for dx in range(1, int(math.ceil(3 / .15)) + 2):
        swept[:, dx:] |= positive[:, :-dx]
    assert (shadow & ~swept).sum() <= 5


def test_pack_unknown_losses_and_city_leakage(tmp_path):
    import torch
    from ml.roofdetail.train import loss_of, pack, split_areas
    image, flags, known, slope, plane = fixture()
    flags[60:70, 60:70] |= bit(OBJECT) | bit(7)
    known[:] = (1 << 12) - 1
    x, target, mask = pack(image, flags, known, slope)
    assert x.shape == (3, 256, 256) and target.shape == (12, 256, 256)
    assert not mask[7:, 0, 0].any() and mask[7, 65, 65] == 1
    output = torch.zeros((1, 12, 16, 16), requires_grad=True)
    y, w = torch.zeros_like(output), torch.zeros_like(output)
    w[:, 0, :8] = 1
    loss = loss_of(output, y, w); loss.backward()
    assert output.grad[:, :, 8:].abs().sum() == 0
    assert output.grad[:, 1:].abs().sum() == 0
    for split, name in [('train', 'delft-0'), ('dev', 'delft-1')]:
        area = tmp_path / split / name; area.mkdir(parents=True)
        (area / 'area.json').write_text('{}')
    with pytest.raises(ValueError, match='cities'):
        split_areas(tmp_path / 'train', [tmp_path / 'dev'])
    (tmp_path / 'train' / 'delft-0' / 'area.json').write_text('{"name":"utrecht"}')
    (tmp_path / 'dev' / 'delft-1' / 'area.json').write_text('{"city":"utrecht"}')
    with pytest.raises(ValueError, match='cities'):
        split_areas(tmp_path / 'train', [tmp_path / 'dev'])


def test_kaggle_is_a_real_validated_notebook(tmp_path, monkeypatch):
    from ml.roofdetail.kaggle_run import build, validate_notebook
    monkeypatch.setenv('KAGGLE_CONFIG_DIR', str(tmp_path / 'authorized-account-folder'))
    path = build(tmp_path / 'kernel', 'authorized-user/roofdetail-check')
    nb = json.loads(path.read_text(encoding='utf-8'))
    validate_notebook(nb)
    assert nb['nbformat'] == 4 and nb['nbformat_minor'] == 5
    codes = [c['source'] for c in nb['cells'] if c['cell_type'] == 'code']
    assert len(codes) >= 5
    assert all('__file__' not in source for source in codes)
    for source in codes:
        ast.parse(source)
    metadata = json.loads((path.parent / 'kernel-metadata.json').read_text())
    assert metadata['kernel_type'] == 'notebook' and metadata['code_file'] == path.name
    assert metadata['is_private'] and metadata['enable_gpu'] and metadata['enable_internet']
    assert 'check=True' in '\n'.join(codes) and '80' in codes[1]
    assert 'minimum = 60' in codes[1] and 'deadline' in codes[3] and 'best.pt' in codes[-1]


def test_training_mmaps_are_fresh_while_validation_is_paired(tmp_path):
    import torch
    from ml.roofdetail.train import Crops, LABELS, prepare_photos
    area = tmp_path / 'utrecht-0'
    cache = area / '.labels_Actueel_orthoHR'
    cache.mkdir(parents=True)
    arrays = fixture()
    arrays[2][:] = bit(0) | bit(OBJECT)
    for name, array in zip(LABELS, arrays):
        np.save(cache / f'{name}.npy', array)
    photos = prepare_photos([area], tmp_path, False)
    train = Crops(photos, 10, 7, streets=0)
    torch.manual_seed(10)
    first = train[0]
    assert all(isinstance(v, np.memmap) for v in train.data.values())
    assert not np.array_equal(first[0], train[0][0])
    real = Crops(photos, 10, 70, 'real_labels')
    synth = Crops(photos, 10, 70, 'pasted_objects')
    for dataset in (real, synth):
        assert all(np.array_equal(a, b) for a, b in zip(dataset[2], dataset[2]))
    assert np.array_equal(real[2][1] & bit(0), synth[2][1] & bit(0))
    assert not (real[2][1] & bit(OBJECT)).any()
    assert (synth[2][1] & bit(OBJECT)).any()


def test_unknowns_and_one_pixel_tolerance():
    import torch
    from ml.roofdetail.train import loss_of
    from ml.roofdetail.spec import FOLD
    t = torch.zeros(2, 12, 12, 12)
    w = torch.zeros_like(t)
    w[:, FOLD, 1:10] = 1
    t[:, FOLD, 5, 2:10] = 1
    out = torch.full_like(t, -10.)
    out[:, FOLD, 6, 2:10] = 10
    out.requires_grad_()
    good = loss_of(out, t, w)
    assert good < loss_of(out.roll(2, dims=2), t, w)
    good.backward()
    assert not out.grad[w == 0].any()
    assert loss_of(out, t, w * 0).item() == 0


def test_validation_tolerance_wrapped_direction_and_object_rates():
    import torch
    from ml.roofdetail.spec import FOLD, SLOPE_X, SLOPE_Y
    from ml.roofdetail.train import evaluate
    image = torch.zeros(1, 24, 24, 3, dtype=torch.uint8)
    flags = torch.zeros(1, 24, 24, dtype=torch.int32)
    flags[:, 5, :] = bit(FOLD)
    flags[:, 10:15, 10:15] = bit(OBJECT)
    known = torch.full_like(flags, bit(FOLD) | bit(SLOPE_X) | bit(SLOPE_Y) | bit(OBJECT))
    slope = torch.tensor([-.99985, .01745]).expand(1, 24, 24, 2)
    out = torch.zeros(1, 12, 24, 24)
    out[:, SLOPE_X] = -.99985; out[:, SLOPE_Y] = -.01745
    out[:, FOLD, 6, :] = 1
    out[:, OBJECT, 10:15, 10:15] = 1
    out[:, OBJECT, 16:24, 16:24] = 1

    class Fixed(torch.nn.Module):
        def forward(self, x):
            return out

    scores = evaluate(Fixed(), [(image, flags, known, slope)], 'cpu', 'real_labels', [])
    assert scores['iou']['fold'] == 1 and scores['iou']['tank'] is None
    assert scores['pitch_mae_deg'] == 0 and scores['direction_mae_deg'] == pytest.approx(2., abs=.01)
    assert scores['objects']['<1m2']['found'] == 1
    assert scores['objects']['1-4m2']['false_per_100m2'] == pytest.approx(100 / (24 * .15)**2)


def test_schedule_and_ema_include_batch_statistics():
    import copy
    import torch
    from ml.roofdetail.train import schedule, update_ema
    assert schedule(0) < schedule(.06) > schedule(.5) > schedule(1)
    assert schedule(1) == pytest.approx(.01)
    model = torch.nn.BatchNorm2d(3)
    ema = copy.deepcopy(model).eval()
    model(torch.ones(2, 3, 8, 8))
    update_ema(ema, model, 10)
    assert 0 < ema.running_mean[0] < model.running_mean[0]
    assert ema.num_batches_tracked == 1


def test_kaggle_stage_records_timeouts_and_enforces_quorum(tmp_path, monkeypatch):
    import subprocess
    import time
    from ml.roofdetail.kaggle_run import run_stage

    def run(cmd, timeout, check, capture_output):
        assert check and 0 < timeout <= 180
        if cmd[-2] == 'enschede':
            raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(subprocess, 'run', run)
    jobs = [('train', 'utrecht', 0), ('dev', 'delft', 0), ('dev', 'eindhoven', 0), ('train', 'enschede', 0)]
    args = ('download', jobs, tmp_path, tmp_path)
    assert run_stage(*args, 1, time.monotonic() + 600) == jobs[:-1]
    report = json.loads((tmp_path / 'download.json').read_text())
    assert report['missing'] == {'train/enschede-0': 'timeout'}
    with pytest.raises(RuntimeError, match='need 2 training areas'):
        run_stage(*args, 2, time.monotonic() + 600)


@pytest.mark.parametrize('pitch', [0.,15.,40.])
@pytest.mark.parametrize('name', list(objects.CATALOGUE))
def test_perfect_maps_recover_visible_sprite_kind_and_position(name,pitch):
    from shapely.geometry import box
    from app.services.roof_objects import from_maps
    from ml.roofdetail.spec import ROOF
    image=np.full((192,192,3),145,np.uint8); plane=np.ones((192,192),np.int32)
    flags=np.full((192,192),bit(ROOF),np.uint16); known=np.zeros_like(flags)
    slopes=np.zeros((192,192,2),np.float32);slopes[...,1]=math.tan(math.radians(pitch))
    out,f,k=objects.paste(image,flags,known,slopes,plane,np.random.default_rng(319),.15,names=[name],max_objects=1)
    maps=np.stack([((f & bit(c))!=0).astype(np.float32) for c in range(12)],-1)
    found=from_maps(maps,np.zeros(2),box(0,0,28.8,28.8),28.8)
    positive=(f & bit(OBJECT))!=0; area=positive.sum()*.15**2
    if objects.CATALOGUE[name][0] is None or area < .3:
        assert not found
    else:
        assert len(found)==1
        assert found[0]['kind_sure']
        assert found[0]['kind']=={7:'tank',8:'other',9:'skylight',10:'stair',11:'other'}[objects.CATALOGUE[name][0]]
        assert found[0]['area_m2']==pytest.approx(area,rel=.1)
        yy,xx=np.nonzero(positive); o=found[0]
        assert (o['x_pct']+o['width_pct']/2)*.288==pytest.approx((xx.mean()+.5)*.15,abs=.15)
        assert (o['y_pct']+o['depth_pct']/2)*.288==pytest.approx((yy.mean()+.5)*.15,abs=.15)


def test_twenty_touching_tanks_and_noise_do_not_multiply_instances():
    from app.services.roof_objects import from_maps
    from shapely.geometry import box
    maps=np.zeros((384,384,12),np.float32); maps[...,0]=1
    for i in range(20):
        x=30+i*14;maps[130:142,x:x+14,5]=1;maps[130:142,x:x+14,7]=1
        maps[130:142,x:x+14,6]=1;maps[131:141,x+1:x+13,6]=0
    baseline=from_maps(maps,np.zeros(2),box(0,0,57.6,57.6),57.6)
    assert len(baseline)==20
    rng=np.random.default_rng(72)
    for sigma in (.05,.12,.2):
        noisy=np.clip(maps+rng.normal(0,sigma,maps.shape),0,1).astype(np.float32)
        assert len(from_maps(noisy,np.zeros(2),box(0,0,57.6,57.6),57.6))<=20


@pytest.mark.parametrize('rim', [.46, .8])
def test_internal_rim_stripe_does_not_invent_touching_objects(rim):
    from app.services.roof_objects import from_maps
    from shapely.geometry import box
    maps = np.zeros((192, 192, 12), np.float32)
    maps[..., 0] = 1
    maps[50:70, 50:70, 5] = maps[50:70, 50:70, 7] = 1
    maps[50:70, 58:61, 6] = rim
    assert len(from_maps(maps, np.zeros(2), box(0, 0, 28.8, 28.8), 28.8)) == 1
