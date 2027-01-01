"""Optional close-up serving, proposal geometry and compatibility with old callers."""
import base64
import math

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import Polygon, box

from app.main import app
from app.schemas import RoofFace
from app.services import roof_detail as detail, roof_sense as sense


class Net:
    def __init__(self, roof=9., slopes=(.3, -.2)):
        self.inputs, self.roof, self.slopes = [], roof, slopes

    def setInput(self, value):
        self.inputs.append(value.copy())

    def forward(self):
        out = np.full((1, detail.spec.N_CHANNELS, detail.spec.SIZE, detail.spec.SIZE), -9., np.float32)
        out[:, detail.spec.ROOF] = self.roof
        sign = 1 if len(self.inputs) % 2 else -1
        out[:, detail.spec.SLOPE_X], out[:, detail.spec.SLOPE_Y] = self.slopes[0] * sign, self.slopes[1] * sign
        return out


def install(monkeypatch, tmp_path, net):
    model = tmp_path / 'roofdetail.onnx'
    model.write_bytes(b'standin')
    monkeypatch.setattr(detail, 'MODEL', model)
    monkeypatch.setattr(detail.cv2.dnn, 'readNetFromONNX', lambda _: net)


def request(outline=None):
    outline = outline or [dict(x=40, y=40), dict(x=60, y=40), dict(x=60, y=60), dict(x=40, y=60)]
    return sense.ReadRequest(image_data_url='', width_m=96, roof=outline)


def old_maps(image, width):
    m = np.zeros((320, 320, 8), np.float32)
    m[128:192, 128:192, 0] = 1
    m[..., 4], m[..., 5], m[..., 6] = .3, -.2, 7.
    return m


def test_fixed_gsd_half_turn_and_release(monkeypatch, tmp_path):
    net = Net()
    install(monkeypatch, tmp_path, net)
    image = np.zeros((640, 640, 3), np.uint8)
    image[..., 2] = np.arange(640, dtype=np.uint16)[None] % 251
    maps, origin = detail.read_maps(image, 96, box(40, 40, 50, 50))
    assert maps.shape == (384, 384, 12)
    assert maps[100, 100, 3:5] == pytest.approx((.3, -.2))
    assert len(net.inputs) == 2
    # 640 pixels / 96 metres matches one pixel per 0.15 metres.
    rgb = net.inputs[0][0, 0]
    assert np.median(np.diff(rgb[100, 50:100])) == pytest.approx(1, abs=.01)
    assert sense._net.cache_info().currsize == 0


def test_large_roof_is_tiled(monkeypatch, tmp_path):
    net = Net()
    install(monkeypatch, tmp_path, net)
    maps, _ = detail.read_maps(np.zeros((640, 640, 3), np.uint8), 96, box(10, 10, 72, 30))
    assert len(net.inputs) >= 8
    assert np.isfinite(maps).all()
    assert maps[..., 3].mean() == pytest.approx(.3, abs=1e-5)


@pytest.mark.parametrize('installed', [False, True])
def test_new_and_old_answers_keep_schema_and_arbitrary_direction(monkeypatch, tmp_path, installed):
    if installed:
        install(monkeypatch, tmp_path, Net())
    else:
        monkeypatch.setattr(detail, 'MODEL', tmp_path / 'missing.onnx')
    answer = sense.read_picture(np.zeros((640, 640, 3), np.uint8), request(), maps=old_maps)
    sense.ReadAnswer.model_validate(answer)
    assert answer['roof_kind']['id'] == 'shed'
    assert len(answer['faces']) == 1
    face = answer['faces'][0]
    assert face['tilt_deg'] == pytest.approx(math.degrees(math.atan(math.hypot(.3, .2))), abs=.2)
    assert face['downhill_deg'] == pytest.approx(math.degrees(math.atan2(.3, .2)), abs=.2)


