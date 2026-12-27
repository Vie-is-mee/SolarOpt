"""Synthetic scenes in metres. No satellite labels are needed."""
import unittest

import cv2
import numpy as np
from shapely.geometry import Polygon, box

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


if __name__ == "__main__":
    cv2.setNumThreads(1)
    unittest.main()
