import time
import uuid

import pytest
from fastapi.testclient import TestClient

from app import database
from app.main import app

PASSWORD = "correct-horse-battery"
VALID_THUMB = "data:image/png;base64,iVBORw0KGgo="


def sample_draft(name="Nhà anh Minh", obstacles=None):
    return {
        "config": {"project_name": name, "roof_width_m": 10, "roof_height_m": 8, "latitude": 10.78, "longitude": 106.7},
        "panel": {"manufacturer": "LONGi", "model": "Hi-MO 6 580W", "power_w": 580},
        "obstacles": [] if obstacles is None else obstacles,
        "sample": False,
    }


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("SOLAROPT_DB_PATH", str(tmp_path / "projects.db"))
    database.init_db()
    return TestClient(app, headers={"X-SolarOpt-Request": "1"})


def new_client():
    return TestClient(app, headers={"X-SolarOpt-Request": "1"})


def register(client, email="owner@example.com"):
    response = client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    return response.json()


def create_one(client, **overrides):
    body = {
        "name": "Nhà anh Minh",
        "place": "Thủ Đức, TP.HCM",
        "latitude": 10.85,
        "longitude": 106.76,
        "summary": {"panels": 12, "kwp": 6.96},
        "draft": sample_draft(),
        "thumb": VALID_THUMB,
        **overrides,
    }
    return client.post("/api/studio/projects", json=body)


def test_unauthenticated_and_csrf_guards(client):
    assert client.get("/api/studio/projects").status_code == 401
    assert create_one(client).status_code == 401
    pid = str(uuid.uuid4())
    assert client.get(f"/api/studio/projects/{pid}").status_code == 401
    assert client.put(f"/api/studio/projects/{pid}", json={"revision": 1, "name": "A"}).status_code == 401
    assert client.post(f"/api/studio/projects/{pid}/duplicate").status_code == 401
    assert client.delete(f"/api/studio/projects/{pid}").status_code == 401

    register(client)
    # Write routes require X-SolarOpt-Request: 1.
    bare = TestClient(app)
    bare.cookies.set("solaropt_session", client.cookies.get("solaropt_session"))
    assert bare.post("/api/studio/projects", json={"name": "A", "draft": sample_draft()}).status_code == 403


def test_create_list_get_and_update_with_revision_conflict(client):
    register(client)
    first = create_one(client, name="Mái xưởng A")
    assert first.status_code == 201, first.text
    p1 = first.json()
    assert p1["revision"] == 1 and p1["status"] == "draft" and p1["archived"] is False
    assert p1["draft"]["config"]["roof_width_m"] == 10
    assert first.headers["cache-control"] == "private, no-store"

    # Second project edited later must appear first in list (and list omits draft).
    second = create_one(client, name="Mái nhà B")
    assert second.status_code == 201
    p2 = second.json()
    with database.connect() as conn:
        conn.execute("UPDATE studio_projects SET updated_at=? WHERE id=?", (p1["updated_at"] - 10, p1["id"]))

    listed = client.get("/api/studio/projects")
    assert listed.status_code == 200
    items = listed.json()["projects"]
    assert [p["id"] for p in items] == [p2["id"], p1["id"]]
    assert all("draft" not in p for p in items)

    fetched = client.get(f"/api/studio/projects/{p1['id']}")
    assert fetched.status_code == 200 and fetched.json()["draft"] == sample_draft()

    # Valid update increments revision.
    updated = client.put(
        f"/api/studio/projects/{p1['id']}",
        json={"revision": 1, "name": "Mái xưởng A2", "status": "quoted", "summary": {"panels": 16}},
    )
    assert updated.status_code == 200
    u = updated.json()
    assert u["revision"] == 2 and u["name"] == "Mái xưởng A2" and u["status"] == "quoted"
    assert u["summary"] == {"panels": 16}

    # Stale revision returns 409 with Vietnamese detail and current X-Project-Revision header.
    stale = client.put(f"/api/studio/projects/{p1['id']}", json={"revision": 1, "name": "Ghi đè"})
    assert stale.status_code == 409
    assert stale.headers["x-project-revision"] == "2"
    assert isinstance(stale.json()["detail"], str) and stale.json()["detail"]

    # Saving projects does not consume billing quota.
    assert client.get("/api/account/usage").json()["used"]["projects"] == 0


