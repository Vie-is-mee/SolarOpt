"""Small exact scenes exercise geometry, absence masks and the shared measuring ruler."""
import json
import sys
import gc
import weakref
from argparse import Namespace
from pathlib import Path

import cv2
import numpy as np
import pytest
from shapely.geometry import box

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ml.roofdetail import labels, bench
from ml.roofdetail.bench import score_objects, score_planes, _components, _group, _crop
from ml.roofdetail.spec import GSD, ROOF, FOLD, STEP, OBJECT, RIM, KINDS, SLOPE_BITS, bit


def scene(tmp_path, monkeypatch):
    span = 64
    (tmp_path / 'area.json').write_text(json.dumps(dict(x0=0, y0=0, span=span)), encoding='utf-8')
    image = np.full((640, 640, 3), 80, np.uint8)
    dsm = np.zeros((128, 128), np.float32)
    features = []
    def roof(house, rect, slope, offset):
        x0, y0, x1, y1 = rect
        rings = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        coords = [[x, span - y, offset - x * slope[0] - y * slope[1]] for x, y in rings]
        tan = np.linalg.norm(slope)
        az = np.degrees(np.arctan2(slope[0], -slope[1])) % 360 if tan else 0
        features.append(dict(type='Feature', geometry=dict(type='Polygon', coordinates=[coords]),
                             properties=dict(identificatie=house, b3_hellingshoek=float(np.degrees(np.arctan(tan))), b3_azimut=float(az))))
        yy, xx = np.mgrid[round(y0 * 2):round(y1 * 2), round(x0 * 2):round(x1 * 2)]
        dsm[round(y0 * 2):round(y1 * 2), round(x0 * 2):round(x1 * 2)] = offset - (xx + .5) * .5 * slope[0] - (yy + .5) * .5 * slope[1]
        image[round(y0 * 10):round(y1 * 10), round(x0 * 10):round(x1 * 10)] = (140, 140, 140)
    roof('gable', (8, 8, 16, 24), (-.5, 0), 0)
    roof('gable', (16, 8, 24, 24), (.5, 0), 16)
    roof('flat', (32, 8, 52, 28), (0, 0), 5)
    dsm[30:34, 70:74] = 7
    roof('levels', (8, 40, 16, 56), (0, 0), 5)
    roof('levels', (16, 40, 24, 56), (0, 0), 8)
    (tmp_path / 'planes.json').write_text(json.dumps(dict(type='FeatureCollection', features=features)), encoding='utf-8')
    cv2.imwrite(str(tmp_path / 'Actueel_orthoHR.jpg'), image)
    np.savez(tmp_path / 'laser.npz', dsm=dsm, dtm=np.zeros_like(dsm))
    monkeypatch.setattr(labels, 'lean', lambda image, outlines: np.tile((0, 0, 1), (len(outlines), 1)))
    return tmp_path


def at(data, key, x, y):
    return data[key][round(y / GSD), round(x / GSD)]


def test_exact_gable_box_and_height_step(tmp_path, monkeypatch):
    data = labels.make(scene(tmp_path, monkeypatch))
    assert data['image'].dtype == np.uint8
    assert data['flags'].dtype == data['known'].dtype == np.uint16
    assert data['slope'].dtype == np.float16
    assert at(data, 'flags', 16, 16) & bit(FOLD)
    assert not at(data, 'flags', 16, 16) & bit(STEP)
    assert at(data, 'flags', 16, 48) & bit(STEP)
    assert not at(data, 'flags', 16, 48) & bit(FOLD)
    assert np.allclose(at(data, 'slope', 12, 16), (-.5, 0), atol=.001)
    assert np.allclose(at(data, 'slope', 20, 16), (.5, 0), atol=.001)
    assert at(data, 'known', 12, 16) & SLOPE_BITS == SLOPE_BITS
    assert at(data, 'flags', 36, 16) & bit(OBJECT)
    assert at(data, 'rise', 36, 16) == pytest.approx(2, abs=.001)
    assert at(data, 'known', 36, 16) & bit(OBJECT)
    assert not any(at(data, 'known', 36, 16) & bit(k) for k in KINDS)
    assert not np.any((data['flags'][data['house'] == 0] & (bit(FOLD) | bit(STEP))) != 0)


def test_missing_laser_never_teaches_absent_objects(tmp_path, monkeypatch):
    area = scene(tmp_path, monkeypatch)
    (area / 'laser.npz').unlink()
    data = labels.make(area)
    assert np.isnan(data['rise']).all()
    assert not np.any(data['known'] & (bit(OBJECT) | bit(RIM)))
    assert at(data, 'known', 12, 16) & bit(ROOF)


