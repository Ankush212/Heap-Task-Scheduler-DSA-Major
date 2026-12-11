"""Tests for SMTP hiding, OTP security controls, redesigned User Settings, Support Tickets, Notifications, and Admin Announcements."""
from datetime import timedelta
import io
import re
from PIL import Image
import pytest
from app import create_app
from models import OtpVerification, SupportTicket, User, db, utcnow


def _csrf(res) -> str:
    html = res.get_data(as_text=True)
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html) or re.search(
        r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html
    )
    assert m, "Missing CSRF token"
    return m.group(1)


@pytest.fixture
def app(tmp_path):
    db_file = tmp_path / "support_notif.db"
    application = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "SECRET_KEY": "support-notif-secret",
            "WTF_CSRF_ENABLED": True,
            "SMTP_PASSWORD": "super-secret-smtp-password",
            "SMTP_USERNAME": "secret-sender@example.com",
        }
    )
    with application.app_context():
        db.create_all()
        admin = User(full_name="Support Admin", username="sadmin", email="sadmin@taskflow.local", role="admin", is_active=True, is_verified=True)
        admin.set_password("AdminPass123")
        alice = User(full_name="Alice Support", username="alice", email="alice@example.com", role="user", is_active=True, is_verified=True)
        alice.set_password("AlicePass123")
        bob = User(full_name="Bob Support", username="bob", email="bob@example.com", role="user", is_active=True, is_verified=True)
        bob.set_password("BobPass123")
        db.session.add_all([admin, alice, bob])
        db.session.commit()
    yield application


def _login(client, identifier, password):
    r = client.get("/login")
    return client.post(
        "/login",
        data={"csrf_token": _csrf(r), "identifier": identifier, "password": password},
        follow_redirects=True,
    )


def _png_bytes() -> io.BytesIO:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), color=(13, 148, 136)).save(buf, format="PNG")
    buf.seek(0)
    return buf


def test_user_settings_and_apis_never_expose_smtp(app):
    cu = app.test_client()
    r = _login(cu, "alice", "AlicePass123")
    csrf = _csrf(r)

    settings_html = cu.get("/user/settings").get_data(as_text=True)
    profile_html = cu.get("/user/profile").get_data(as_text=True)
    forgot_html = app.test_client().get("/forgot-password").get_data(as_text=True)

    for forbidden in ("Mail Delivery Mode", "Gmail SMTP", "SMTP_PASSWORD", "super-secret-smtp-password", "secret-sender@example.com", "Test OTP Notification"):
        assert forbidden not in settings_html
        assert forbidden not in profile_html
        assert forbidden not in forgot_html

    # Required 4 sections present on /user/settings
    for sec in ("Account Information", "Notification Preferences", "Security", "Help &amp; Support"):
        assert sec in settings_html

    # Removed user OTP test endpoint must return 404
    assert cu.post("/api/user/test-otp-notification", headers={"X-CSRFToken": csrf}).status_code == 404

    # API responses never leak SMTP credentials
    for endpoint in ("/api/dashboard", "/api/user/preferences", "/api/notifications"):
        txt = cu.get(endpoint).get_data(as_text=True)
        assert "smtp" not in txt.lower()
        assert "super-secret-smtp-password" not in txt


