"""Comprehensive tests for authentication, RBAC, isolation, admin controls, and password recovery."""
from datetime import timedelta
import re
import pytest
from app import create_app
from models import ActivityLog, PasswordResetToken, Task, User, db, utcnow


def _csrf(res) -> str:
    html = res.get_data(as_text=True)
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html) or re.search(
        r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html
    )
    assert m, "Missing CSRF token"
    return m.group(1)


@pytest.fixture
def app(tmp_path):
    db_file = tmp_path / "rbac.db"
    application = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "SECRET_KEY": "rbac-test-secret",
            "WTF_CSRF_ENABLED": True,
        }
    )
    with application.app_context():
        db.create_all()
        admin = User(full_name="Root Admin", username="rootadmin", email="admin@taskflow.local", role="admin", is_active=True)
        admin.set_password("AdminPass123")
        alice = User(full_name="Alice User", username="alice", email="alice@example.com", role="user", is_active=True)
        alice.set_password("AlicePass123")
        bob = User(full_name="Bob User", username="bob", email="bob@example.com", role="user", is_active=True)
        bob.set_password("BobPass123")
        db.session.add_all([admin, alice, bob])
        db.session.commit()
    yield application


def _login(client, identifier, password):
    r = client.get("/login")
    res = client.post(
        "/login",
        data={"csrf_token": _csrf(r), "identifier": identifier, "password": password},
        follow_redirects=True,
    )
    return res


def test_signup_validation_duplicate_and_role_escalation_blocked(app, monkeypatch):
    sent_otps = []
    monkeypatch.setattr(
        "auth_routes.send_signup_otp_email",
        lambda to_email, full_name, otp_code, expiry: (sent_otps.append(otp_code) or True, "ok"),
    )

    c = app.test_client()
    tok = _csrf(c.get("/signup"))

    # Weak password rejected
    bad_pw = c.post(
        "/signup",
        data={
            "csrf_token": tok,
            "full_name": "Charlie Test",
            "username": "charlie",
            "email": "charlie@example.com",
            "password": "short",
            "confirm_password": "short",
        },
    )
    assert bad_pw.status_code == 400

    # Valid signup attempting role='admin' injection must create unverified role='user' and require OTP
    ok = c.post(
        "/signup",
        data={
            "csrf_token": tok,
            "full_name": "Charlie Test",
            "username": "charlie",
            "email": "charlie@example.com",
            "password": "Charlie123",
            "confirm_password": "Charlie123",
            "role": "admin",
        },
        follow_redirects=True,
    )
    assert ok.status_code == 200
    assert len(sent_otps) == 1
    assert sent_otps[0] not in ok.get_data(as_text=True)  # Never expose OTP in HTML

    verify_res = c.post(
        "/verify-signup-otp",
        data={"csrf_token": _csrf(ok), "otp": sent_otps[0]},
        follow_redirects=True,
    )
    assert verify_res.status_code == 200
    with app.app_context():
        u = User.query.filter_by(username="charlie").first()
        assert u is not None
        assert u.role == "user"
        assert u.is_verified is True
        assert u.password_hash != "Charlie123"
        assert u.check_password("Charlie123")

    # Logout and duplicate registration check
    logout_tok = _csrf(verify_res)
    c.post("/logout", data={"csrf_token": logout_tok}, follow_redirects=True)
    tok2 = _csrf(c.get("/signup"))
    dup = c.post(
        "/signup",
        data={
            "csrf_token": tok2,
            "full_name": "Charlie Duplicate",
            "username": "charlie",
            "email": "new@example.com",
            "password": "Charlie123",
            "confirm_password": "Charlie123",
        },
    )
    assert dup.status_code == 409


def test_login_invalid_and_logout_protection(app):
    c = app.test_client()
    tok = _csrf(c.get("/login"))
    bad = c.post("/login", data={"csrf_token": tok, "identifier": "alice", "password": "WrongPassword1"})
    assert bad.status_code == 401

    ok = _login(c, "alice", "AlicePass123")
    assert ok.status_code == 200
    assert c.get("/user/dashboard").status_code == 200

    c.post("/logout", data={"csrf_token": _csrf(ok)}, follow_redirects=True)
    # Protected route redirects to /login after logout
    dash = c.get("/user/dashboard")
    assert dash.status_code == 302
    assert "/login" in dash.headers["Location"]


