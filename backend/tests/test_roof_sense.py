"""Reading a place from one picture. The network is replaced by drawn maps, so these tests are about what is made of them."""
import base64
import math

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import Polygon, box

from app.main import app
from app.services import roof_sense
from app.services.roof_planes import seat_planes, split_planes

N, SIDE = 320, 96.                 # 0.3 m per pixel
HEADERS = {"X-SolarOpt-Request": "1"}


def empty():
    return np.zeros((N, N, 8), np.float32)


def put(m, x0, y0, x1, y1, height=6., slope=(0, 0)):
    """A house in pixels with a clear outline, as the network draws it."""
    m[y0:y1, x0:x1, 0] = 1
    m[y0:y1, x0:x1, 4], m[y0:y1, x0:x1, 5], m[y0:y1, x0:x1, 6] = *slope, height
    m[y0:y1, x0:x1, 7] = 1
    m[y0 + 2:y1 - 2, x0 + 2:x1 - 2, 7] = 0


def ring(x0, y0, x1, y1):
    return [{"x": x / N * 100, "y": y / N * 100} for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


def read(m, **kw):
    return roof_sense.read_picture(None, roof_sense.ReadRequest(image_data_url="", width_m=SIDE, **kw), maps=lambda *_: m)


def shape(points):
    return Polygon([(p["x"] * N / 100, p["y"] * N / 100) for p in points])


def test_gable_becomes_two_planes_that_fall_away_from_the_ridge():
    m = empty()
    put(m, 120, 100, 180, 200, slope=(-.4, 0)); m[100:200, 150:180, 4] = .4          # ridge runs up the picture
    r = read(m, roof=ring(120, 100, 180, 200))
    assert sorted(f["downhill_deg"] for f in r["faces"]) == [90, 270]
    assert all(abs(f["tilt_deg"] - math.degrees(math.atan(.4))) < 1.5 for f in r["faces"])
    assert sum(shape(f["polygon"]).area for f in r["faces"]) == pytest.approx(60 * 100, rel=.01)
    right = next(f for f in r["faces"] if f["downhill_deg"] == 90)
    assert shape(right["polygon"]).centroid.x > 150


def test_flat_roof_has_no_sloping_faces():
    m = empty(); put(m, 100, 100, 180, 180, height=9.)
    r = read(m, roof=ring(100, 100, 180, 180))
    assert r["faces"] == [] and r["roof_height_m"] == pytest.approx(9, abs=.1)


def test_every_plane_of_a_cross_gable_is_kept():
    outline = Polygon([(0, 0), (20, 0), (20, 8), (8, 8), (8, 18), (0, 18)])
    points = np.array([(x, y) for x in np.arange(.2, 20, .4) for y in np.arange(.2, 18, .4) if outline.contains(Polygon([(x - .05, y), (x + .05, y), (x, y + .05)]))])
    x, y = points.T
    wing = (y > 8) | ((x < 8) & (y > x))
    slopes = np.where(wing[:, None], np.stack([np.where(x < 4, -.5, .5), 0 * x], 1), np.stack([0 * x, np.where(y < 4, -.5, .5)], 1))
    planes = split_planes(outline, points, slopes)
    assert {k for _, k, _ in planes} == {0, 1, 2, 3}
    assert sum(p.area for p, *_ in planes) == pytest.approx(outline.area, rel=.001)
    assert min(seat_planes(planes)) >= 0


def test_houses_standing_wall_to_wall_stay_separate():
    """The complaint that started this: one long box over a whole row, whatever stood in it."""
    m = empty()
    for i, w in enumerate((18, 24, 15, 20)):
        x = 60 + (0, 18, 42, 57)[i]
        put(m, x, 100, x + w, 160, height=5 + i)
    houses = read(m)["houses"]
    assert len(houses) == 4
    for h, w in zip(sorted(houses, key=lambda h: shape(h["ring"]).centroid.x), (18, 24, 15, 20)):
        assert shape(h["ring"]).area == pytest.approx(w * 60, rel=.15)
    assert [h["height_m"] for h in sorted(houses, key=lambda h: shape(h["ring"]).centroid.x)] == [5, 6, 7, 8]


def test_loose_objects_are_not_joined_into_a_house():
    m = empty()
    for x in range(60, 200, 20):
        put(m, x, 120, x + 8, 128, height=3)                     # sheds of 5.8 m2, 3.6 m apart
    assert read(m)["houses"] == []


def test_an_l_shaped_house_keeps_its_corner():
    m = empty(); put(m, 100, 100, 180, 130); put(m, 100, 100, 130, 180); m[102:128, 102:128, 7] = 0; m[102:178, 102:128, 7] = 0; m[102:128, 102:178, 7] = 0
    (h,) = read(m)["houses"]
    assert shape(h["ring"]).area == pytest.approx(80 * 30 + 30 * 50, rel=.08)


def test_house_under_a_spot_and_nothing_far_away():
    m = empty(); put(m, 100, 100, 150, 160); put(m, 150, 100, 200, 160)
    r = read(m, at={"x": 125 / 3.2, "y": 130 / 3.2})
    got, want = shape(r["outline"]), box(100, 100, 150, 160)
    assert got.intersection(want).area / got.union(want).area > .9
    assert read(m, at={"x": 80, "y": 80})["outline"] is None


def test_a_roof_cut_by_the_edge_stays_inside_the_picture():
    m = empty()
    for y in range(0, 60):                                       # a turned house leaving through the top edge
        put_from, put_to = 100 + y // 3, 160 + y // 3
        m[y, put_from:put_to, 0] = 1
    r = read(m, at={"x": 45, "y": 5})
    assert all(0 <= v <= 100 for p in r["outline"] for v in p.values())


def test_mapped_outlines_move_onto_the_roofs():
    m = empty()
    places = [(60, 60, 100, 90), (140, 70, 170, 120), (80, 200, 130, 230)]
    for p in places:
        put(m, *p)
    r = read(m, houses=[{"id": str(i), "ring": ring(x0 + 9, y0 - 7, x1 + 9, y1 - 7)} for i, (x0, y0, x1, y1) in enumerate(places)])
    assert (r["shift_m"]["right"], r["shift_m"]["down"]) == (pytest.approx(-2.7, abs=.4), pytest.approx(2.1, abs=.4))
    for h in r["houses"]:
        want = box(*places[int(h["id"])])
        got = shape(h["ring"])
        assert got.intersection(want).area / got.union(want).area > .9


def test_neighbours_do_not_cover_the_roof_being_designed():
    m = empty(); put(m, 100, 100, 160, 160); put(m, 160, 100, 220, 160)
    own = box(100, 100, 160, 160)
    near = {"id": "next", "ring": ring(150, 100, 220, 160)}                 # drawn 3 m into our roof
    same = {"id": "same", "ring": ring(104, 104, 164, 158)}
    houses = read(m, roof=ring(100, 100, 160, 160), houses=[near, same])["houses"]
    assert "same" not in [h["id"] for h in houses]
    assert houses and all(shape(h["ring"]).intersection(own).area < 1 for h in houses)


def test_object_box_lies_on_the_object():
    m = empty(); put(m, 100, 100, 200, 200, height=8)
    m[120:128, 130:142, 2] = 1; m[120:128, 130:142, 6] = 9.5
    (o,) = read(m, roof=ring(100, 100, 200, 200))["objects"]
    assert o["x_pct"] * 3.2 == pytest.approx(130, abs=1) and o["y_pct"] * 3.2 == pytest.approx(120, abs=1)
    assert o["width_pct"] * .96 == pytest.approx(3.6, abs=.4) and o["depth_pct"] * .96 == pytest.approx(2.4, abs=.4)
    assert o["height_m"] == pytest.approx(1.5, abs=.2)


def test_touching_crowns_are_parted_and_measured():
    m = empty()
    yy, xx = np.mgrid[:N, :N]
    for x, h in ((100, 9.), (122, 6.)):
        d = np.hypot(xx - x, yy - 100)
        m[..., 1] = np.maximum(m[..., 1], d < 13)
        m[..., 6] = np.maximum(m[..., 6], np.where(d < 13, h * (1 - (d / 20) ** 2), 0))
    trees = sorted(read(m)["trees"], key=lambda t: t["x_pct"])
    assert [round(t["x_pct"] * 3.2, -1) for t in trees] == [100, 120]
    assert trees[0]["height_m"] == pytest.approx(9, abs=1) and trees[1]["height_m"] == pytest.approx(6, abs=1)


def test_empty_picture_reads_as_nothing():
    r = read(empty(), roof=ring(100, 100, 150, 150), houses=[{"id": "a", "ring": ring(10, 10, 40, 40)}])
    assert r["faces"] == [] and r["objects"] == [] and r["trees"] == []


def test_endpoint_says_when_there_is_no_model(monkeypatch, tmp_path):
    monkeypatch.setattr(roof_sense, "MODEL", tmp_path / "none.onnx")
    client = TestClient(app)
    assert client.get("/api/map/config").json()["reader"] is False
    ok, jpg = cv2.imencode(".jpg", np.full((64, 64, 3), 120, np.uint8))
    picture = "data:image/jpeg;base64," + base64.b64encode(jpg.tobytes()).decode()
    assert client.post("/api/map/read", json={"image_data_url": picture, "width_m": 96}, headers=HEADERS).status_code == 503


@pytest.mark.skipif(not roof_sense.available(), reason="model file not installed")
def test_the_real_network_answers_with_the_right_maps():
    m = roof_sense.read_maps(np.full((500, 500, 3), 90, np.uint8), 130)
    assert m.shape == (433, 433, 8) and np.isfinite(m).all()
    assert 0 <= m[..., [0, 1, 2, 3, 7]].min() and m[..., [0, 1, 2, 3, 7]].max() <= 1


@pytest.mark.parametrize('angle', [0, 19, 45, 77, 130])
@pytest.mark.parametrize('kind', ['gable', 'low', 'hip', 'shed', 'flat', 'step', 'vault'])
def test_sense_fuses_rotated_walls_and_noisy_map_channels(kind, angle):
    import shapely
    from shapely.affinity import rotate
    from app.services.roof_planes import split_sense

    outline = rotate(box(-6, -4, 6, 4), angle, origin=(0, 0))
    points = np.mgrid[-8:8:.3, -8:8:.3].reshape(2, -1).T
    points = points[shapely.contains_xy(outline.buffer(-.28), *points.T)]
    axis = np.array([math.cos(math.radians(angle)), math.sin(math.radians(angle))])
    across = axis[::-1] * (-1, 1)
    x, y = points @ axis, points @ across
    slopes = np.sign(x)[:, None] * axis * .55
    heights = 10 - .55 * abs(x)
    if kind == 'gable':
        slopes += np.random.default_rng(angle).normal(0, .07, slopes.shape)
        slopes[(x > 4.8)] *= .55
    elif kind == 'low':
        slopes *= .25
        heights[:] = np.nan
    elif kind == 'hip':
        slopes = np.where((abs(x)-2 > abs(y))[:, None], slopes, np.sign(y)[:, None] * across * .55)
        heights = 10 - .55 * np.maximum(abs(x)-2, abs(y))
    elif kind == 'shed':
        slopes[:] = axis * .55
        heights = 10 - .55 * x
    elif kind in ('flat', 'step'):
        slopes[:] = 0.
        heights = 5. + 4 * ((x > 0) & (kind == 'step'))
    else:
        slopes = (x/8)[:, None] * axis
        heights = 10 - x*x/16
    faces = split_sense(outline, points, slopes, np.ones(len(points)), heights)
    union = shapely.union_all([p for p, *_ in faces])
    assert union.symmetric_difference(outline).area < 1e-5
    assert abs(sum(p.area for p, *_ in faces) - outline.area) < 1e-5
    assert all(p.is_valid and np.isfinite([t, z]).all() for p, d, t, z in faces)
    if kind == 'vault':
        assert len(faces) >= 3
    else:
        assert len(faces) == {'flat': 1, 'shed': 1, 'hip': 4}.get(kind, 2)
    if kind in ('low', 'gable'):
        for p, d, t, _ in faces:
            assert np.dot(d, axis) * np.sign(p.centroid.coords[0] @ axis) > .97
            assert t == pytest.approx(.1375 if kind == 'low' else .55, abs=.08)
    if kind == 'step':
        assert all(z == 0 for *_, z in faces)


def test_sense_rejects_mismatched_samples_and_drops_nonfinite_vectors():
    from app.services.roof_planes import split_sense
    roof = box(0, 0, 10, 6)
    points = np.mgrid[.1:10:.3, .1:6:.3].reshape(2, -1).T
    slopes = np.tile([.3, .2], (len(points), 1))
    scores = np.ones(len(points))
    with pytest.raises(ValueError):
        split_sense(roof, points, slopes, scores[:-1], scores)
    slopes[::3] = np.nan
    faces = split_sense(roof, points, slopes, scores, scores)
    assert len(faces) == 1
    assert faces[0][2] == pytest.approx(math.hypot(.3, .2))


def test_detail_answer_avoids_an_unused_coarse_fit(monkeypatch):
    from app.services import roof_detail
    m = empty()
    put(m, 120, 100, 180, 200, slope=(.4, 0))
    monkeypatch.setattr(roof_detail, 'available', lambda: True)
    monkeypatch.setattr(roof_detail, 'read_roof', lambda *_: ([], [], .9))
    monkeypatch.setattr(roof_sense, 'split_sense', lambda *_: pytest.fail('Redundant RoofSense fit'))
    req = roof_sense.ReadRequest(image_data_url='', width_m=SIDE, roof=ring(120, 100, 180, 200))
    result = roof_sense.read_picture(np.zeros((N, N, 3), np.uint8), req, maps=lambda *_: m)
    assert result['roof_seen'] == .9 and result['faces'] == []
