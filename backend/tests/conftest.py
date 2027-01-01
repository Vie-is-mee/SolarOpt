import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

# Importing app.main initializes SQLite and recovers unfinished background jobs.
# Keep collection itself away from the developer's database, even with a configured DB path.
_test_db = TemporaryDirectory(prefix="solaropt-pytest-")
os.environ["SOLAROPT_DB_PATH"] = str(Path(_test_db.name) / "collection.db")
os.environ["SOLAROPT_ADMIN_EMAIL"] = os.environ["SOLAROPT_ADMIN_PASSWORD"] = ""

from app import database
from app.main import app

@pytest.fixture
def authenticated_client(tmp_path, monkeypatch):
    monkeypatch.setenv('SOLAROPT_DB_PATH', str(tmp_path / 'authenticated.db'))
    database.init_db()
    client = TestClient(app, headers={'X-SolarOpt-Request': '1'})
    response = client.post('/api/auth/register', json={'email': 'tester@example.com', 'password': 'test-password-long'})
    assert response.status_code == 201, response.text
    # Business plan so functional tests are not limited by the free quota (quota tests set plans explicitly).
    with database.connect() as conn:
        conn.execute("UPDATE users SET plan='business', plan_until=NULL")
    return client