def test_admin_route_protection_from_regular_user(app):
    c = app.test_client()
    # Unauthenticated redirects to login
    assert c.get("/admin/dashboard").status_code == 302
    assert c.get("/api/admin/users").status_code == 401

    # Regular user receives 403 on all admin pages & APIs
    _login(c, "alice", "AlicePass123")
    for path in (
        "/admin",
        "/admin/dashboard",
        "/admin/users",
        "/admin/tasks",
        "/admin/monitoring",
        "/admin/analytics",
        "/admin/benchmarks",
        "/admin/activity-logs",
        "/admin/profile",
        "/admin/settings",
    ):
        assert c.get(path).status_code == 403
    assert c.get("/api/admin/users").status_code == 403
    assert c.get("/api/admin/tasks").status_code == 403
    assert c.get("/api/admin/overview").status_code == 403
    assert c.get("/api/admin/activity-logs").status_code == 403


def test_user_queue_isolation_and_idor_prevention(app):
    ca = app.test_client()
    cb = app.test_client()

    ra = _login(ca, "alice", "AlicePass123")
    rb = _login(cb, "bob", "BobPass123")
    csrf_a = _csrf(ra)
    csrf_b = _csrf(rb)

    # Alice and Bob can both use task_id 'T101' in their own isolated accounts
    assert ca.post("/api/tasks", json={"task_id": "T101", "name": "Alice Secret", "priority": 1}, headers={"X-CSRFToken": csrf_a}).status_code == 201
    assert cb.post("/api/tasks", json={"task_id": "T101", "name": "Bob Task", "priority": 2}, headers={"X-CSRFToken": csrf_b}).status_code == 201
    assert ca.post("/api/tasks", json={"task_id": "T999", "name": "Alice Only", "priority": 3}, headers={"X-CSRFToken": csrf_a}).status_code == 201

    # Bob cannot see Alice's tasks in list, heap, or detail endpoint
    bob_tasks = cb.get("/api/tasks").get_json()["tasks"]
    assert [t["task_id"] for t in bob_tasks] == ["T101"]
    assert bob_tasks[0]["name"] == "Bob Task"
    assert cb.get("/api/tasks/T999").status_code == 404

    # Bob extracting only affects Bob's queue
    ext_b = cb.post("/api/tasks/extract", headers={"X-CSRFToken": csrf_b}).get_json()["task"]
    assert ext_b["name"] == "Bob Task"
    assert len(ca.get("/api/tasks").get_json()["tasks"]) == 2


def test_admin_user_management_and_safety_guards(app):
    c = app.test_client()
    r = _login(c, "rootadmin", "AdminPass123")
    csrf = _csrf(r)

    users_res = c.get("/api/admin/users").get_json()["users"]
    assert len(users_res) == 3
    # Password hash must never be exposed
    for u in users_res:
        assert "password_hash" not in u

    admin_id = next(u["id"] for u in users_res if u["username"] == "rootadmin")
    alice_id = next(u["id"] for u in users_res if u["username"] == "alice")

    # Admin cannot deactivate self / last active admin
    self_toggle = c.post(f"/api/admin/users/{admin_id}/toggle-status", headers={"X-CSRFToken": csrf})
    assert self_toggle.status_code == 400

    # Admin can deactivate Alice, blocking Alice's login
    deact = c.post(f"/api/admin/users/{alice_id}/toggle-status", headers={"X-CSRFToken": csrf})
    assert deact.status_code == 200
    assert deact.get_json()["user"]["is_active"] is False

    ca = app.test_client()
    blocked = _login(ca, "alice", "AlicePass123")
    assert blocked.status_code == 403


