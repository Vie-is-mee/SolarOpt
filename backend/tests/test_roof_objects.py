"""Synthetic scenes in metres. No satellite labels are needed."""
import sys
import unittest
from pathlib import Path

import cv2
import numpy as np
from shapely.geometry import Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.services.roof_objects import find_objects


def ring(a, b):
    return [dict(x=x, y=y) for x, y in [(a, a), (b, a), (b, b), (a, b)]]


class RoofObjects(unittest.TestCase):
    def setUp(self):
        self.image = np.full((400, 400, 3), 145, np.uint8)

    def detect(self, roof=None, **kwargs):
        return find_objects(self.image, 20, ring(5, 95) if roof is None else roof, **kwargs)["objects"]

    def test_shadow(self):
        self.image[183:223, 184:239] = 42
        self.image[160:200, 160:215] = 231
        noise = np.random.default_rng(9).normal(0, 7, self.image.shape)
        self.image = np.clip(self.image + noise, 0, 255).astype(np.uint8)
        obj, = self.detect(latitude=11, longitude=106)
        shape = Polygon([(p["x"], p["y"]) for p in obj["ring"]])
        top = box(40, 40, 53.75, 50)
        self.assertGreater(shape.intersection(top).area / shape.union(top).area, .65)
        self.assertIn("shadow", obj["seen_by"])
        self.assertGreater(obj["score"], .7)
        self.assertIsNone(obj["height_m"])

    def test_separate_shadow(self):
        self.image[160:200, 215:265] = 42
        self.image[160:200, 160:215] = 231
        obj, = self.detect()
        self.assertIn("shadow", obj["seen_by"])
        self.assertLess(max(p["x"] for p in obj["ring"]), 55)

    def test_round_tank(self):
        cv2.circle(self.image, (176, 171), 14, (45,) * 3, -1)
        cv2.circle(self.image, (160, 160), 14, (235,) * 3, -1)
        obj, = self.detect()
        self.assertEqual(obj["kind_guess"], "Bồn nước")

    def test_panels(self):
        self.image[:, :200] = (20, 40, 140)
        self.assertEqual(self.detect(), [])

    def test_corrugation(self):
        self.image[:, ::6] = 235
        self.image[:, 3::6] = 55
        self.assertEqual(self.detect(ring(0, 100)), [])

    def test_image_edge(self):
        self.image[60:110, 60:110] = 255
        obj, = self.detect(ring(0, 100))
        self.assertTrue(all(0 <= v <= 100 for p in obj["ring"] for v in p.values()))

    def test_small(self):
        self.assertEqual(self.detect(ring(49, 51)), [])

    def test_short(self):
        for n in range(3):
            self.assertEqual(self.detect(ring(0, 100)[:n]), [])

    def test_model(self):
        self.image[150:190, 150:190] = 195
        prob = np.zeros((80, 80), np.float32)
        prob[30:38, 30:38] = .95
        obj, = self.detect(object_map=prob)
        self.assertIn("model", obj["seen_by"])


def test_benchmark_uses_the_product_instance_reader_and_size_floor():
    from ml.roofdetail.bench import _network_objects, score_objects
    from app.services.roof_objects import from_maps
    maps = np.zeros((96, 96, 12), np.float32)
    maps[..., 0] = 1
    maps[30:35, 30:35, 5] = .9
    maps[50:52, 50:52, 5] = 1
    outline = box(0, 0, 14.4, 14.4)
    actual = _network_objects(None, 14.4, outline, 'cached', maps)
    expected = from_maps(maps, np.zeros(2), outline, 14.4)
    assert len(actual) == len(expected) == 1
    truth = [box(1, 1, 1.2, 1.2), box(2, 2, 2.6, 2.6), box(4, 4, 6, 6)]
    result = score_objects(truth, truth[1:], 100)
    assert result['true'] == result['tp'] == 2
    assert result['at_least_1m2'] == dict(true=1, tp=1)


def test_nearby_fragments_form_one_body_but_two_round_tanks_stay_two():
    from app.services.roof_objects import from_maps
    maps = np.zeros((96, 96, 12), np.float32); maps[..., 0] = 1
    for x in (25, 30, 35):
        maps[30:39, x:x+4, 5] = .9
    found = from_maps(maps, np.zeros(2), box(0, 0, 14.4, 14.4), 14.4)
    assert len(found) == 1 and found[0]['area_m2'] > 2.4
    maps[..., 5] = 0
    core = np.zeros((96, 96), np.uint8)
    for x in (30, 40):
        cv2.circle(core, (x, 35), 4, 1, -1)
    maps[..., 5] = core
    assert len(from_maps(maps, np.zeros(2), box(0, 0, 14.4, 14.4), 14.4)) == 2


def test_fragments_more_than_thirty_centimetres_apart_are_not_joined():
    from app.services.roof_objects import from_maps
    maps = np.zeros((96, 96, 12), np.float32); maps[..., 0] = 1
    maps[30:39, 25:29, 5] = maps[30:39, 32:36, 5] = .9
    assert len(from_maps(maps, np.zeros(2), box(0, 0, 14.4, 14.4), 14.4)) == 2


def test_picture_review_changes_precision_only_and_keeps_the_full_curve(tmp_path):
    import json
    from ml.roofdetail.bench import object_audit
    cache = tmp_path / 'cache'; cache.mkdir()
    out = tmp_path / 'review' / 'before'; out.mkdir(parents=True)
    labels = tmp_path / 'labels.json'
    maps = np.zeros((96, 96, 12), np.float32); maps[..., 0] = 1
    maps[20:26, 20:26, 5] = .91
    maps[60:66, 60:66, 5] = .82
    outline = box(0, 0, 14.4, 14.4)
    np.savez(cache / 'roof_object.npz', maps=maps, image=np.zeros((96, 96, 3), np.uint8),
             outline=outline.wkt, known=outline.wkt, truth=np.array([], dtype=str), width=14.4, roof_area=outline.area)
    (out.parent / 'old_instances.json').write_text(json.dumps({'roof_object': []}))
    first = object_audit(cache, out, labels)
    records = json.loads((out / 'detections.json').read_text())
    labels.write_text(json.dumps([dict(id=r['id'], verdict='real' if i == 0 else 'unclear') for i, r in enumerate(records)]))
    second = object_audit(cache, out, labels)
    assert second['unlabelled'] == 0
    before, after = (r['networks']['new']['curve'][0] for r in (first, second))
    assert before['tp'] == after['tp'] == 0
    assert after['reviewed_precision'] == .5 and after['reviewed_false'] == 1
    thresholds = [r['threshold'] for r in second['networks']['new']['curve']]
    assert set(r['score'] for r in records) <= set(thresholds)


if __name__ == "__main__":
    cv2.setNumThreads(1)
    unittest.main()