def test_broken_model_falls_back_and_releases(monkeypatch, tmp_path):
    install(monkeypatch, tmp_path, Net())
    def broken(_):
        raise cv2.error('broken file')
    monkeypatch.setattr(detail.cv2.dnn, 'readNetFromONNX', broken)
    answer = sense.read_picture(np.zeros((640, 640, 3), np.uint8), request(), maps=old_maps)
    assert answer['faces'] and any('mô hình cũ' in n for n in answer['notes'])
    sense.ReadAnswer.model_validate(answer)
    assert sense._net.cache_info().currsize == 0


def test_picture_without_roof_does_not_invent_a_plane(monkeypatch, tmp_path):
    install(monkeypatch, tmp_path, Net(roof=-9))
    answer = sense.read_picture(np.zeros((640, 640, 3), np.uint8), request(), maps=lambda *_: np.zeros((320, 320, 8), np.float32))
    assert answer['faces'] == answer['objects'] == []
    assert answer['roof_kind'] is None and answer['roof_height_m'] is None


@pytest.mark.parametrize('outline', [Polygon([(20, 20), (60, 20), (60, 35), (36, 35), (36, 65), (20, 65)]),
                                    Polygon([(48 + 18 * math.cos(a), 48 + 18 * math.sin(a)) for a in np.linspace(0, math.tau, 200, endpoint=False)])])
def test_odd_and_200_point_outline(monkeypatch, tmp_path, outline):
    install(monkeypatch, tmp_path, Net())
    planes, objects, seen = detail.read_roof(np.zeros((640, 640, 3), np.uint8), 96, outline)
    assert planes and not objects and seen > .99
    assert sum(p[0].area for p in planes) == pytest.approx(outline.area, rel=.001)
    if len(outline.exterior.coords) == 201:
        req = request([dict(x=x / 96 * 100, y=y / 96 * 100) for x, y in list(outline.exterior.coords)[:-1]])
        answer = sense.read_picture(np.zeros((640, 640, 3), np.uint8), req, maps=old_maps)
        sense.ReadAnswer.model_validate(answer)
        face = answer['faces'][0]
        RoofFace(id='roundtrip', polygon=[dict(x=p['x'] * .96, y=96 - p['y'] * .96) for p in face['polygon']],
                 tilt_deg=face['tilt_deg'], azimuth_deg=face['downhill_deg'], elevation_m=7 + face['height_above_eave_m'])



def test_touching_objects_separate_by_rim_with_safe_kinds():
    maps = np.zeros((384, 384, 12), np.float32)
    maps[..., detail.spec.ROOF] = 1
    maps[120:135, 120:150, detail.spec.OBJECT] = .9
    maps[120:135, 120:150, detail.spec.RIM] = 1
    maps[121:134, 121:134, detail.spec.RIM] = maps[121:134, 136:149, detail.spec.RIM] = 0
    maps[120:135, 120:150, detail.spec.TANK] = .95
    objects = detail.objects(maps, np.zeros(2), box(10, 10, 40, 40), 57.6)
    assert len(objects) == 2
    assert all(o['kind'] == 'tank' and o['height_assumed'] for o in objects)
    assert all(o['confidence'] >= .6 for o in objects)


def test_endpoint_can_use_detail_without_old_network(monkeypatch, tmp_path):
    install(monkeypatch, tmp_path, Net())
    monkeypatch.setattr(sense, 'MODEL', tmp_path / 'absent.onnx')
    _, jpg = cv2.imencode('.jpg', np.full((64, 64, 3), 120, np.uint8))
    req = request().model_dump()
    req['image_data_url'] = 'data:image/jpeg;base64,' + base64.b64encode(jpg).decode()
    response = TestClient(app).post('/api/map/read', json=req, headers={'X-SolarOpt-Request': '1'})
    assert response.status_code == 200, response.text
    answer = response.json()
    sense.ReadAnswer.model_validate(answer)
    assert answer['roof_height_m'] is None and answer['faces']