def test_failed_photo_fit_and_large_year_change_are_unknown(tmp_path, monkeypatch):
    area = scene(tmp_path, monkeypatch)
    monkeypatch.setattr(labels, 'lean', lambda image, outlines: np.tile((0, 0, .1), (len(outlines), 1)))
    data = labels.make(area)
    assert not np.any(data['known'][data['house'] > 0])
    monkeypatch.setattr(labels, 'lean', lambda image, outlines: np.tile((0, 0, 1), (len(outlines), 1)))
    with np.load(area / 'laser.npz') as old:
        dsm = old['dsm'].copy()
    dsm[16:56, 64:104] += 3
    np.savez(area / 'laser.npz', dsm=dsm, dtm=np.zeros_like(dsm))
    data = labels.make(area)
    assert at(data, 'known', 42, 20) == 0


def test_flat_visible_blob_and_sub_laser_speck_are_unknown(tmp_path, monkeypatch):
    area = scene(tmp_path, monkeypatch)
    image = cv2.imread(str(area / 'Actueel_orthoHR.jpg'))
    image[200:220, 450:470] = (15, 15, 15)
    cv2.imwrite(str(area / 'Actueel_orthoHR.jpg'), image)
    with np.load(area / 'laser.npz') as old:
        dsm = old['dsm'].copy()
    dsm[36, 80] = 6
    np.savez(area / 'laser.npz', dsm=dsm, dtm=np.zeros_like(dsm))
    data = labels.make(area)
    assert not at(data, 'known', 46, 21) & bit(OBJECT)
    assert not at(data, 'known', 40.2, 18.2) & bit(OBJECT)


def test_border_clipping_is_conservative(tmp_path, monkeypatch):
    area = scene(tmp_path, monkeypatch)
    monkeypatch.setattr(labels, 'lean', lambda image, outlines: np.tile((-100, 0, 1), (len(outlines), 1)))
    data = labels.make(area)
    assert data['flags'].shape == (round(64 / GSD),) * 2
    assert all(not h['known'] for h in data['houses'] if h['name'] == 'gable')


def test_laser_moves_with_house_in_photo(tmp_path, monkeypatch):
    area = scene(tmp_path, monkeypatch)
    monkeypatch.setattr(labels, 'lean', lambda image, outlines: np.tile((10, 3, 1), (len(outlines), 1)))
    data = labels.make(area)
    assert at(data, 'rise', 39, 16.9) == pytest.approx(2, abs=.001)
    assert at(data, 'flags', 39, 16.9) & bit(OBJECT)
    assert at(data, 'known', 43, 20) & bit(ROOF)


def test_plane_scorer_truth_split_merge_and_unique_matches():
    truth = [box(0, 0, 5, 10), box(5, 0, 10, 10)]
    assert score_planes(truth, truth)['f1'] == 1
    merged = score_planes(truth, [box(0, 0, 10, 10)])
    split = score_planes(truth, [box(0, 0, 5, 5), box(0, 5, 5, 10), truth[1]])
    assert merged['tp'] == 1 and merged['f1'] < 1
    assert split['f1'] < 1
    assert score_planes(truth, truth)['area_right_pct'] == 100


def test_object_scorer_unknown_ground_size_and_one_to_one():
    truth = [box(0, 0, 1, 1), box(2, 0, 4, 2), box(5, 0, 8, 3)]
    perfect = score_objects(truth, truth, 100)
    assert perfect['f1'] == 1 and perfect['recall_by_size'] == [1, 1, 1]
    assert score_objects(truth, [box(0, 0, 8, 3)], 100)['tp'] <= 1
    assert score_objects([], [box(30, 30, 31, 31)], 100, box(0, 0, 10, 10))['false_alarms'] == 0
    mask = np.ones((20, 20), np.uint8)
    mask[5:15, 5:15] = 0
    known = _components(mask, 1)[0]
    assert not known.covers(box(8, 8, 10, 10))


def test_group_ignores_sub_four_metre_step_slivers():
    house = dict(id=1, polygon=box(0, 0, 100, 100), planes=[
        dict(id=1, polygon=box(0, 0, 50, 100), slope=np.array((.5, 0))),
        dict(id=2, polygon=box(50, 0, 100, 100), slope=np.array((-.5, 0))),
        dict(id=3, polygon=box(0, 0, 2, 2), slope=np.array((0, 0)))])
    ids = np.ones((101, 101), np.int32)
    ids[:, 50:] = 2
    ids[:2, :2] = 3
    flags = np.zeros_like(ids, np.uint16)
    flags[:3, :3] = bit(STEP)
    assert _group(house, dict(house=np.ones_like(ids), plane=ids, flags=flags)) == 'gable'