def test_isolation_between_users_and_id_collision(client):
    alice = new_client()
    bob = new_client()
    register(alice, "alice@example.com")
    register(bob, "bob@example.com")

    shared_id = str(uuid.uuid4())
    created = create_one(alice, id=shared_id, name="Dự án Alice")
    assert created.status_code == 201

    # Re-sending same id by same owner is idempotent (returns existing, no extra row).
    replay = create_one(alice, id=shared_id, name="Tên khác khi gửi lại")
    assert replay.status_code == 201
    assert replay.json()["id"] == shared_id and replay.json()["name"] == "Dự án Alice"
    assert len(alice.get("/api/studio/projects").json()["projects"]) == 1

    # Another user cannot see, edit, duplicate or delete Alice's project (404, never 403).
    assert bob.get("/api/studio/projects").json()["projects"] == []
    assert bob.get(f"/api/studio/projects/{shared_id}").status_code == 404
    put_other = bob.put(f"/api/studio/projects/{shared_id}", json={"revision": 99, "name": "Hack"})
    assert put_other.status_code == 404 and "x-project-revision" not in put_other.headers
    assert bob.post(f"/api/studio/projects/{shared_id}/duplicate").status_code == 404
    assert bob.delete(f"/api/studio/projects/{shared_id}").status_code == 404

    # Reusing another user's id returns 409.
    assert create_one(bob, id=shared_id, name="Chiếm mã").status_code == 409


def test_paid_team_shares_projects_and_outsiders_get_404(client):
    boss = new_client()
    eng = new_client()
    outsider = new_client()
    admin = new_client()
    register(boss, "boss@example.com")
    register(eng, "eng@example.com")
    register(outsider, "outsider@example.com")
    register(admin, "admin@example.com")
    with database.connect() as conn:
        conn.execute("UPDATE users SET role='admin' WHERE email='admin@example.com'")

    team = boss.post("/api/team", json={"name": "Đội Nắng"}).json()
    assert admin.post(f"/api/admin/teams/{team['id']}/plan", json={"plan": "team", "periods": 1}).status_code == 200
    assert boss.post("/api/team/members", json={"email": "eng@example.com"}).status_code == 201

    proj = create_one(boss, name="Nhà máy Nhóm").json()
    assert proj["owner"] == f"o:{team['id']}"
    assert [p["id"] for p in eng.get("/api/studio/projects").json()["projects"]] == [proj["id"]]
    assert eng.get(f"/api/studio/projects/{proj['id']}").status_code == 200
    assert eng.put(f"/api/studio/projects/{proj['id']}", json={"revision": 1, "status": "signed"}).json()["revision"] == 2
    assert outsider.get(f"/api/studio/projects/{proj['id']}").status_code == 404

    # After leaving the team, the member loses access to team projects.
    assert eng.post("/api/team/leave").status_code == 200
    assert eng.get(f"/api/studio/projects/{proj['id']}").status_code == 404


def test_duplicate_archive_and_delete_preserves_history(client):
    user = register(client)
    orig = create_one(client, name="Kho Long An", status="signed").json()
    version_id = database.save_version("Kho Long An", "approved", "Đã duyệt", {"config": {"project_name": "Kho Long An"}}, user_id=user["id"])

    dup = client.post(f"/api/studio/projects/{orig['id']}/duplicate")
    assert dup.status_code == 201
    copy = dup.json()
    assert copy["id"] != orig["id"]
    assert copy["name"] == "Kho Long An · bản sao"
    assert copy["status"] == "draft" and copy["revision"] == 1 and copy["archived"] is False
    assert copy["draft"] == orig["draft"]

    # Deleting before archiving is rejected with 409.
    assert client.delete(f"/api/studio/projects/{orig['id']}").status_code == 409

    # Archive, confirm it still appears in list, then delete.
    archived = client.put(f"/api/studio/projects/{orig['id']}", json={"revision": 1, "archived": True})
    assert archived.status_code == 200 and archived.json()["archived"] is True
    listed_ids = {p["id"]: p["archived"] for p in client.get("/api/studio/projects").json()["projects"]}
    assert listed_ids[orig["id"]] is True

    deleted = client.delete(f"/api/studio/projects/{orig['id']}")
    assert deleted.status_code == 200
    assert client.get(f"/api/studio/projects/{orig['id']}").status_code == 404

    # Approved version in history must remain untouched.
    assert database.get_version("Kho Long An", version_id, user["id"]) is not None