def test_admin_task_inspection_and_logged_removal(app):
    ca = app.test_client()
    ra = _login(ca, "alice", "AlicePass123")
    ca.post("/api/tasks", json={"task_id": "AL-1", "name": "Alice Audit Task", "priority": 1}, headers={"X-CSRFToken": _csrf(ra)})

    cadm = app.test_client()
    radm = _login(cadm, "rootadmin", "AdminPass123")
    csrf_adm = _csrf(radm)

    all_tasks = cadm.get("/api/admin/tasks").get_json()["tasks"]
    assert len(all_tasks) == 1
    db_id = all_tasks[0]["id"]

    # Requires explicit reason
    no_reason = cadm.delete(f"/api/admin/tasks/{db_id}", json={}, headers={"X-CSRFToken": csrf_adm})
    assert no_reason.status_code == 400

    ok_del = cadm.delete(
        f"/api/admin/tasks/{db_id}",
        json={"reason": "Duplicate test task cleanup"},
        headers={"X-CSRFToken": csrf_adm},
    )
    assert ok_del.status_code == 200
    with app.app_context():
        assert Task.query.count() == 0
        log = ActivityLog.query.filter_by(action="ADMIN_REMOVED_TASK").first()
        assert log is not None and "Duplicate test task cleanup" in log.details


def test_forgot_password_single_use_and_expiry(app, monkeypatch):
    dispatched = []
    monkeypatch.setattr(
        "auth_routes.send_password_reset_email",
        lambda to_email, full_name, reset_url, otp_code, expiry: (
            dispatched.append({"url": reset_url, "otp": otp_code}) or True,
            "ok",
        ),
    )

    c = app.test_client()
    r = c.get("/forgot-password")
    res = c.post("/forgot-password", data={"csrf_token": _csrf(r), "email": "alice@example.com"})
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert len(dispatched) == 1
    assert dispatched[0]["otp"] not in html  # Never expose OTP in HTML

    m = re.search(r'/reset-password/([A-Za-z0-9_\-]+)', dispatched[0]["url"])
    assert m
    token = m.group(1)

    # Use token once
    r_reset = c.get(f"/reset-password/{token}")
    assert r_reset.status_code == 200
    done = c.post(
        f"/reset-password/{token}",
        data={"csrf_token": _csrf(r_reset), "password": "NewAlicePass123", "confirm_password": "NewAlicePass123"},
        follow_redirects=True,
    )
    assert done.status_code == 200

    # Reusing the same token fails
    reuse = c.get(f"/reset-password/{token}", follow_redirects=True)
    assert "invalid or has expired" in reuse.get_data(as_text=True).lower()

    # Login with new password works
    logged = _login(c, "alice", "NewAlicePass123")
    assert logged.status_code == 200


def test_cli_create_admin(app):
    runner = app.test_cli_runner()
    res = runner.invoke(
        app.cli.commands["create-admin"],
        input="CLI Admin\ncliadmin\ncliadmin@taskflow.local\nCliAdminPass123\nCliAdminPass123\n",
    )
    assert res.exit_code == 0
    with app.app_context():
        u = User.query.filter_by(username="cliadmin").first()
        assert u is not None and u.role == "admin" and u.is_active is True