def test_benchmark_crop_owns_only_requested_pixels():
    image = np.arange(100 * 100 * 3, dtype=np.uint8).reshape(100, 100, 3)
    crop = _crop(image, 20, 30, 10)
    assert crop.shape == (10, 10, 3)
    assert not np.shares_memory(crop, image)
    assert crop.nbytes == 300 and crop.base is None
    assert np.array_equal(crop, image[30:40, 20:30])
    expected = cv2.copyMakeBorder(image, 10, 10, 10, 10, cv2.BORDER_REFLECT_101)[7:17, 8:18]
    assert np.array_equal(_crop(image, -2, -3, 10), expected)


def test_area_measurement_releases_label_rasters(tmp_path, monkeypatch):
    area = scene(tmp_path, monkeypatch)
    captured = []
    def tracked_make(*args):
        data = labels.make(*args)
        captured.extend(weakref.ref(data[k]) for k in ('image', 'flags', 'known', 'slope', 'plane', 'house', 'rise'))
        return data
    monkeypatch.setattr(bench, 'make', tracked_make)
    from app.services import roof_objects
    monkeypatch.setattr(roof_objects, 'find_objects', lambda *args: {'objects': []})
    args = Namespace(planes='old', slopes='laser', objects='contrast', per_group=1, all=False)
    summary = bench._measure_area(args, area)
    assert summary[2]['planes']['houses'] > 0
    gc.collect()
    assert all(reference() is None for reference in captured)


def leaning(tmp_path):
    span = 60
    (tmp_path / 'area.json').write_text(json.dumps(dict(x0=0, y0=0, span=span)))
    dsm = np.zeros((120, 120), np.float32)
    yy, xx = np.mgrid[20:60, 20:60]
    dsm[20:60, 20:60] = 15 - np.abs((xx + .5) / 2 - 20)
    dsm[30:34, 26:30] += 2
    dsm[42:44, 45:47] = np.nan
    np.savez(tmp_path / 'laser.npz', dsm=dsm, dtm=np.zeros_like(dsm))
    features = []
    for left in (10, 20):
        ring = [[x, span-y] for x, y in box(left, 10, left+10, 30).exterior.coords]
        features.append(dict(geometry=dict(type='Polygon', coordinates=[ring]),
                             properties=dict(identificatie='gable', b3_hellingshoek=45, b3_azimut=270 if left == 10 else 90)))
    (tmp_path / 'planes.json').write_text(json.dumps(features))
    for i, k in enumerate((np.array([.24, .12]), np.array([-.18, -.06]))):
        image = np.full((600, 600, 3), 15, np.uint8)
        for left, right, front, back, dz, tone in ((10, 20, 10, 30, 0, 100), (20, 30, 10, 30, 0, 210), (13, 15, 15, 17, 2, 245)):
            corners = np.array(box(left, front, right, back).exterior.coords)
            projected = corners + (15 - np.abs(corners[:, :1]-20) + dz) * k
            cv2.fillPoly(image, [np.int32(np.round(projected * 10))], (tone,) * 3)
        cv2.imwrite(str(tmp_path / f'flight{i}.png'), image)


def test_different_flights_place_ridge_eaves_and_chimney_at_their_own_heights(tmp_path):
    leaning(tmp_path)
    for i, k in enumerate((np.array([.24, .12]), np.array([-.18, -.06]))):
        data = labels.make(tmp_path, f'flight{i}.png')
        h = data['houses'][0]
        assert h['known'] and np.max(np.abs(h['k'] - k)) * 15 <= GSD
        ridge = np.nonzero(data['flags'][round(21 / GSD)] & bit(FOLD))[0]
        assert abs(np.median(ridge) * GSD - (20 + 15*k[0])) <= GSD
        eaves = np.flatnonzero(data['house'][round(21 / GSD)])[[0, -1]]
        assert np.max(np.abs(eaves * GSD - (np.array([10, 30]) + 5*k[0]))) <= GSD
        y, x = np.nonzero(data['flags'] & bit(OBJECT))
        assert len(x) > 0 and np.max(np.abs((np.array([x.mean(), y.mean()])+.5)*GSD - (np.array([14, 16]) + 11*k))) <= GSD
        assert not (data['flags'][round(20/GSD):] & bit(OBJECT)).any()
        assert not at(data, 'known', 22.9 + 12*k[0], 21.45 + 12*k[1]) & bit(OBJECT)


