"""Round trips through the HTTP API with an isolated account and real local solvers."""
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from app.main import app


def test_project_design_repair_and_approval_round_trip(authenticated_client):
    client = authenticated_client
    name = "Nhà 12/3 – mái A"
    config = {"project_name": name, "geometry_confirmed": True, "layout_angle_deg": 0}
    obstacle = {"id": "shed", "label": "Kho", "x": 3, "y": 2, "width_m": 4, "depth_m": 4, "height_m": 2}
    draft = {"config": config, "panel": {}, "obstacles": [obstacle]}
    created = client.post("/api/studio/projects", json={"name": name, "draft": draft})
    assert created.status_code == 201
    project = created.json()
    sun = client.post("/api/solar/sun-position", json={"date": "2026-06-15", "hour_local": 10}).json()
    generated = client.post("/api/design/generate", json={**draft, "sun": sun})
    assert generated.status_code == 200
    design = generated.json()
    assert design["panels"]
    assert client.post("/api/design/verify", json={**draft, "design": design, "sun": sun}).json()["valid"]

    updated = {**draft, "config": {**config, "fire_code": True}, "obstacles": [{**obstacle, "top_installable": True}]}
    repair = client.post("/api/design/repair", json={
        "previous_config": config, "previous_design": design, "config": updated["config"], "panel": {},
        "obstacles_before": [obstacle], "obstacles_after": updated["obstacles"], "sun": sun,
    })
    assert repair.status_code == 200, repair.text
    result = repair.json()
    assert result["verification"]["valid"]
    assert set(result["impact"]["changed_input"].split(", ")) == {"obstacle_geometry", "design_rules"}
    final = {**updated, "design": result["design"], "sun": sun}
    electrical = client.post("/api/design/electrical", json=final)
    assert electrical.status_code == 200
    assert electrical.json()["dc_kwp"] == pytest.approx(final["design"]["metrics"]["peak_power_kwp"])
    approved = client.post("/api/projects/approve", json=final)
    assert approved.status_code == 200, approved.text
    saved = client.put(f"/api/studio/projects/{project['id']}", json={"revision": project["revision"], "draft": final})
    assert saved.status_code == 200 and saved.json()["revision"] == 2
    assert client.get(f"/api/studio/projects/{project['id']}").json()["draft"] == final
    assert client.get("/api/account/usage").json()["used"]["projects"] == 1
    versions = f"/api/projects/{quote(name, safe='')}/versions"
    history = client.get(versions)
    assert history.status_code == 200
    assert [v["version_label"] for v in history.json()] == ["approved", "repair", "design"]
    for version in history.json():
        detail = client.get(f"{versions}/{version['id']}")
        assert detail.status_code == 200
        assert detail.json()["payload"]["sun"] == sun


@pytest.mark.parametrize("invalid", [{"latitude": 91}, {"longitude": -181}, {"timezone": "Asia/UnknownCity"}])
def test_sun_position_rejects_invalid_site_or_timezone(invalid):
    client = TestClient(app, raise_server_exceptions=False)
    response = client.post("/api/solar/sun-position", json={"date": "2026-06-15", "hour_local": 10, **invalid})
    assert response.status_code == 422


def test_validation_rejects_ambiguous_obstacle_ids():
    item = {"id": "tank", "x": 1, "y": 1}
    body = {"config": {}, "panel": {}, "obstacles": [item, {**item, "x": 3}]}
    assert TestClient(app).post("/api/projects/validate", json=body).status_code == 422