def test_validation_sizes_and_owner_limit(client):
    user = register(client)

    # Empty / whitespace / overly long names.
    assert create_one(client, name="").status_code == 422
    assert create_one(client, name="   ").status_code == 422
    assert create_one(client, name="a" * 81).status_code == 422

    # Invalid thumb formats (remote URL, SVG, bad base64).
    for bad in ("https://example.com/a.png", "data:image/svg+xml;base64,PHN2Zz4=", "data:image/png;base64,!!!"):
        assert create_one(client, thumb=bad).status_code == 422

    # Invalid draft structures (missing config/panel, >100 obstacles).
    assert create_one(client, draft={"panel": {}, "obstacles": []}).status_code == 422
    assert create_one(client, draft={"config": {}, "obstacles": []}).status_code == 422
    assert create_one(client, draft={"config": {}, "panel": {}, "obstacles": [{}] * 101}).status_code == 422

    # Oversized summary (>4 KB), thumb (>160 KB), and draft (>3 MB) return 413.
    assert create_one(client, summary={"note": "x" * 5000}).status_code == 413
    assert create_one(client, thumb="data:image/png;base64," + "A" * (160 * 1024 + 4)).status_code == 413
    huge_draft = sample_draft()
    huge_draft["config"]["blob"] = "a" * (3 * 1024 * 1024 + 16)
    assert create_one(client, draft=huge_draft).status_code == 413

    # Owner limit of 300 projects returns 409.
    now = int(time.time())
    owner = f"u:{user['id']}"
    with database.connect() as conn:
        conn.executemany(
            "INSERT INTO studio_projects(id, owner, name, place, status, archived, created_at, updated_at, revision, summary, draft) "
            "VALUES(?, ?, ?, '', 'draft', 0, ?, ?, 1, '{}', '{\"config\":{},\"panel\":{},\"obstacles\":[]}')",
            [(str(uuid.uuid4()), owner, f"P {i}", now, now) for i in range(300)],
        )
    over = create_one(client, name="Dự án thứ 301")
    assert over.status_code == 409 and "300" in over.json()["detail"]


def test_post_replay_after_update_returns_current_version(client):
    register(client)
    pid = str(uuid.uuid4())
    created = create_one(client, id=pid, name="Bản gốc", place="Quận 1", status="draft", draft=sample_draft("Bản gốc"))
    assert created.status_code == 201
    assert created.json()["revision"] == 1

    # Modify the project on the server (name, place, status, archived, summary, draft).
    modified_draft = sample_draft("Bản đã sửa", obstacles=[{"id": "o1", "label": "Ống khói"}])
    updated = client.put(
        f"/api/studio/projects/{pid}",
        json={
            "revision": 1,
            "name": "Bản đã sửa",
            "place": "Thủ Đức",
            "status": "quoted",
            "archived": True,
            "summary": {"panels": 24, "kwp": 13.92},
            "draft": modified_draft,
        },
    )
    assert updated.status_code == 200
    current = updated.json()
    assert current["revision"] == 2

    # Re-posting the same id (including uppercase UUID) with stale payload must return the current
    # server version without overwriting it or creating a duplicate row.
    for replay_id in (pid, pid.upper()):
        replay = create_one(
            client,
            id=replay_id,
            name="Bản gốc gửi lại",
            place="Quận 1",
            status="draft",
            archived=False,
            summary={"panels": 1},
            draft=sample_draft("Bản gốc gửi lại"),
        )
        assert replay.status_code == 201
        body = replay.json()
        assert body["id"] == pid
        assert body["revision"] == 2
        assert body["name"] == "Bản đã sửa"
        assert body["place"] == "Thủ Đức"
        assert body["status"] == "quoted"
        assert body["archived"] is True
        assert body["summary"] == {"panels": 24, "kwp": 13.92}
        assert body["draft"] == modified_draft

    # Confirm DB state was untouched and only one project exists.
    fetched = client.get(f"/api/studio/projects/{pid}").json()
    assert fetched["revision"] == 2 and fetched["name"] == "Bản đã sửa" and fetched["draft"] == modified_draft
    assert len(client.get("/api/studio/projects").json()["projects"]) == 1
