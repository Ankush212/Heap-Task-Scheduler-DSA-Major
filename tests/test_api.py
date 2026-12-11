"""Authenticated API, heap persistence, FIFO tie-breaking, and benchmark tests."""
import re
import pytest
from app import create_app
from models import User, db


def _extract_csrf(html: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    if not m:
        m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html)
    assert m, "CSRF token not found in HTML response"
    return m.group(1)


@pytest.fixture
def app_ctx(tmp_path):
    db_file = tmp_path / "test_api.db"
    app = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "SECRET_KEY": "test-secret-key-for-pytest",
            "WTF_CSRF_ENABLED": True,
        }
    )
    with app.app_context():
        db.create_all()
        u = User(full_name="Test User", username="testuser", email="test@example.com", role="user", is_active=True)
        u.set_password("StrongPass123")
        db.session.add(u)
        db.session.commit()
    yield app


@pytest.fixture
def client(app_ctx):
    c = app_ctx.test_client()
    r = c.get("/login")
    csrf = _extract_csrf(r.get_data(as_text=True))
    login_res = c.post(
        "/login",
        data={"csrf_token": csrf, "identifier": "testuser", "password": "StrongPass123"},
        follow_redirects=True,
    )
    assert login_res.status_code == 200
    c._csrf = _extract_csrf(login_res.get_data(as_text=True))
    return c


def add_task(c, tid, prio, name="Sample Task", desc=""):
    return c.post(
        "/api/tasks",
        json={"task_id": tid, "name": name, "priority": prio, "description": desc},
        headers={"X-CSRFToken": c._csrf},
    )


def test_unauthenticated_api_blocked(app_ctx):
    anon = app_ctx.test_client()
    assert anon.get("/api/tasks").status_code == 401
    assert anon.get("/api/dashboard").status_code == 401
    assert anon.get("/api/heap").status_code == 401
    assert anon.post("/api/tasks", json={"task_id": "X", "name": "N", "priority": 1}).status_code == 400  # CSRF missing first


def test_csrf_required_on_api_mutations(client):
    res = client.post("/api/tasks", json={"task_id": "NOCSRF", "name": "Fail", "priority": 1})
    assert res.status_code == 400
    assert "CSRF" in res.get_json()["error"]


def test_add_extract_fifo_and_persistence(client, app_ctx):
    assert add_task(client, "A", 2).status_code == 201
    assert add_task(client, "B", 1).status_code == 201
    assert add_task(client, "C", 1).status_code == 201

    # Reconstruct heap directly from DB via fresh client login
    c2 = app_ctx.test_client()
    csrf = _extract_csrf(c2.get("/login").get_data(as_text=True))
    login_res = c2.post(
        "/login",
        data={"csrf_token": csrf, "identifier": "test@example.com", "password": "StrongPass123"},
        follow_redirects=True,
    )
    csrf2 = _extract_csrf(login_res.get_data(as_text=True))

    extracted = [
        c2.post("/api/tasks/extract", headers={"X-CSRFToken": csrf2}).get_json()["task"]["task_id"]
        for _ in range(3)
    ]
    assert extracted == ["B", "C", "A"]
    assert c2.post("/api/tasks/extract", headers={"X-CSRFToken": csrf2}).get_json()["task"] is None


def test_validation_codes(client):
    assert add_task(client, "A", 1).status_code == 201
    assert add_task(client, "A", 1).status_code == 409
    assert add_task(client, "B", 9).status_code == 400
    assert add_task(client, "B", 1, name="").status_code == 400
    assert client.post("/api/tasks", data="nope", headers={"X-CSRFToken": client._csrf}).status_code == 400


def test_heap_dashboard_completed_clear(client):
    for i, p in enumerate([3, 1, 2]):
        assert add_task(client, f"T{i}", p).status_code == 201
    h = client.get("/api/heap").get_json()
    assert h["root"]["task_id"] == "T1"
    assert h["invariant_ok"] is True
    assert len(h["array"]) == 3

    client.post("/api/tasks/extract", headers={"X-CSRFToken": client._csrf})
    d = client.get("/api/dashboard").get_json()
    assert d["pending"] == 2
    assert d["completed"] == 1
    assert d["inserts"] == 3
    assert d["extracts"] == 1
    assert len(client.get("/api/tasks/completed").get_json()["tasks"]) == 1

    cleared = client.delete("/api/tasks", headers={"X-CSRFToken": client._csrf}).get_json()["cleared"]
    assert cleared == 2
    assert client.get("/api/statistics").status_code == 200


def test_search_filter_compare_and_benchmark(client):
    add_task(client, "A", 1, "Pay", "Pay invoice")
    add_task(client, "B", 2, "Mail", "Send update")
    assert len(client.get("/api/tasks?q=pay").get_json()["tasks"]) == 1
    assert len(client.get("/api/tasks?priority=2").get_json()["tasks"]) == 1

    cmp_res = client.post("/api/compare", json={"n": 100}, headers={"X-CSRFToken": client._csrf})
    assert cmp_res.status_code == 200
    assert cmp_res.get_json()["instrumented_comparisons"] > 0

    b_res = client.post("/api/benchmark", json={"sizes": [50], "reps": 1}, headers={"X-CSRFToken": client._csrf})
    assert b_res.status_code == 200
    assert client.get("/api/benchmark/results").status_code == 200
    assert client.post("/api/benchmark", json={"sizes": [-1]}, headers={"X-CSRFToken": client._csrf}).status_code == 400
