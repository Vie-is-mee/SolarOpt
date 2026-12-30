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
    if name in ('puddle', 'stain', 'repair', 'same_roof'):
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