def test_signup_otp_expiry_single_use_attempts_and_throttle(app, monkeypatch):
    sent = []
    monkeypatch.setattr(
        "auth_routes.send_signup_otp_email",
        lambda to_email, full_name, otp_code, expiry: (sent.append(otp_code) or True, "ok"),
    )

    c = app.test_client()
    tok = _csrf(c.get("/signup"))
    res = c.post(
        "/signup",
        data={
            "csrf_token": tok,
            "full_name": "OTP User",
            "username": "otpuser",
            "email": "otpuser@example.com",
            "password": "OtpUser123",
            "confirm_password": "OtpUser123",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert len(sent) == 1
    first_otp = sent[0]

    # Resend throttling blocks immediate resend (429)
    resend_res = c.post("/resend-signup-otp", data={"csrf_token": _csrf(res)})
    assert resend_res.status_code == 429

    # Unverified user cannot log in directly without verifying OTP
    c_login = app.test_client()
    login_page = c_login.get("/login")
    blocked = c_login.post(
        "/login",
        data={"csrf_token": _csrf(login_page), "identifier": "otpuser", "password": "OtpUser123"},
        follow_redirects=False,
    )
    assert blocked.status_code == 302
    assert "/verify-signup-otp" in blocked.headers["Location"]

    # Wrong OTP increments attempts and locks after 5 attempts
    for _ in range(5):
        v_page = c.get("/verify-signup-otp")
        bad = c.post("/verify-signup-otp", data={"csrf_token": _csrf(v_page), "otp": "999999"})
    assert bad.status_code == 429

    # Allow resend once cooldown bypassed in DB, then test expiration and success
    with app.app_context():
        u = User.query.filter_by(username="otpuser").first()
        OtpVerification.query.filter_by(user_id=u.id).update({"last_sent_at": utcnow() - timedelta(minutes=2)})
        db.session.commit()

    v_page2 = c.get("/verify-signup-otp")
    resend_ok = c.post("/resend-signup-otp", data={"csrf_token": _csrf(v_page2)}, follow_redirects=True)
    assert resend_ok.status_code == 200
    assert len(sent) == 2
    second_otp = sent[1]

    # Force expiry check
    with app.app_context():
        u = User.query.filter_by(username="otpuser").first()
        rec = OtpVerification.query.filter_by(user_id=u.id, used=False).first()
        rec.expires_at = utcnow() - timedelta(seconds=5)
        db.session.commit()

    expired_try = c.post("/verify-signup-otp", data={"csrf_token": _csrf(resend_ok), "otp": second_otp})
    assert expired_try.status_code == 400

    # Restore valid expiry and verify single-use
    with app.app_context():
        u = User.query.filter_by(username="otpuser").first()
        rec = OtpVerification.query.filter_by(user_id=u.id, used=False).first()
        rec.expires_at = utcnow() + timedelta(minutes=10)
        db.session.commit()

    ok_verify = c.post("/verify-signup-otp", data={"csrf_token": _csrf(expired_try), "otp": second_otp}, follow_redirects=True)
    assert ok_verify.status_code == 200
    assert "Welcome back" in ok_verify.get_data(as_text=True)

    # Cannot reuse OTP again
    with app.app_context():
        rec = OtpVerification.query.order_by(OtpVerification.id.desc()).first()
        assert rec.used is True


def test_forgot_password_resend_throttling_and_attempt_limit(app, monkeypatch):
    monkeypatch.setattr("auth_routes.send_password_reset_email", lambda *a, **kw: (True, "ok"))
    c = app.test_client()
    r1 = c.get("/forgot-password")
    ok = c.post("/forgot-password", data={"csrf_token": _csrf(r1), "email": "alice@example.com"})
    assert ok.status_code == 200

    throttled = c.post("/forgot-password", data={"csrf_token": _csrf(ok), "email": "alice@example.com"})
    assert throttled.status_code == 429

    # 5 invalid OTP guesses lock the reset OTP
    for _ in range(5):
        rp = c.get("/reset-password-otp")
        fail = c.post(
            "/reset-password-otp",
            data={
                "csrf_token": _csrf(rp),
                "email": "alice@example.com",
                "otp": "000000",
                "password": "ValidNewPass123",
                "confirm_password": "ValidNewPass123",
            },
        )
    assert fail.status_code in (400, 429)
    rp_after = c.get("/reset-password-otp")
    locked = c.post(
        "/reset-password-otp",
        data={
            "csrf_token": _csrf(rp_after),
            "email": "alice@example.com",
            "otp": "000000",
            "password": "ValidNewPass123",
            "confirm_password": "ValidNewPass123",
        },
    )
    assert locked.status_code == 400


def test_support_ticket_ownership_attachments_admin_reply_and_notifications(app):
    ca = app.test_client()
    cb = app.test_client()
    cadm = app.test_client()

    ra = _login(ca, "alice", "AlicePass123")
    rb = _login(cb, "bob", "BobPass123")
    radm = _login(cadm, "sadmin", "AdminPass123")

    csrf_a = _csrf(ra)
    csrf_b = _csrf(rb)
    csrf_adm = _csrf(radm)

    assert ca.get("/user/support").status_code == 200
    assert ca.get("/user/notifications").status_code == 200
    assert cadm.get("/admin/support").status_code == 200
    assert cadm.get("/admin/announcements").status_code == 200

    # Reject non-image upload
    bad_upload = ca.post(
        "/api/support/tickets",
        data={
            "category": "Technical Issue",
            "subject": "Invalid upload test",
            "message": "Testing file upload validation rejects text files.",
            "screenshot": (io.BytesIO(b"not an image"), "evil.txt"),
        },
        headers={"X-CSRFToken": csrf_a},
        content_type="multipart/form-data",
    )
    assert bad_upload.status_code == 400

    # Alice submits valid ticket with PNG screenshot
    create_res = ca.post(
        "/api/support/tickets",
        data={
            "category": "Heap Visualization Issue",
            "subject": "Heap tree alignment question",
            "message": "Please clarify how equal priority nodes are positioned.",
            "screenshot": (_png_bytes(), "heap.png"),
        },
        headers={"X-CSRFToken": csrf_a},
        content_type="multipart/form-data",
    )
    assert create_res.status_code == 201
    tkt = create_res.get_json()["ticket"]
    assert tkt["ticket_number"].startswith("TKT-")
    assert tkt["has_attachment"] is True
    tid = tkt["id"]

    # Alice can view her ticket & attachment
    assert len(ca.get("/api/support/tickets").get_json()["tickets"]) == 1
    assert ca.get(f"/api/support/tickets/{tid}").status_code == 200
    assert ca.get(f"/support/attachments/{tid}").status_code == 200

    # Bob CANNOT view Alice's ticket, reply to it, or fetch her attachment
    assert cb.get("/api/support/tickets").get_json()["tickets"] == []
    assert cb.get(f"/api/support/tickets/{tid}").status_code == 404
    assert cb.post(f"/api/support/tickets/{tid}/reply", json={"message": "Hi"}, headers={"X-CSRFToken": csrf_b}).status_code == 404
    assert cb.get(f"/support/attachments/{tid}").status_code == 403

    # Regular user cannot access admin support or announcement endpoints
    assert ca.get("/admin/support").status_code == 403
    assert ca.get("/admin/announcements").status_code == 403
    assert ca.get("/api/admin/support/tickets").status_code == 403
    assert ca.post("/api/admin/announcements", json={"title": "Hack", "message": "Nope"}, headers={"X-CSRFToken": csrf_a}).status_code == 403

    # Admin views all tickets, replies, and updates status -> triggers notification for Alice
    all_tkts = cadm.get("/api/admin/support/tickets").get_json()["tickets"]
    assert len(all_tkts) == 1
    reply_res = cadm.post(
        f"/api/admin/support/tickets/{tid}/reply",
        json={"message": "Equal priority tasks are ordered by arrival_order (FIFO).", "status": "Resolved"},
        headers={"X-CSRFToken": csrf_adm},
    )
    assert reply_res.status_code == 200
    assert reply_res.get_json()["ticket"]["status"] == "Resolved"

    # Alice receives unread notification and can mark read
    notifs = ca.get("/api/notifications").get_json()
    assert notifs["unread_count"] >= 1
    assert any(tkt["ticket_number"] in n["title"] for n in notifs["notifications"])
    nid = notifs["notifications"][0]["id"]
    assert ca.post(f"/api/notifications/{nid}/read", headers={"X-CSRFToken": csrf_a}).status_code == 200
    assert ca.post("/api/notifications/read-all", headers={"X-CSRFToken": csrf_a}).status_code == 200
    assert ca.get("/api/notifications").get_json()["unread_count"] == 0


def test_preferences_and_admin_announcements(app):
    ca = app.test_client()
    cb = app.test_client()
    cadm = app.test_client()

    ra = _login(ca, "alice", "AlicePass123")
    rb = _login(cb, "bob", "BobPass123")
    radm = _login(cadm, "sadmin", "AdminPass123")

    csrf_a = _csrf(ra)
    csrf_adm = _csrf(radm)

    # Alice disables admin_announcements & email_notifications
    pref_res = ca.post(
        "/api/user/preferences",
        json={"email_notifications": False, "admin_announcements": False},
        headers={"X-CSRFToken": csrf_a},
    )
    assert pref_res.status_code == 200
    assert pref_res.get_json()["preferences"]["admin_announcements"] is False

    # Admin publishes announcement to all active users
    ann_res = cadm.post(
        "/api/admin/announcements",
        json={"title": "Maintenance Window", "message": "System upgrade tonight at 11 PM.", "target_scope": "all"},
        headers={"X-CSRFToken": csrf_adm},
    )
    assert ann_res.status_code == 201

    # Bob (opted in) receives it; Alice (opted out) does not
    bob_notifs = cb.get("/api/notifications").get_json()["notifications"]
    alice_notifs = ca.get("/api/notifications").get_json()["notifications"]
    assert any(n["title"] == "Maintenance Window" for n in bob_notifs)
    assert not any(n["title"] == "Maintenance Window" for n in alice_notifs)
