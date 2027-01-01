"""Independent regressions for continuous folds and city-level holdouts."""
import ast
import json
import math
import re
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ml.roofdetail import labels
from ml.roofdetail.spec import FOLD, STEP, GSD, bit


def test_continuous_steep_gable_is_fold_not_height_step(tmp_path, monkeypatch):
    # Both analytic surfaces meet at exactly the same 10 m ridge.
    span, ridge = 32., 10.
    tangent = math.tan(math.radians(75))
    (tmp_path / 'area.json').write_text(json.dumps(dict(x0=0, y0=0, span=span)))
    cv2.imwrite(str(tmp_path / 'Actueel_orthoHR.jpg'), np.full((320, 320, 3), 140, np.uint8))
    features = []
    dsm = np.zeros((64, 64), np.float32)
    for left, right, downhill, offset in [(4., ridge, -tangent, 0.), (ridge, 16., tangent, 2 * ridge * tangent)]:
        rings = [(left, 4.), (right, 4.), (right, 20.), (left, 20.), (left, 4.)]
        coords = [[x, span - y, offset - x * downhill] for x, y in rings]
        features.append(dict(type='Feature', geometry=dict(type='Polygon', coordinates=[coords]),
                             properties=dict(identificatie='continuous-gable', b3_hellingshoek=75,
                                             b3_azimut=90 if downhill > 0 else 270)))
        ys, xs = np.mgrid[8:40, int(left * 2):int(right * 2)]
        dsm[8:40, int(left * 2):int(right * 2)] = offset - (xs + .5) * .5 * downhill
    (tmp_path / 'planes.json').write_text(json.dumps(dict(type='FeatureCollection', features=features)))
    np.savez(tmp_path / 'laser.npz', dsm=dsm, dtm=np.zeros_like(dsm))
    monkeypatch.setattr(labels, 'lean', lambda image, outlines: np.tile((0, 0, 1), (len(outlines), 1)))
    data = labels.make(tmp_path)
    assert data['houses'][0]['known']
    seam = data['flags'][round(8 / GSD):round(16 / GSD), round(ridge / GSD) - 2:round(ridge / GSD) + 2]
    assert not np.any(seam & bit(STEP)), 'A continuous steep ridge was mislabeled as a vertical height step'
    assert np.any(seam & bit(FOLD))


def _split_functions_without_torch():
    # Execute the actual two data-split functions without importing the training/model stack.
    tree = ast.parse((ROOT / 'ml/roofdetail/train.py').read_text(encoding='utf-8'))
    definitions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in ('city', 'split_areas')]
    namespace = dict(Path=Path, json=json, re=re)
    exec(compile(ast.Module(body=definitions, type_ignores=[]), 'ml/roofdetail/train.py', 'exec'), namespace)
    return namespace['split_areas']


@pytest.mark.parametrize('train_name,held_name', [('amsterdam-west', 'amsterdam-oost'), ('rotterdam-n', 'rotterdam-z')])
def test_districts_from_same_city_cannot_cross_holdout(tmp_path, train_name, held_name):
    # fetch.py writes area.json.name from these exact build_dataset.TRAIN aliases.
    for split, name in [('train', train_name), ('dev', held_name)]:
        folder = tmp_path / split / (name + '-0')
        folder.mkdir(parents=True)
        (folder / 'area.json').write_text(json.dumps(dict(name=name)))
    split_areas = _split_functions_without_torch()
    with pytest.raises(ValueError, match='cities'):
        split_areas(tmp_path / 'train', [tmp_path / 'dev'])
