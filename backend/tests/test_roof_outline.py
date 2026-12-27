import base64
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from shapely.geometry import Polygon

from app import geo
from app.services import roof_outline as ro


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(geo.router)
    return TestClient(app)


@pytest.fixture
def fake(monkeypatch):
    image = np.zeros((640, 640, 3), np.uint8)
    cv2.rectangle(image, (240, 260), (400, 380), (190, 190, 190), -1)
    roof = np.full((256, 256), -5, np.float32)
    roof[104:152, 96:160] = 5
    tank = np.full_like(roof, -5)
    tank[121:135, 121:135] = 5
    calls = []

    class Session:
        def run(self, _, feed):
            if "input_image" in feed:
                calls.append(1)
                return [0]
            return None, np.array([[.98, .86]]), np.array([[tank, roof]])

    ro._cache.clear()
    ro._decoder.cache_clear()
    monkeypatch.setattr(ro, "_session", lambda part: Session())
    monkeypatch.setattr(ro, "available", lambda: True)
    monkeypatch.setattr(ro, "roof_maps", lambda *args: None)
    yield image, roof, calls
    ro._cache.clear()
    ro._decoder.cache_clear()


def test_click_and_cache(fake):
    image, _, calls = fake
    for plus in ([], [(55, 50)]):
        out = ro.outline(image, 64, at=(50, 50), plus=plus)
        assert out["source"] == "sam" and abs(out["area_m2"]-192) < 5
        assert len(out["ring"]) == 4
    assert len(calls) == 1
    assert ro.outline(image, 64, at=(50, 50), minus=[(50, 50)]) is None


def test_shift_and_neighbour(fake):
    image, roof, _ = fake
    maps = np.zeros((320, 320, 1), np.float32)
    maps[130:190, 120:200] = 1
    hint = [(x/6.4, y/6.4) for x, y in [(210,260),(370,260),(370,380),(210,380)]]
    out = ro.outline(image, 64, hint=hint, maps=maps)
    assert out["source"] == "sam"
    assert abs(min(p["x"] for p in out["ring"])*.64-24) < .25
    roof[:] = np.roll(roof, 70, axis=1)
    out = ro.outline(image, 64, hint=hint, maps=maps)
    assert out["source"] == "map"
    assert out["edges"] == [.2]*len(out["ring"])
    assert abs(min(p["x"] for p in out["ring"])*.64-24) < .3


def test_cache_limit_and_large_roof(fake):
    image, _, calls = fake
    for i in range(4):
        image[0,0,0] = i
        ro.outline(image, 64, at=(50,50))
    assert len(calls) == 4 and len(ro._cache) == 3
    x, y, w = ro._crop(1200, 300, None, np.array([[15,15],[85,85]]))
    assert x == y == 0 and w == 1200


def test_invalid_image(client, fake):
    body = dict(width_m=64, image_data_url="bad", at=dict(x=50,y=50))
    assert client.post("/api/map/outline", json=body).status_code == 422


def test_sloped_side_and_notch():
    points = np.int32([[150,300],[600,100],[600,600],[390,600],[390,570],[340,570],[340,600],[150,600]])
    tile = cv2.fillPoly(np.zeros((1024,1024,3),np.uint8), [points], (220,220,220))
    c = cv2.findContours(tile[...,0], 0, 1)[0][0][:,0]
    polygon = ro.straighten(c, tile, 16)
    assert polygon.is_valid and ro._overlap(polygon, Polygon(points)) > .985
    assert len(polygon.exterior.coords) == 9


def test_validation_and_missing(client, monkeypatch, tmp_path):
    monkeypatch.setattr(ro, "MODELS", tmp_path)
    body = dict(width_m=64, image_data_url="invalid")
    point = dict(x=50, y=50)
    for fields in [{}, {"at":dict(x=101,y=20)}, {"box":[point,point]}, {"at":point,"minus":[point]*12}]:
        assert client.post("/api/map/outline", json={**body, **fields}).status_code == 422
    assert client.post("/api/map/outline", json={**body,"at":point}).status_code == 503
    assert not client.get("/api/map/config").json()["outliner"]


