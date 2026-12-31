from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import compute, database, main
from app.schemas import DesignMetrics, DesignResult, PanelSpec, Point, ProjectConfig, RectObstacle, RoofFace
from app.services.advisor.models import AdvisorRequest, Customer
from app.services.whatif import engine, jobs, sol
from app.services.whatif.models import Change, Idea, Outcome, Tested as IdeaResult

PASSWORD = "correct-horse-battery"


@pytest.fixture(autouse=True)
def isolated_whatif(tmp_path, monkeypatch):
    """Isolate every test to a temp SQLite DB with no live AI credentials."""
    for name in (
        "WHATIF_BASE_URL",
        "WHATIF_API_KEY",
        "WHATIF_MODEL",
        "WHATIF_DAILY_CALLS",
        "WHATIF_REASONING_EFFORT",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SOLAROPT_DB_PATH", str(tmp_path / "whatif_jobs.db"))
    database.init_db()
    yield
    with jobs._cond:
        for task in list(jobs._queue):
            task.cancel_event.set()
        jobs._queue.clear()
        for ev in list(jobs._cancel_events.values()):
            ev.set()
        deadline = time.monotonic() + 2.0
        while jobs._running_job_id is not None and time.monotonic() < deadline:
            jobs._cond.wait(timeout=max(0.01, deadline - time.monotonic()))


def new_client() -> TestClient:
    return TestClient(main.app, headers={"X-SolarOpt-Request": "1"})


def register(client: TestClient, email: str = "owner@example.com") -> dict[str, Any]:
    res = client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    assert res.status_code == 201, res.text
    return res.json()


def make_request(
    *,
    project_name: str = "Nhà anh Minh",
    latitude: float = 10.7769,
    obstacles: list[RectObstacle] | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    cfg = ProjectConfig(
        project_name=project_name,
        latitude=latitude,
        roof_width_m=12,
        roof_height_m=9,
        north_rotation_deg=0,
        roof_faces=[
            RoofFace(
                id="f1",
                label="Mái chính",
                polygon=[Point(x=0, y=0), Point(x=12, y=0), Point(x=12, y=9), Point(x=0, y=9)],
                elevation_m=6,
                tilt_deg=0,
                azimuth_deg=180,
            )
        ],
        geometry_confirmed=True,
    )
    if obstacles is None:
        obstacles = [
            RectObstacle(
                id="tank-1",
                label="Bồn nước inox",
                kind="tank",
                scope="roof",
                x=6.0,
                y=4.0,
                width_m=1.5,
                depth_m=1.5,
                height_m=1.8,
            ),
            RectObstacle(
                id="stair-1",
                label="Tum thang",
                kind="stair",
                scope="roof",
                x=0.5,
                y=6.5,
                width_m=2.5,
                depth_m=2.0,
                height_m=2.7,
            ),
        ]
    req = AdvisorRequest(
        config=cfg,
        panel=PanelSpec(),
        obstacles=obstacles,
        need="min_cost",
        customer=Customer(monthly_bill_vnd=3_200_000, daytime_share_pct=40, budget_vnd=100_000_000),
        use_llm=use_llm,
    )
    return req.model_dump()


def base_outcome() -> Outcome:
    return Outcome(
        panel_count=10,
        peak_power_kwp=5.8,
        annual_energy_kwh=8_500,
        shading_loss_pct=4.2,
        investment_vnd=69_600_000,
        annual_saving_vnd=21_000_000,
        payback_years=3.6,
        npv_vnd=140_000_000,
    )


def ok_tested(
    idea_id: str,
    *,
    delta_panels: int = 2,
    delta_energy: float = 1_700,
    net_low: float = 20_000_000,
    net_high: float = 22_000_000,
    moved_to: dict[str, tuple[float, float]] | None = None,
    reason: str = "",
) -> IdeaResult:
    return IdeaResult(
        idea_id=idea_id,
        status="ok",
        reason=reason,
        outcome=Outcome(
            panel_count=10 + delta_panels,
            peak_power_kwp=round((10 + delta_panels) * 0.58, 2),
            annual_energy_kwh=8_500 + delta_energy,
            shading_loss_pct=2.0,
            investment_vnd=83_520_000,
            annual_saving_vnd=25_200_000,
            payback_years=3.5,
            npv_vnd=164_000_000,
        ),
        delta_panels=delta_panels,
        delta_energy_kwh=delta_energy,
        delta_saving_vnd=4_200_000,
        delta_npv_vnd=24_000_000,
        net_low_vnd=net_low,
        net_high_vnd=net_high,
        moved_to=moved_to or {},
    )


def wait_until_terminal(client: TestClient, job_id: str, timeout: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = client.get(f"/api/whatif/jobs/{job_id}")
        assert res.status_code == 200, res.text
        data = res.json()
        if data["status"] in ("done", "failed", "cancelled"):
            return data
        time.sleep(0.01)
    raise AssertionError(f"Job {job_id} did not finish within {timeout}s")


def wait_worker_clear(job_id: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    with jobs._cond:
        while (job_id in jobs._cancel_events or jobs._running_job_id == job_id) and time.monotonic() < deadline:
            jobs._cond.wait(timeout=max(0.01, deadline - time.monotonic()))
        if job_id in jobs._cancel_events or jobs._running_job_id == job_id:
            raise AssertionError(f"Worker did not release job {job_id} within {timeout}s")


def fake_design_result() -> DesignResult:
    return DesignResult(
        panels=[],
        metrics=DesignMetrics(
            panel_count=0,
            peak_power_kwp=0.0,
            annual_energy_kwh=0.0,
            annual_energy_mwh=0.0,
            estimated_cost_vnd=0.0,
            average_shading_loss_pct=0.0,
            roof_utilization_pct=0.0,
        ),
        solver_status="OPTIMAL",
    )


def test_full_lifecycle_progress_quotas_privacy_and_retention(monkeypatch):
    turn1_entered = threading.Event()
    turn1_release = threading.Event()
    idea1_done = threading.Event()
    idea2_release = threading.Event()
    turn2_entered = threading.Event()
    turn2_release = threading.Event()

    turn1 = {
        "ideas": [
            {
                "id": "N1",
                "title": "Dời bồn nước sang góc Bắc",
                "changes": [{"kind": "move_obstacle", "obstacle_id": "v1"}],
                "evidence": "Ống mềm dễ dời.",
                "who": "Chủ nhà",
                "cost_low_vnd": 2_000_000,
                "cost_high_vnd": 4_000_000,
                "doubt": "Kiểm tra đường ống.",
            },
            {
                "id": "N2",
                "title": "Chuyển máy giặt sang buổi trưa",
                "changes": [{"kind": "load_shift", "shift_kwh_year": 1_000}],
                "evidence": "Giặt tối nhiều.",
                "who": "Chủ nhà",
                "cost_low_vnd": 0,
                "cost_high_vnd": 300_000,
                "doubt": "Xác nhận lịch sinh hoạt.",
            },
        ],
        "questions": ["Có khóa van riêng không?"],
    }
    turn2 = {
        "picks": [
            {
                "idea_id": "N1",
                "pitch": "Dời bồn nước giúp thêm 2 tấm (+1.700 kWh/năm), lãi ròng 20 đến 22 triệu đ.",
                "refs": ["N1.delta_panels"],
            }
        ],
        "questions": [],
    }

    class StagedClient:
        model = "fake-sol"

        def __init__(self):
            self.calls = 0

        def chat(self, messages, tools=None, json_mode=False):
            self.calls += 1
            if self.calls == 1:
                turn1_entered.set()
                turn1_release.wait(5)
                return {"content": json.dumps(turn1, ensure_ascii=False)}
            turn2_entered.set()
            turn2_release.wait(5)
            return {"content": json.dumps(turn2, ensure_ascii=False)}

    def fake_run(req, ideas, *, time_budget_s=150, around=None, on_progress=None):
        assert time_budget_s == jobs.BACKGROUND_TIME_BUDGET_S
        base = base_outcome()
        out = []
        for idx, idea in enumerate(ideas, 1):
            if around is not None:
                with around():
                    res = ok_tested(idea.id, net_low=20_000_000 - (idx - 1) * 5_000_000, net_high=22_000_000 - (idx - 1) * 5_000_000)
            else:
                res = ok_tested(idea.id)
            out.append(res)
            if on_progress is not None:
                on_progress(idx, len(ideas))
            if idx == 1:
                idea1_done.set()
                idea2_release.wait(5)
        return base, out

    monkeypatch.setattr(sol, "sol_client", lambda: StagedClient())
    monkeypatch.setattr(engine, "run_ideas", fake_run)
    monkeypatch.setattr(engine, "combine", lambda req, ideas, base: ok_tested("GOP", delta_panels=3, delta_energy=2_500))

    # Insert an 8-day-old job to verify cleanup on new job creation.
    old_ts = time.time() - 8 * 86400
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO whatif_jobs(id, owner, status, ideas_done, ideas_total, report_json, error, created_at, updated_at) "
            "VALUES('expired-old-job', 'u:999', 'done', 0, 0, NULL, '', ?, ?)",
            (old_ts, old_ts),
        )

    client = new_client()
    register(client, "life@example.com")
    secret_notes = "Ghi chép riêng tư cực mật của gia đình anh Minh."

    try:
        created = client.post(
            "/api/whatif/jobs",
            json={"request": make_request(), "field_notes": secret_notes, "use_llm": True},
        )
        assert created.status_code == 202, created.text
        assert created.headers.get("cache-control") == "private, no-store"
        job_id = created.json()["id"]
        assert len(job_id) >= 16

        # Old >7d row was pruned when creating the new job.
        with database.connect() as conn:
            assert conn.execute("SELECT 1 FROM whatif_jobs WHERE id='expired-old-job'").fetchone() is None

        assert turn1_entered.wait(5)
        s1 = client.get(f"/api/whatif/jobs/{job_id}")
        assert s1.status_code == 200 and s1.headers.get("cache-control") == "private, no-store"
        assert s1.json()["status"] == "thinking"

        turn1_release.set()
        assert idea1_done.wait(5)
        s2 = client.get(f"/api/whatif/jobs/{job_id}").json()
        assert s2["status"] == "computing" and s2["ideas_done"] == 1 and s2["ideas_total"] == 2

        idea2_release.set()
        assert turn2_entered.wait(5)
        s3 = client.get(f"/api/whatif/jobs/{job_id}").json()
        assert s3["status"] == "choosing" and s3["ideas_done"] == 2 and s3["ideas_total"] == 2

        turn2_release.set()
        final = wait_until_terminal(client, job_id)
        assert final["status"] == "done"
        assert final["error"] == ""
        assert final["ideas_done"] == 2 and final["ideas_total"] == 2
        assert final["report"]["mode"] == "llm"
        assert final["report"]["calls"] == 2
        assert len(final["report"]["picks"]) == 1
        assert final["elapsed_s"] >= 0

        # Ensure field_notes are never persisted in whatif_jobs.
        with database.connect() as conn:
            row = conn.execute("SELECT * FROM whatif_jobs WHERE id=?", (job_id,)).fetchone()
            assert secret_notes not in " ".join(str(v) for v in row)

        # Quotas recorded: 1 project + 1 AI read.
        usage = client.get("/api/account/usage").json()
        assert usage["used"]["projects"] == 1
        assert usage["used"]["ai_reads"] == 1
    finally:
        turn1_release.set()
        idea2_release.set()
        turn2_release.set()


def test_owner_isolation_returns_404_for_other_user_and_guest(monkeypatch):
    monkeypatch.setattr(sol, "sol_client", lambda: None)
    monkeypatch.setattr(engine, "run_ideas", lambda req, ideas, **kw: (base_outcome(), [ok_tested(i.id) for i in ideas]))

    alice = new_client()
    bob = new_client()
    guest = new_client()
    register(alice, "alice@example.com")
    register(bob, "bob@example.com")

    created = alice.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": False})
    assert created.status_code == 202
    job_id = created.json()["id"]
    done = wait_until_terminal(alice, job_id)
    assert done["status"] == "done"

    assert bob.get(f"/api/whatif/jobs/{job_id}").status_code == 404
    assert bob.post(f"/api/whatif/jobs/{job_id}/cancel").status_code == 404
    assert guest.get(f"/api/whatif/jobs/{job_id}").status_code == 404
    assert guest.post(f"/api/whatif/jobs/{job_id}/cancel").status_code == 404
    assert alice.get("/api/whatif/jobs/does-not-exist").status_code == 404


def test_guest_runs_rules_without_calling_ai(monkeypatch):
    def fail_ai():
        pytest.fail("Guest job must never call sol_client")

    monkeypatch.setattr(sol, "sol_client", fail_ai)
    monkeypatch.setattr(engine, "run_ideas", lambda req, ideas, **kw: (base_outcome(), [ok_tested(i.id) for i in ideas]))

    guest = new_client()
    created = guest.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": True})
    assert created.status_code == 202, created.text
    job_id = created.json()["id"]
    final = wait_until_terminal(guest, job_id)
    assert final["status"] == "done"
    assert final["report"]["mode"] == "rules"
    assert final["report"]["calls"] == 0
    assert "Đăng nhập" in final["report"]["notice"]


def test_one_active_job_per_owner_returns_409(monkeypatch):
    entered = threading.Event()
    release = threading.Event()

    def slow_run(req, ideas, **kw):
        entered.set()
        release.wait(5)
        return base_outcome(), [ok_tested(i.id) for i in ideas]

    monkeypatch.setattr(sol, "sol_client", lambda: None)
    monkeypatch.setattr(engine, "run_ideas", slow_run)

    client = new_client()
    register(client, "single@example.com")
    try:
        first = client.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": False})
        assert first.status_code == 202
        assert entered.wait(5)

        dup = client.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": False})
        assert dup.status_code == 409
        assert "đang chạy" in dup.json()["detail"].lower()
    finally:
        release.set()

    wait_until_terminal(client, first.json()["id"])
    # After completion, owner may submit again.
    again = client.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": False})
    assert again.status_code == 202
    wait_until_terminal(client, again.json()["id"])


def test_queue_full_returns_429(monkeypatch):
    first_entered = threading.Event()
    release = threading.Event()

    def blocked_run(req, ideas, **kw):
        first_entered.set()
        release.wait(5)
        return base_outcome(), [ok_tested(i.id) for i in ideas]

    monkeypatch.setattr(sol, "sol_client", lambda: None)
    monkeypatch.setattr(engine, "run_ideas", blocked_run)

    clients = [new_client() for _ in range(7)]
    for idx, c in enumerate(clients):
        register(c, f"q{idx}@example.com")

    queued_ids: list[tuple[TestClient, str]] = []
    first_id = ""
    try:
        r0 = clients[0].post("/api/whatif/jobs", json={"request": make_request(), "use_llm": False})
        assert r0.status_code == 202
        first_id = r0.json()["id"]
        assert first_entered.wait(5)

        # Fill all 5 queue slots from distinct owners.
        for c in clients[1:6]:
            r = c.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": False})
            assert r.status_code == 202, r.text
            queued_ids.append((c, r.json()["id"]))

        # 6th queued item exceeds MAX_QUEUE (5) -> 429.
        overflow = clients[6].post("/api/whatif/jobs", json={"request": make_request(), "use_llm": False})
        assert overflow.status_code == 429
        assert overflow.json()["detail"]
    finally:
        for c, jid in queued_ids:
            c.post(f"/api/whatif/jobs/{jid}/cancel")
        if first_id:
            clients[0].post(f"/api/whatif/jobs/{first_id}/cancel")
        release.set()
        if first_id:
            wait_worker_clear(first_id)


def test_cancel_while_waiting_on_ai_is_immediate_and_never_overwritten(monkeypatch):
    turn1_entered = threading.Event()
    turn1_release = threading.Event()
    engine_called = []

    class SlowTurn1Client:
        model = "fake-sol"

        def chat(self, messages, tools=None, json_mode=False):
            turn1_entered.set()
            turn1_release.wait(5)
            return {
                "content": json.dumps(
                    {
                        "ideas": [
                            {
                                "id": "N1",
                                "title": "Dời bồn nước",
                                "changes": [{"kind": "move_obstacle", "obstacle_id": "v1"}],
                                "evidence": "Ống mềm.",
                                "cost_low_vnd": 1_000_000,
                                "cost_high_vnd": 2_000_000,
                            }
                        ],
                        "questions": [],
                    },
                    ensure_ascii=False,
                )
            }

    def track_run(req, ideas, **kw):
        engine_called.append(True)
        return base_outcome(), [ok_tested(i.id) for i in ideas]

    monkeypatch.setattr(sol, "sol_client", lambda: SlowTurn1Client())
    monkeypatch.setattr(engine, "run_ideas", track_run)

    client = new_client()
    register(client, "cancel@example.com")
    try:
        created = client.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": True})
        assert created.status_code == 202
        job_id = created.json()["id"]
        assert turn1_entered.wait(5)

        cancelled = client.post(f"/api/whatif/jobs/{job_id}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
    finally:
        turn1_release.set()

    wait_worker_clear(job_id)
    after = client.get(f"/api/whatif/jobs/{job_id}").json()
    assert after["status"] == "cancelled"
    assert after["report"] is None
    assert engine_called == []
    # Cancelled job did not charge AI or project quota.
    usage = client.get("/api/account/usage").json()
    assert usage["used"]["ai_reads"] == 0
    assert usage["used"]["projects"] == 0


def test_cancel_during_turn2_ai_does_not_overwrite_with_done(monkeypatch):
    turn2_entered = threading.Event()
    turn2_release = threading.Event()

    class SlowTurn2Client:
        model = "fake-sol"

        def __init__(self):
            self.n = 0

        def chat(self, messages, tools=None, json_mode=False):
            self.n += 1
            if self.n == 1:
                return {
                    "content": json.dumps(
                        {
                            "ideas": [
                                {
                                    "id": "N1",
                                    "title": "Dời bồn nước",
                                    "changes": [{"kind": "move_obstacle", "obstacle_id": "v1"}],
                                    "evidence": "Ống mềm.",
                                    "cost_low_vnd": 1_000_000,
                                    "cost_high_vnd": 2_000_000,
                                }
                            ],
                            "questions": [],
                        },
                        ensure_ascii=False,
                    )
                }
            turn2_entered.set()
            turn2_release.wait(5)
            return {
                "content": json.dumps(
                    {
                        "picks": [
                            {
                                "idea_id": "N1",
                                "pitch": "Dời bồn nước thêm 2 tấm (+1.700 kWh/năm), lãi ròng 20 đến 22 triệu đ.",
                                "refs": ["N1.delta_panels"],
                            }
                        ],
                        "questions": [],
                    },
                    ensure_ascii=False,
                )
            }

    monkeypatch.setattr(sol, "sol_client", lambda: SlowTurn2Client())
    monkeypatch.setattr(engine, "run_ideas", lambda req, ideas, **kw: (base_outcome(), [ok_tested(i.id) for i in ideas]))

    client = new_client()
    register(client, "cancel2@example.com")
    try:
        created = client.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": True})
        assert created.status_code == 202
        job_id = created.json()["id"]
        assert turn2_entered.wait(5)

        cancelled = client.post(f"/api/whatif/jobs/{job_id}/cancel")
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    finally:
        turn2_release.set()

    wait_worker_clear(job_id)
    after = client.get(f"/api/whatif/jobs/{job_id}").json()
    assert after["status"] == "cancelled"
    assert after["report"] is None
    assert client.get("/api/account/usage").json()["used"]["ai_reads"] == 0


def test_server_restart_marks_in_flight_jobs_failed():
    client = new_client()
    user = register(client, "restart@example.com")
    owner = f"u:{user['id']}"
    now = time.time()
    statuses = ["queued", "thinking", "computing", "choosing", "done", "cancelled"]
    with database.connect() as conn:
        for st in statuses:
            conn.execute(
                "INSERT INTO whatif_jobs(id, owner, status, ideas_done, ideas_total, report_json, error, created_at, updated_at) "
                "VALUES(?, ?, ?, 0, 0, NULL, '', ?, ?)",
                (f"job-{st}", owner, st, now, now),
            )

    database.init_db()

    for st in ("queued", "thinking", "computing", "choosing"):
        data = client.get(f"/api/whatif/jobs/job-{st}").json()
        assert data["status"] == "failed"
        assert data["error"] == "Máy chủ vừa khởi động lại, việc này bị dừng giữa chừng. Bấm chạy lại."
    assert client.get("/api/whatif/jobs/job-done").json()["status"] == "done"
    assert client.get("/api/whatif/jobs/job-cancelled").json()["status"] == "cancelled"


def test_unexpected_worker_error_hides_details_and_next_job_succeeds(monkeypatch):
    monkeypatch.setenv("WHATIF_API_KEY", "sk-secret-do-not-expose-12345")
    monkeypatch.setattr(sol, "sol_client", lambda: None)

    calls = [0]

    def flaky_run(req, ideas, **kw):
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError("crash in /var/app/secret.py with sk-secret-do-not-expose-12345")
        return base_outcome(), [ok_tested(i.id) for i in ideas]

    monkeypatch.setattr(engine, "run_ideas", flaky_run)

    client = new_client()
    register(client, "err@example.com")

    r1 = client.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": False})
    assert r1.status_code == 202
    j1 = wait_until_terminal(client, r1.json()["id"])
    assert j1["status"] == "failed"
    assert j1["report"] is None
    assert j1["error"]
    for leaked in ("sk-secret", "/var/app/secret.py", "RuntimeError", "Traceback"):
        assert leaked not in j1["error"]

    # Worker thread survived and completes the next job normally.
    r2 = client.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": False})
    assert r2.status_code == 202
    j2 = wait_until_terminal(client, r2.json()["id"])
    assert j2["status"] == "done" and j2["report"] is not None


def test_obstacle_aliasing_uuid_duplicate_labels_moved_to_and_jargon(monkeypatch):
    uid_tank1 = "550e8400-e29b-41d4-a716-446655440001"
    uid_tank2 = "550e8400-e29b-41d4-a716-446655440002"
    uid_stair = "550e8400-e29b-41d4-a716-446655440003"
    obstacles = [
        RectObstacle(id=uid_tank1, label="Bồn nước", kind="tank", scope="roof", x=2.0, y=2.0, width_m=1.2, depth_m=1.2, height_m=1.6),
        RectObstacle(id=uid_tank2, label="Bồn nước", kind="tank", scope="roof", x=6.0, y=4.0, width_m=1.2, depth_m=1.2, height_m=1.6),
        RectObstacle(id=uid_stair, label="Tum thang", kind="stair", scope="roof", x=0.5, y=6.5, width_m=2.0, depth_m=2.0, height_m=2.6),
    ]

    # Verify collision avoidance when an obstacle already uses id="v1".
    colliding_req = AdvisorRequest.model_validate(
        make_request(
            obstacles=[
                RectObstacle(id="v1", label="Dàn nóng", kind="ac", scope="roof", x=2.0, y=2.0, width_m=1.0, depth_m=0.8, height_m=0.9),
                RectObstacle(id=uid_tank1, label="Bồn nước", kind="tank", scope="roof", x=6.0, y=4.0, width_m=1.2, depth_m=1.2, height_m=1.6),
            ]
        )
    )
    aliased_col, col_map = jobs.prepare_aliases(jobs.Dossier(request=colliding_req, field_notes="", photos=[]))
    assert len({a.short_id for a in col_map}) == 2
    assert "v1" not in {a.short_id for a in col_map}
    assert {o.id for o in aliased_col.request.obstacles} == {a.short_id for a in col_map}

    sent_prompts: list[str] = []

    class AliasClient:
        model = "fake-sol"

        def __init__(self):
            self.n = 0

        def chat(self, messages, tools=None, json_mode=False):
            self.n += 1
            sent_prompts.append(str(messages[1]["content"]))
            if self.n == 1:
                return {
                    "content": json.dumps(
                        {
                            "ideas": [
                                {
                                    "id": "N1",
                                    "title": "Dời vật v2 và đổi sang tilted_rack",
                                    "changes": [
                                        {"kind": "move_obstacle", "obstacle_id": "v2"},
                                        {"kind": "mounting", "mounting": "tilted_rack"},
                                    ],
                                    "evidence": "Theo field_notes, id v2 đặt trên chân sắt, khác với (v1).",
                                    "who": "Chủ nhà dời (v2)",
                                    "cost_low_vnd": 2_000_000,
                                    "cost_high_vnd": 4_000_000,
                                    "doubt": "So sánh flush với tilted_rack cho vật v2.",
                                }
                            ],
                            "questions": ["Bồn nước (v2) có khóa van riêng theo field_notes không?"],
                        },
                        ensure_ascii=False,
                    )
                }
            return {
                "content": json.dumps(
                    {
                        "picks": [
                            {
                                "idea_id": "N1",
                                "pitch": "Theo GOP, dời Bồn nước 2 (v2) và chuyển từ flush sang tilted_rack giúp thêm 2 tấm (+1.700 kWh/năm), lãi ròng 20 đến 22 triệu đ.",
                                "refs": ["N1.delta_panels"],
                            }
                        ],
                        "questions": ["Kiểm tra lại id v1 trước khi thi công?"],
                    },
                    ensure_ascii=False,
                )
            }

    def fake_run(req, ideas, **kw):
        # Engine sees short IDs only.
        assert {o.id for o in req.obstacles} == {"v1", "v2", "v3"}
        return (
            base_outcome(),
            [
                ok_tested(
                    ideas[0].id,
                    moved_to={"v2": (1.5, 2.5)},
                    reason="Đã tính dời vật v2 và so với GOP theo field_notes.",
                )
            ],
        )

    monkeypatch.setattr(sol, "sol_client", lambda: AliasClient())
    monkeypatch.setattr(engine, "run_ideas", fake_run)

    client = new_client()
    register(client, "alias@example.com")
    created = client.post(
        "/api/whatif/jobs",
        json={"request": make_request(obstacles=obstacles), "use_llm": True},
    )
    assert created.status_code == 202
    done = wait_until_terminal(client, created.json()["id"])
    assert done["status"] == "done"

    # Real UUIDs were never sent to AI; short IDs v1/v2/v3 were sent instead.
    assert all(uid not in sent_prompts[0] for uid in (uid_tank1, uid_tank2, uid_stair))
    assert "id=v1" in sent_prompts[0] and "id=v2" in sent_prompts[0] and "id=v3" in sent_prompts[0]
    assert "Bồn nước 1" in sent_prompts[0] and "Bồn nước 2" in sent_prompts[0]

    report = done["report"]
    # Real UUID restored in changes[].obstacle_id and tested[].moved_to.
    assert report["ideas"][0]["changes"][0]["obstacle_id"] == uid_tank2
    assert list(report["tested"][0]["moved_to"].keys()) == [uid_tank2]
    assert report["tested"][0]["moved_to"][uid_tank2] == [1.5, 2.5]

    # Collect all human-facing text fields.
    idea0 = report["ideas"][0]
    texts = [
        idea0["title"],
        idea0["evidence"],
        idea0["who"],
        idea0["doubt"],
        report["tested"][0]["reason"],
        report["picks"][0]["pitch"],
        *report["questions"],
        report["notice"],
    ]
    joined = "\n".join(texts)
    for forbidden in ("v1", "v2", "v3", uid_tank1, uid_tank2, uid_stair, "GOP", "flush", "tilted_rack", "field_notes"):
        assert forbidden not in joined, f"Found {forbidden!r} in:\n{joined}"
    for expected in ("Bồn nước 1", "Bồn nước 2", "phương án gộp", "lắp sát mái", "giàn nghiêng", "ghi chép"):
        assert expected in joined, f"Missing {expected!r} in:\n{joined}"


def test_compute_slot_released_during_ai_and_interactive_waits_and_active_budget(monkeypatch):
    turn1_entered = threading.Event()
    turn1_release = threading.Event()
    in_compute = threading.Event()
    compute_release = threading.Event()
    turn2_entered = threading.Event()
    turn2_release = threading.Event()

    class TwoTurnClient:
        model = "fake-sol"

        def __init__(self):
            self.n = 0

        def chat(self, messages, tools=None, json_mode=False):
            self.n += 1
            if self.n == 1:
                turn1_entered.set()
                turn1_release.wait(5)
                return {
                    "content": json.dumps(
                        {
                            "ideas": [
                                {
                                    "id": "N1",
                                    "title": "Dời bồn nước",
                                    "changes": [{"kind": "move_obstacle", "obstacle_id": "v1"}],
                                    "evidence": "Ống mềm.",
                                    "cost_low_vnd": 1_000_000,
                                    "cost_high_vnd": 2_000_000,
                                }
                            ],
                            "questions": [],
                        },
                        ensure_ascii=False,
                    )
                }
            turn2_entered.set()
            turn2_release.wait(5)
            return {"content": json.dumps({"picks": [], "questions": []}, ensure_ascii=False)}

    def gated_run(req, ideas, *, time_budget_s=150, around=None, on_progress=None):
        with around():
            in_compute.set()
            compute_release.wait(5)
            base = base_outcome()
        out = []
        for idx, idea in enumerate(ideas, 1):
            with around():
                out.append(ok_tested(idea.id))
            if on_progress:
                on_progress(idx, len(ideas))
        return base, out

    monkeypatch.setattr(sol, "sol_client", lambda: TwoTurnClient())
    monkeypatch.setattr(engine, "run_ideas", gated_run)
    monkeypatch.setattr(main, "generate_design", lambda req: fake_design_result())

    client = new_client()
    interactive = new_client()
    register(client, "slot@example.com")

    try:
        created = client.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": True})
        assert created.status_code == 202
        job_id = created.json()["id"]

        # Turn 1 AI: compute_slots MUST be free.
        assert turn1_entered.wait(5)
        assert compute.compute_slots.acquire(blocking=False) is True
        compute.compute_slots.release()

        turn1_release.set()
        assert in_compute.wait(5)
        # During compute step: compute_slots is held.
        assert compute.compute_slots.acquire(blocking=False) is False

        # Interactive heavy endpoint waits instead of immediately returning 429.
        timer = threading.Timer(0.12, compute_release.set)
        timer.start()
        try:
            body = {"config": ProjectConfig().model_dump(), "panel": PanelSpec().model_dump(), "obstacles": []}
            resp = interactive.post("/api/design/generate", json=body)
            assert resp.status_code == 200, resp.text
        finally:
            timer.cancel()

        # Turn 2 AI: compute_slots MUST be free again.
        assert turn2_entered.wait(5)
        assert compute.compute_slots.acquire(blocking=False) is True
        compute.compute_slots.release()

        turn2_release.set()
        done = wait_until_terminal(client, job_id)
        assert done["status"] == "done"
        wait_worker_clear(job_id)
    finally:
        turn1_release.set()
        compute_release.set()
        turn2_release.set()

    # Verify engine.run_ideas measures time_budget_s on active compute time only, not waiting inside around().
    monkeypatch.undo()
    monkeypatch.setattr(engine, "best_outcome", lambda *a, **kw: base_outcome())
    from contextlib import contextmanager

    @contextmanager
    def slow_wait_around():
        time.sleep(0.12)
        yield

    progress: list[tuple[int, int]] = []
    req_obj = AdvisorRequest.model_validate(make_request())
    ideas_list = [
        Idea(
            id="N1",
            title="Tăng ngân sách",
            changes=[Change(kind="budget", budget_vnd=150_000_000)],
            evidence="Mái còn trống.",
        )
    ]
    _, tested = engine.run_ideas(
        req_obj,
        ideas_list,
        time_budget_s=0.1,
        around=slow_wait_around,
        on_progress=lambda d, t: progress.append((d, t)),
    )
    assert tested[0].status != "not_run"
    assert progress == [(1, 1)]

    # When compute_slots stays held past COMPUTE_WAIT_S, interactive heavy route still returns 429.
    monkeypatch.setattr(compute, "COMPUTE_WAIT_S", 0.08)
    assert compute.compute_slots.acquire(blocking=False) is True
    try:
        body = {"config": ProjectConfig().model_dump(), "panel": PanelSpec().model_dump(), "obstacles": []}
        busy = interactive.post("/api/design/generate", json=body)
        assert busy.status_code == 429
        assert busy.headers.get("retry-after") == "5"
    finally:
        compute.compute_slots.release()


def test_project_name_omitted_and_latitude_rounded_in_ai_prompt(monkeypatch):
    captured: list[str] = []

    class CaptureClient:
        model = "fake-sol"

        def chat(self, messages, tools=None, json_mode=False):
            captured.append(str(messages[1]["content"]))
            if len(captured) == 1:
                return {"content": json.dumps({"ideas": [], "questions": []}, ensure_ascii=False)}
            return {"content": json.dumps({"picks": [], "questions": []}, ensure_ascii=False)}

    monkeypatch.setattr(sol, "sol_client", lambda: CaptureClient())
    monkeypatch.setattr(engine, "run_ideas", lambda req, ideas, **kw: (base_outcome(), []))

    client = new_client()
    register(client, "priv@example.com")
    secret_project = "Nhà ông Trần Văn B - 99 Nguyễn Huệ"
    created = client.post(
        "/api/whatif/jobs",
        json={"request": make_request(project_name=secret_project, latitude=10.7769), "use_llm": True},
    )
    assert created.status_code == 202
    done = wait_until_terminal(client, created.json()["id"])
    assert done["status"] == "done"

    assert len(captured) == 1
    assert captured[0].startswith("=== HỒ SƠ KHẢO SÁT ===")
    assert "Trần Văn B" not in captured[0]
    assert "99 Nguyễn Huệ" not in captured[0]
    assert "10,8°" in captured[0]
    assert "10,7769" not in captured[0]


def test_status_left_today_readonly_and_strict_validation_and_csrf(monkeypatch):
    monkeypatch.setenv("WHATIF_DAILY_CALLS", "6")
    guest = new_client()

    st1 = guest.get("/api/whatif/status")
    assert st1.status_code == 200
    assert st1.headers.get("cache-control") == "private, no-store"
    assert st1.json() == {"llm": False, "left_today": 3, "signed_in": False}
    # Repeated reads do not decrement quota.
    assert guest.get("/api/whatif/status").json()["left_today"] == 3

    monkeypatch.setenv("WHATIF_BASE_URL", "https://sol.example/v1")
    monkeypatch.setenv("WHATIF_API_KEY", "sk-test-key-123456")
    monkeypatch.setenv("WHATIF_MODEL", "sol-model")

    user_client = new_client()
    register(user_client, "status@example.com")
    assert user_client.get("/api/whatif/status").json() == {"llm": True, "left_today": 3, "signed_in": True}

    sol.reserve_daily_call()
    sol.reserve_daily_call()
    assert user_client.get("/api/whatif/status").json()["left_today"] == 2
    sol.reserve_daily_call()
    assert user_client.get("/api/whatif/status").json()["left_today"] == 1
    sol.reserve_daily_call()
    sol.reserve_daily_call()
    assert user_client.get("/api/whatif/status").json()["left_today"] == 0

    # Extra fields (including photos) and oversized field_notes are rejected with 422.
    assert user_client.post(
        "/api/whatif/jobs",
        json={"request": make_request(), "photos": ["data:image/png;base64,AA=="]},
    ).status_code == 422
    assert user_client.post(
        "/api/whatif/jobs",
        json={"request": make_request(), "extra_field": 1},
    ).status_code == 422
    assert user_client.post(
        "/api/whatif/jobs",
        json={"request": make_request(), "field_notes": "x" * 20_001},
    ).status_code == 422

    # Signed-in POST without X-SolarOpt-Request: 1 is rejected with 403.
    bare = TestClient(main.app)
    bare.cookies.set("solaropt_session", user_client.cookies.get("solaropt_session"))
    assert bare.post("/api/whatif/jobs", json={"request": make_request(), "use_llm": False}).status_code == 403


def test_an_engineer_waiting_for_the_slot_goes_before_the_next_background_step():
    import asyncio

    stop = threading.Event()

    def steps():
        # Steps that follow each other with no pause, as a real run does.
        while not stop.is_set():
            with compute.background_slot():
                time.sleep(0.15)

    worker = threading.Thread(target=steps, daemon=True)
    worker.start()
    try:
        time.sleep(0.05)
        for _ in range(3):
            started = time.monotonic()
            assert asyncio.run(compute.take_slot()) is True
            waited = time.monotonic() - started
            compute.compute_slots.release()
            assert waited < 1
            time.sleep(0.05)
    finally:
        stop.set()
        worker.join(5)
    assert compute._waiting == 0 and compute._background == 0
