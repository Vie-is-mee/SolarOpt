"""Map lookups: every outside call is replaced, so the tests run offline."""
import base64
from datetime import date

import cv2
import numpy as np
import pytest
import requests
from fastapi.testclient import TestClient

from app import geo
from app.main import app
from app.schemas import ProjectConfig, RectObstacle, SunPosition
from app.services.geometry import build_context

client = TestClient(app)


class Reply:
    def __init__(self, data=None, headers=None):
        self.data, self.headers = data, headers or {}

    def raise_for_status(self): pass

    def json(self): return self.data


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    geo._search.cache_clear(); geo._buildings.cache_clear()
    for name in ("ARCGIS_API_KEY", "MAP_TILE_URL", "MAP_TILE_MAXZOOM"):
        monkeypatch.delenv(name, raising=False)

    def offline(*a, **k): raise requests.ConnectionError("offline")
    monkeypatch.setattr(geo.requests, "get", offline); monkeypatch.setattr(geo.requests, "post", offline)


def test_config_switches_to_keyed_tiles_and_custom_layer(monkeypatch):
    free = client.get("/api/map/config").json()
    assert free["keyed"] is False and "token=" not in free["layers"][0]["tiles"] and free["geocoder"] == "photon"
    monkeypatch.setenv("ARCGIS_API_KEY", "abc&x"); monkeypatch.setenv("MAP_TILE_URL", "https://t.example/{z}/{x}/{y}.jpg"); monkeypatch.setenv("MAP_TILE_MAXZOOM", "oops")
    keyed = client.get("/api/map/config").json()
    assert [l["id"] for l in keyed["layers"]] == ["custom", "satellite", "street"] and keyed["layers"][0]["maxzoom"] == 20
    assert keyed["layers"][1]["tiles"].endswith("token=abc%26x")
    assert "static-basemap-tiles-service" in keyed["layers"][2]["tiles"] and "{z}/{y}/{x}?token=abc%26x" in keyed["layers"][2]["tiles"]
    monkeypatch.setenv("MAP_TILE_URL", "http://insecure.example/{z}/{x}/{y}")
    assert client.get("/api/map/config").json()["layers"][0]["id"] == "satellite"


@pytest.mark.parametrize("url,expected", [
    ("https://www.google.com/maps/@10.77,106.70,19z", (10.77, 106.70)),
    ("https://www.google.com/maps/place/X/@10.7,106.6,17z/data=!3m1!8m2!3d10.8041!4d106.7362", (10.8041, 106.7362)),
    ("https://maps.google.com/?q=10.8041,106.7362", (10.8041, 106.7362)),
    ("https://www.google.com/maps/place/Hanoi", None),
])
def test_coordinates_in_google_links(url, expected):
    assert geo.coordinates_in(url) == expected


def test_search_prefers_vietnam_and_survives_a_bad_key(monkeypatch):
    def feature(name, code): return {"properties": {"name": name, "countrycode": code, "type": "house"}, "geometry": {"coordinates": [106.7, 10.8]}}
    def reply(url, **k):
        if "arcgis" in url: return Reply({"error": {"code": 498}})
        return Reply({"features": [feature("Abroad", "US"), feature("Nhà A", "VN"), feature("Nhà A", "VN")]})
    monkeypatch.setattr(geo.requests, "get", reply); monkeypatch.setenv("ARCGIS_API_KEY", "expired")
    found = client.get("/api/map/search", params={"q": "nhà a"}).json()["results"]
    assert [r["label"] for r in found] == ["Nhà A", "Abroad"] and "_vn" not in found[0]


def test_keyed_search_names_the_site_and_an_empty_answer_is_not_an_error(monkeypatch):
    def reply(url, **k):
        if "arcgis" not in url: raise requests.ConnectionError("photon down")
        assert k["headers"]["Referer"] == "https://my.example/" and k["headers"]["User-Agent"]
        return Reply({"candidates": []})
    monkeypatch.setattr(geo.requests, "get", reply); monkeypatch.setenv("ARCGIS_API_KEY", "k"); monkeypatch.setenv("ARCGIS_REFERER", "https://my.example/")
    r = client.get("/api/map/search", params={"q": "không có"})
    assert r.status_code == 200 and r.json()["results"] == []