def test_batch_and_no_answer(client, fake):
    image, _, calls = fake
    url = "data:image/png;base64,"+base64.b64encode(cv2.imencode(".png",image)[1]).decode()
    body = dict(width_m=64, image_data_url=url)
    ring = [dict(x=x,y=y) for x,y in [(37,40),(63,40),(63,60),(37,60)]]
    houses = [dict(id=str(i),ring=ring) for i in range(2)]
    r = client.post("/api/map/outlines", json={**body,"houses":houses})
    assert [h["id"] for h in r.json()] == ["0","1"] and len(calls)==1
    assert client.post("/api/map/outlines", json={**body,"houses":houses*13}).status_code == 422
    out = client.post("/api/map/outline", json={**body,"at":dict(x=4,y=5)}).json()
    assert out["ring"] is None and out["notes"]


@pytest.mark.skipif(not ro.available(), reason="MobileSAM unavailable")
def test_real():
    path = Path(__file__).resolve().parents[2]/"bench"/"c_mau.png"
    if not path.exists():
        pytest.skip("No benchmark image")
    image = cv2.imread(str(path))
    for plus in ([], [(43,44)]):
        start = perf_counter()
        out = ro.outline(image,112,box=[(34,33),(53,55)],plus=plus)
        print("elapsed",perf_counter()-start)
        assert out and out["source"] == "sam" and out["area_m2"] > 30


def _shape(mask, picture):
    tile = cv2.fillPoly(np.zeros((480,480,3), np.uint8), [np.int32(picture)], (190,190,190))
    binary = cv2.fillPoly(np.zeros(tile.shape[:2], np.uint8), [np.int32(mask)], 1)
    c = cv2.findContours(binary, 0, 1)[0][0][:,0]
    p = ro.straighten(c, tile, 16)
    assert p.is_valid and ro._overlap(p, Polygon(mask)) >= .88
    assert ro._overlap(p, Polygon(picture)) > .985
    assert len(p.exterior.coords) == len(picture)+1


def test_rounded_or_cut():
    rect = [(80,80),(400,80),(400,320),(80,320)]
    cut = [(80,80),(360,80),(400,120),(400,320),(80,320)]
    rounded = [(80,110),(89,89),(110,80),(370,80),(391,89),(400,110),
               (400,290),(391,311),(370,320),(110,320),(89,311),(80,290)]
    _shape(rounded, rect)
    _shape(cut, rect)
    _shape(cut, cut)


def test_steps_and_teeth():
    rect = [(80,80),(400,80),(400,320),(80,320)]
    tooth = [(80,80),(220,80),(220,52),(240,52),(240,80),*rect[1:]]
    _shape(tooth, rect)
    notch = [(80,80),(220,80),(220,112),(240,112),(240,80),*rect[1:]]
    _shape(notch, rect)
    for roof in ([(80,80),(200,80),(200,210),(260,210),(260,80),*rect[1:]],
                 [(80,80),(400,80),(400,160),(280,160),(280,320),(200,320),(200,160),(80,160)],
                 [(80,80),(400,80),(400,200),(260,200),(260,320),(80,320)],
                 [(80,80),(310,80),(400,200),(400,320),(80,320)]):
        _shape(roof, roof)


def test_edge_order_and_blur(fake):
    image, _, _ = fake
    image[:320] = cv2.GaussianBlur(image, (0,0), 12)[:320]
    out = ro.outline(image, 64, at=(50,50))
    assert len(out["edges"]) == len(out["ring"]) == 4
    assert all(0 <= e <= 1 for e in out["edges"])
    y = np.array([q["y"] for q in out["ring"]])
    mid = y+np.roll(y, -1)
    assert out["edges"][mid.argmin()] < out["edges"][mid.argmax()]