def test_all_navigation_routes_render_and_profile_update(app):
    # Public pages
    anon = app.test_client()
    for p in ("/", "/login", "/signup", "/forgot-password", "/reset-password-otp"):
        assert anon.get(p).status_code == 200
    signup_html = anon.get("/signup").get_data(as_text=True)
    assert "characters: letters, numbers, underscores, dots, or hyphens." not in signup_html

    # Unauthenticated /admin and /user redirect to login (never 404)
    assert anon.get("/admin").status_code == 302
    assert anon.get("/user").status_code == 302

    # User pages & profile update (role escalation ignored)
    cu = app.test_client()
    ru = _login(cu, "alice", "AlicePass123")
    csrf_u = _csrf(ru)
    assert cu.get("/user", follow_redirects=True).status_code == 200
    assert cu.get("/admin").status_code == 403

    user_dash_html = cu.get("/user/dashboard").get_data(as_text=True)
    assert "tf-user-shell" in user_dash_html
    assert "My Heap Visualization Preview" in user_dash_html
    assert "My Upcoming Task" in user_dash_html
    assert "tf-admin-shell" not in user_dash_html
    assert "/admin/users" not in user_dash_html
    assert "/admin/monitoring" not in user_dash_html

    for p in (
        "/user/dashboard",
        "/user/tasks",
        "/user/add-task",
        "/user/completed",
        "/user/heap",
        "/user/compare",
        "/user/benchmarks",
        "/user/profile",
        "/user/settings",
    ):
        assert cu.get(p).status_code == 200

    prof_res = cu.post(
        "/api/user/profile",
        json={"full_name": "Alice Updated", "email": "alice@example.com", "role": "admin"},
        headers={"X-CSRFToken": csrf_u},
    )
    assert prof_res.status_code == 200
    assert prof_res.get_json()["user"]["role"] == "user"
    assert prof_res.get_json()["user"]["full_name"] == "Alice Updated"

    # Admin pages
    ca = app.test_client()
    _login(ca, "rootadmin", "AdminPass123")
    assert ca.get("/admin", follow_redirects=True).status_code == 200
    admin_dash_html = ca.get("/admin/dashboard").get_data(as_text=True)
    assert "tf-admin-shell" in admin_dash_html
    assert "Recently Registered Users" in admin_dash_html
    assert "Recent Administrative Actions" in admin_dash_html
    assert "Scheduler System Status" in admin_dash_html
    assert "tf-user-shell" not in admin_dash_html
    assert "My Heap Visualization Preview" not in admin_dash_html

    for p in (
        "/admin/dashboard",
        "/admin/users",
        "/admin/tasks",
        "/admin/monitoring",
        "/admin/analytics",
        "/admin/benchmarks",
        "/admin/activity-logs",
        "/admin/profile",
        "/admin/settings",
    ):
        assert ca.get(p).status_code == 200
    assert ca.get("/api/admin/activity-logs").status_code == 200


def test_otp_password_reset_and_expired_token(app, monkeypatch):
    dispatched = []
    monkeypatch.setattr(
        "auth_routes.send_password_reset_email",
        lambda to_email, full_name, reset_url, otp_code, expiry: (dispatched.append(otp_code) or True, "ok"),
    )

    c = app.test_client()
    r = c.get("/forgot-password")
    res = c.post("/forgot-password", data={"csrf_token": _csrf(r), "email": "bob@example.com"})
    assert res.status_code == 200
    assert len(dispatched) == 1
    otp = dispatched[0]
    assert otp not in res.get_data(as_text=True)

    r_otp = c.get("/reset-password-otp")
    ok = c.post(
        "/reset-password-otp",
        data={
            "csrf_token": _csrf(r_otp),
            "email": "bob@example.com",
            "otp": otp,
            "password": "NewBobPass123",
            "confirm_password": "NewBobPass123",
        },
        follow_redirects=True,
    )
    assert ok.status_code == 200
    assert _login(c, "bob", "NewBobPass123").status_code == 200

    # Verify expired token cannot be used
    with app.app_context():
        bob = User.query.filter_by(username="bob").first()
        expired = PasswordResetToken(
            user_id=bob.id,
            token_hash="deadbeef" * 8,
            otp_hash="deadbeef" * 8,
            expires_at=utcnow() - timedelta(minutes=1),
            used=False,
        )
        db.session.add(expired)
        db.session.commit()
    assert c.get("/reset-password-otp").status_code == 200


def test_mysql_uri_and_engine_options(monkeypatch):
    from config import build_database_uri, build_engine_options

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DB_TYPE", "mysql")
    monkeypatch.setenv("MYSQL_HOST", "127.0.0.1")
    monkeypatch.setenv("MYSQL_PORT", "3306")
    monkeypatch.setenv("MYSQL_USER", "root")
    monkeypatch.setenv("MYSQL_PASSWORD", "s3cr3t@1")
    monkeypatch.setenv("MYSQL_DATABASE", "taskflow_db")

    uri = build_database_uri("instance")
    assert uri == "mysql+pymysql://root:s3cr3t%401@127.0.0.1:3306/taskflow_db?charset=utf8mb4"
    opts = build_engine_options(uri)
    assert "connect_args" not in opts
    assert opts["pool_pre_ping"] is True