def test_short_link_reads_only_the_redirect_target(monkeypatch):
    seen = []
    def reply(url, **k):
        seen.append((url, k.get("allow_redirects"))); return Reply(headers={"Location": "https://www.google.com/maps/search/10.804100,+106.736200?x=1"})
    monkeypatch.setattr(geo.requests, "get", reply)
    r = client.get("/api/map/search", params={"q": "https://maps.app.goo.gl/AbCd1234?g_st=ic"}).json()["results"]
    assert (r[0]["latitude"], r[0]["longitude"]) == (10.8041, 106.7362)
    assert seen == [("https://maps.app.goo.gl/AbCd1234", False)]


def test_lookup_failure_is_a_clear_502_and_not_cached(monkeypatch):
    assert client.get("/api/map/search", params={"q": "abc"}).status_code == 502
    assert client.get("/api/map/buildings", params={"lat": 10.8, "lon": 106.7}).status_code == 502
    monkeypatch.setattr(geo.requests, "post", lambda *a, **k: Reply({"elements": []}))
    assert client.get("/api/map/buildings", params={"lat": 10.8, "lon": 106.7}).json()["buildings"] == []


def test_buildings_put_the_one_under_the_point_first(monkeypatch):
    def way(i, dx, tags): return {"id": i, "tags": {"building": "yes", **tags}, "geometry": [{"lat": 10.8 + a * 1e-4, "lon": 106.7 + (dx + b) * 1e-4} for a, b in ((-.5, -.5), (-.5, .5), (.5, .5), (.5, -.5), (-.5, -.5))]}
    bad = {"id": 9, "tags": {"building": "yes"}, "geometry": [{"lat": 10.8, "lon": 106.7}] * 2}
    monkeypatch.setattr(geo.requests, "post", lambda *a, **k: Reply({"elements": [way(1, 2, {"height": "12,5 m"}), way(2, 0, {"building:levels": "3"}), bad]}))
    got = client.get("/api/map/buildings", params={"lat": 10.8, "lon": 106.7}).json()["buildings"]
    assert [b["id"] for b in got] == ["osm-2", "osm-1"] and got[0]["contains"] and got[0]["height_m"] == 9.9 and got[1]["height_m"] == 12.5
    assert len(got[0]["ring"]) == 4 and 110 < got[0]["area_m2"] < 130


def scene_image():
    rng = np.random.default_rng(3)
    img = np.full((600, 600, 3), (150, 155, 160), np.uint8)
    img[350:600, :250] = (70, 150, 90)                                   # smooth lawn
    crown = np.zeros((600, 600), np.uint8); cv2.circle(crown, (430, 180), 50, 1, -1)
    noise = rng.normal(0, 26, (600, 600, 1))
    img = np.where(crown[..., None] == 1, np.clip(np.array([40, 95, 50]) + noise, 0, 255), img).astype(np.uint8)
    return "data:image/png;base64," + base64.b64encode(cv2.imencode(".png", img)[1]).decode()


def test_trees_find_the_crown_not_the_lawn_and_skip_the_roof():
    body = {"image_data_url": scene_image(), "width_m": 60}
    trees = client.post("/api/map/trees", json=body).json()["trees"]
    assert len(trees) == 1 and abs(trees[0]["x_pct"] - 71.7) < 2 and abs(trees[0]["y_pct"] - 30) < 2 and 8 < trees[0]["crown_diameter_m"] < 13
    body["exclude"] = [{"x": 60, "y": 18}, {"x": 84, "y": 18}, {"x": 84, "y": 42}, {"x": 60, "y": 42}]
    assert client.post("/api/map/trees", json=body).json()["trees"] == []


def test_open_crown_lets_low_sun_through():
    cfg = ProjectConfig(roof_width_m=10, roof_height_m=10, roof_elevation_m=0)
    tree = dict(id="t", x=12, y=3, width_m=4, depth_m=4, height_m=8, scope="neighbor", shape="ellipse", kind="tree_round")
    sun = SunPosition(altitude_deg=35, azimuth_deg=90, zenith_deg=55)
    shade = lambda clear: build_context(cfg, [RectObstacle(**tree, clear_height_m=clear)], sun).shadow_union.area
    assert shade(0) > shade(4) > 0
    assert shade(100) > 0   # an opening taller than the tree still leaves a thin crown