def test_higher_plane_hides_lower_and_revealed_ground_is_unknown(tmp_path, monkeypatch):
    area = scene(tmp_path, monkeypatch)
    monkeypatch.setattr(labels, 'lean', lambda image, houses: [(0, 0, 1, -.3, 0)] * len(houses))
    data = labels.make(area)
    high = next(h for h in data['houses'] if h['name'] == 'levels')['planes'][1]
    assert at(data, 'plane', 14, 45) == high['id']
    assert at(data, 'known', 23, 45) == 0


def test_bilinear_nan_weights_do_not_turn_holes_into_zero(tmp_path):
    top = np.full((8, 8), 9.25, np.float32)
    top[3:5, 3:5] = np.nan
    np.savez(tmp_path / 'laser.npz', dsm=top)
    result, _, _ = labels._laser(tmp_path, 4, 27)
    assert np.isnan(result[13, 13])
    assert np.allclose(result[np.isfinite(result)], 9.25)


def test_score_and_sampling_use_real_plane_area_and_group_frequency(monkeypatch):
    roof, tiny = box(0, 0, 8, 3), box(0, 0, 1, 2)
    assert score_planes([roof, tiny], [roof])['f1'] == 1
    assert score_planes([roof], [roof, tiny])['f1'] == 1
    monkeypatch.setattr(bench, '_group', lambda h, data: h['kind'])
    data = dict(houses=[dict(known=True, name=str(i), kind='flat' if i < 75 else 'gable',
                             polygon=box(0, 0, 80, 80), planes=[dict(polygon=box(0, 0, 80, 80))]) for i in range(100)])
    chosen, available = bench._sample(data, 16, False)
    assert available['flat'] == 75 and len(chosen) == 16
    assert sum(h['group'] == 'gable' for h in chosen) == 4
    assert chosen == bench._sample(data, 16, False)[0]


def test_paired_comparison_same_truth_height_and_slopes(tmp_path, monkeypatch):
    area = tmp_path / 'houses'
    area.mkdir()
    scene(area, monkeypatch)
    from app.services import roof_sense
    monkeypatch.setattr(roof_sense, 'available', lambda: True)
    monkeypatch.setattr(roof_sense, 'read_maps', lambda image, span: np.zeros((320, 320, 8), np.float32))
    args = Namespace(data=str(tmp_path), out=str(tmp_path), count=16, all=False, before=None,
                     slopes='exact,laser,roofsense')
    bench._paired(args)
    result = json.loads((tmp_path / 'bench_compare.json').read_text(encoding='utf-8'))
    groups = result['areas'][0]['results']
    assert set(groups['laser']) == {'new', 'old', 'no_height'}
    for methods in groups.values():
        for m in methods.values():
            assert m['total']['true'] == 5
            assert {h['house'] for h in m['houses']} == {'gable', 'flat', 'levels'}
    exact = groups['exact']['new']
    assert exact['groups']['gable']['f1'] == 1
    # Two horizontal slabs at different levels have identical exact slope vectors.
    assert exact['groups']['several_levels']['predicted'] == 1
    assert exact['total']['f1'] == pytest.approx(2 * 4 / (5 + 4))


def test_group_uses_height_on_one_shared_edge_not_the_sum_of_step_pixels():
    a = dict(id=1, polygon=box(0, 0, 40, 40), slope=np.array((-.5, 0)), offset=0.)
    b = dict(id=2, polygon=box(40, 0, 80, 40), slope=np.array((.5, 0)), offset=40 * GSD + .12)
    house = dict(id=1, polygon=box(0, 0, 80, 40), planes=[a, b])
    assert _group(house, {}) == 'gable'
    b['offset'] += .5
    assert _group(house, {}) == 'several_levels'


def test_mixed_laser_samples_by_step_are_not_chimneys():
    flags = np.zeros((48, 48), np.uint16)
    flags[:, 23:25] = bit(STEP)
    known, rise = np.zeros_like(flags), np.zeros_like(flags, dtype=np.float32)
    rise[7:41, 21:27] = 1.
    labels._objects(flags, known, rise, np.ones_like(flags), np.array([.3, .3]))
    assert not (flags & bit(OBJECT)).any()
    assert not (known[:, 21:27] & bit(OBJECT)).any()
