"""Public, authentication, OTP verification, and password recovery routes."""
from datetime import timedelta
import hashlib
import secrets
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from email_service import send_password_reset_email, send_signup_otp_email
from models import OtpVerification, PasswordResetToken, User, db, utcnow
from notification_service import get_or_create_preferences
from scheduler_service import log_activity
from validators import (
    is_safe_redirect_url,
    validate_email,
    validate_full_name,
    validate_password_strength,
    validate_username,
)

auth_bp = Blueprint("auth", __name__)

OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_MAX_ATTEMPTS = 5


def _hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _role_home(user: User) -> str:
    return url_for("admin.dashboard") if user.is_admin else url_for("user.dashboard")


def _issue_signup_otp(user: User) -> tuple[bool, str]:
    """Generate and email a single-use signup OTP with resend throttling."""
    now = utcnow()
    latest = (
        OtpVerification.query.filter_by(user_id=user.id, purpose="signup", used=False)
        .order_by(OtpVerification.id.desc())
        .first()
    )
    if latest and (now - latest.last_sent_at).total_seconds() < OTP_RESEND_COOLDOWN_SECONDS:
        remaining = int(OTP_RESEND_COOLDOWN_SECONDS - (now - latest.last_sent_at).total_seconds()) + 1
        return False, f"Please wait {remaining} seconds before requesting a new OTP."

    OtpVerification.query.filter_by(user_id=user.id, purpose="signup", used=False).update({"used": True})
    otp_code = f"{secrets.randbelow(1000000):06d}"
    expiry_mins = int(current_app.config.get("OTP_EXPIRY_MINUTES", 15))
    record = OtpVerification(
        user_id=user.id,
        purpose="signup",
        otp_hash=_hash_secret(f"signup:{user.id}:{otp_code}"),
        attempts=0,
        max_attempts=OTP_MAX_ATTEMPTS,
        expires_at=now + timedelta(minutes=expiry_mins),
        last_sent_at=now,
        used=False,
    )
    db.session.add(record)
    log_activity(user.id, "SIGNUP_OTP_ISSUED", "Single-use signup verification OTP issued")
    db.session.commit()

    send_signup_otp_email(user.email, user.full_name, otp_code, expiry_mins)
    return True, "A 6-digit verification OTP has been sent to your registered email."


@auth_bp.get("/")
def landing():
    return render_template("public/landing.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(_role_home(current_user))

    if request.method == "POST":
        identifier = (request.form.get("identifier") or "").strip()
        password = request.form.get("password") or ""
        remember = bool(request.form.get("remember"))

        if not identifier or not password:
            flash("Please enter your email/username and password.", "danger")
            return render_template("auth/login.html", identifier=identifier), 400

        user = User.query.filter(
            (User.email == identifier.lower()) | (User.username == identifier)
        ).first()

        if not user or not user.check_password(password):
            log_activity(user.id if user else None, "LOGIN_FAILED", f"Failed login attempt for '{identifier}'")
            db.session.commit()
            flash("Invalid email/username or password.", "danger")
            return render_template("auth/login.html", identifier=identifier), 401

        if not user.is_active:
            log_activity(user.id, "LOGIN_BLOCKED", "Deactivated user attempted login")
            db.session.commit()
            flash("This account is deactivated. Please contact an administrator.", "warning")
            return render_template("auth/login.html", identifier=identifier), 403

        if not user.is_verified:
            session["pending_verify_user_id"] = user.id
            active_otp = OtpVerification.query.filter_by(
                user_id=user.id, purpose="signup", used=False
            ).first()
            if not active_otp or active_otp.expires_at < utcnow():
                _issue_signup_otp(user)
            flash("Please verify your email address using the 6-digit OTP before signing in.", "warning")
            return redirect(url_for("auth.verify_signup_otp"))

        login_user(user, remember=remember)
        session.permanent = True
        log_activity(user.id, "LOGIN_SUCCESS", f"{user.role.capitalize()} signed in")
        db.session.commit()

        next_url = request.args.get("next") or request.form.get("next")
        if next_url and is_safe_redirect_url(next_url):
            if next_url.startswith("/admin") and not user.is_admin:
                return redirect(_role_home(user))
            return redirect(next_url)

        flash(f"Welcome back, {user.full_name}!", "success")
        return redirect(_role_home(user))

    return render_template("auth/login.html", identifier="")


@auth_bp.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user.is_authenticated:
        return redirect(_role_home(current_user))

    form_data = {"full_name": "", "username": "", "email": ""}
    if request.method == "POST":
        raw_name = request.form.get("full_name", "")
        raw_username = request.form.get("username", "")
        raw_email = request.form.get("email", "")
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        form_data = {
            "full_name": raw_name.strip(),
            "username": raw_username.strip(),
            "email": raw_email.strip().lower(),
        }

        try:
            full_name = validate_full_name(raw_name)
            username = validate_username(raw_username)
            email = validate_email(raw_email)
            validate_password_strength(password)
            if password != confirm:
                raise ValueError("Password and confirm password do not match.")
        except ValueError as exc:
            flash(str(exc), "danger")
            return render_template("auth/signup.html", form_data=form_data), 400

        if User.query.filter_by(username=username).first():
            flash("That username is already taken. Please choose another.", "danger")
            return render_template("auth/signup.html", form_data=form_data), 409
        if User.query.filter_by(email=email).first():
            flash("An account with that email address already exists.", "danger")
            return render_template("auth/signup.html", form_data=form_data), 409

        # Public registrations always receive the 'user' role and require OTP verification
        user = User(
            full_name=full_name,
            username=username,
            email=email,
            role="user",
            is_active=True,
            is_verified=False,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        get_or_create_preferences(user.id)
        log_activity(user.id, "USER_REGISTERED", f"New user registered (pending verification): {user.username}")
        db.session.commit()

        _issue_signup_otp(user)
        session["pending_verify_user_id"] = user.id
        flash("Account created! Enter the 6-digit verification OTP sent to your email.", "info")
        return redirect(url_for("auth.verify_signup_otp"))

    return render_template("auth/signup.html", form_data=form_data)


@auth_bp.route("/verify-signup-otp", methods=["GET", "POST"])
def verify_signup_otp():
    if current_user.is_authenticated:
        return redirect(_role_home(current_user))

    uid = session.get("pending_verify_user_id")
    user = db.session.get(User, uid) if uid else None
    if not user:
        flash("No pending account verification found. Please sign up or sign in.", "warning")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        otp = (request.form.get("otp") or "").strip()
        if not otp.isdigit() or len(otp) != 6:
            flash("Please enter the 6-digit verification code.", "danger")
            return render_template("auth/verify_signup_otp.html", masked_email=user.email), 400

        record = (
            OtpVerification.query.filter_by(user_id=user.id, purpose="signup", used=False)
            .order_by(OtpVerification.id.desc())
            .first()
        )
        if not record or record.expires_at < utcnow():
            flash("Your verification code has expired or is invalid. Please request a new code.", "danger")
            return render_template("auth/verify_signup_otp.html", masked_email=user.email), 400

        if record.attempts >= record.max_attempts:
            record.used = True
            db.session.commit()
            flash("Too many failed attempts. Please request a new verification code.", "danger")
            return render_template("auth/verify_signup_otp.html", masked_email=user.email), 429

        expected_hash = _hash_secret(f"signup:{user.id}:{otp}")
        if not secrets.compare_digest(record.otp_hash, expected_hash):
            record.attempts += 1
            if record.attempts >= record.max_attempts:
                record.used = True
                db.session.commit()
                flash("Maximum verification attempts reached. Please request a new code.", "danger")
                return render_template("auth/verify_signup_otp.html", masked_email=user.email), 429
            db.session.commit()
            remaining = record.max_attempts - record.attempts
            flash(f"Invalid verification code. {remaining} attempt(s) remaining.", "danger")
            return render_template("auth/verify_signup_otp.html", masked_email=user.email), 400

        record.used = True
        user.is_verified = True
        session.pop("pending_verify_user_id", None)
        log_activity(user.id, "SIGNUP_OTP_VERIFIED", "Account email verified via OTP")
        db.session.commit()

        login_user(user)
        session.permanent = True
        flash("Email verified successfully! Welcome to TaskFlow.", "success")
        return redirect(url_for("user.dashboard"))

    return render_template("auth/verify_signup_otp.html", masked_email=user.email)


@auth_bp.post("/resend-signup-otp")
def resend_signup_otp():
    uid = session.get("pending_verify_user_id")
    user = db.session.get(User, uid) if uid else None
    if not user:
        flash("Session expired. Please sign in to continue verification.", "warning")
        return redirect(url_for("auth.login"))

    ok, msg = _issue_signup_otp(user)
    if not ok:
        flash(msg, "warning")
        return render_template("auth/verify_signup_otp.html", masked_email=user.email), 429

    flash(msg, "info")
    return redirect(url_for("auth.verify_signup_otp"))


@auth_bp.post("/logout")
@login_required
def logout():
    uid = current_user.id
    uname = current_user.username
    logout_user()
    session.clear()
    log_activity(uid, "LOGOUT", f"User {uname} signed out")
    db.session.commit()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        raw_email = request.form.get("email", "")
        try:
            email = validate_email(raw_email)
        except ValueError as exc:
            flash(str(exc), "danger")
            return render_template("auth/forgot_password.html"), 400

        now = utcnow()
        user = User.query.filter_by(email=email).first()
        if user and user.is_active:
            latest = (
                PasswordResetToken.query.filter_by(user_id=user.id, used=False)
                .order_by(PasswordResetToken.id.desc())
                .first()
            )
            # Resend throttling without revealing whether account exists
            if latest and (now - latest.last_sent_at).total_seconds() < OTP_RESEND_COOLDOWN_SECONDS:
                flash(
                    "Please wait a minute before requesting another recovery code. "
                    "If an active account matches that email, instructions have already been dispatched.",
                    "info",
                )
                return render_template("auth/forgot_password.html"), 429

            PasswordResetToken.query.filter_by(user_id=user.id, used=False).update({"used": True})
            raw_token = secrets.token_urlsafe(32)
            otp_code = f"{secrets.randbelow(1000000):06d}"
            expiry_mins = int(current_app.config.get("OTP_EXPIRY_MINUTES", 15))
            record = PasswordResetToken(
                user_id=user.id,
                token_hash=_hash_secret(raw_token),
                otp_hash=_hash_secret(f"{user.id}:{otp_code}"),
                attempts=0,
                max_attempts=OTP_MAX_ATTEMPTS,
                expires_at=now + timedelta(minutes=expiry_mins),
                last_sent_at=now,
                used=False,
            )
            db.session.add(record)
            log_activity(user.id, "PASSWORD_RESET_REQUESTED", "Single-use password reset token/OTP issued")
            db.session.commit()

            reset_url = url_for("auth.reset_password", token=raw_token, _external=True)
            send_password_reset_email(user.email, user.full_name, reset_url, otp_code, expiry_mins)

        # Generic non-enumerating response; never exposes OTP or internal mail config
        flash(
            "If an active account matches that email, password recovery instructions and a 6-digit OTP have been dispatched.",
            "info",
        )

    return render_template("auth/forgot_password.html")


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    token_hash = _hash_secret(token)
    record = PasswordResetToken.query.filter_by(token_hash=token_hash).first()

    if not record or record.used or record.expires_at < utcnow():
        flash("This password reset link is invalid or has expired. Please request a new one.", "danger")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        try:
            validate_password_strength(password)
            if password != confirm:
                raise ValueError("Password and confirm password do not match.")
        except ValueError as exc:
            flash(str(exc), "danger")
            return render_template("auth/reset_password.html", token=token), 400

        user = db.session.get(User, record.user_id)
        if not user or not user.is_active:
            flash("Unable to reset password for this account.", "danger")
            return redirect(url_for("auth.login"))

        user.set_password(password)
        record.used = True
        log_activity(user.id, "PASSWORD_RESET_COMPLETED", "Password updated using single-use reset token")
        db.session.commit()
        flash("Your password has been reset successfully. You may now sign in.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/reset_password.html", token=token)


@auth_bp.route("/reset-password-otp", methods=["GET", "POST"])
def reset_password_otp():
    if request.method == "POST":
        raw_email = request.form.get("email", "")
        otp = (request.form.get("otp") or "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        try:
            email = validate_email(raw_email)
            if not otp.isdigit() or len(otp) != 6:
                raise ValueError("Please enter the 6-digit OTP code.")
            validate_password_strength(password)
            if password != confirm:
                raise ValueError("Password and confirm password do not match.")
        except ValueError as exc:
            flash(str(exc), "danger")
            return render_template("auth/reset_password_otp.html", email=raw_email), 400

        user = User.query.filter_by(email=email, is_active=True).first()
        record = (
            PasswordResetToken.query.filter_by(user_id=user.id, used=False)
            .order_by(PasswordResetToken.id.desc())
            .first()
            if user
            else None
        )
        if not user or not record or record.expires_at < utcnow():
            flash("Invalid or expired OTP code.", "danger")
            return render_template("auth/reset_password_otp.html", email=email), 400

        if record.attempts >= record.max_attempts:
            record.used = True
            db.session.commit()
            flash("Too many failed OTP attempts. Please request a new reset code.", "danger")
            return render_template("auth/reset_password_otp.html", email=email), 429

        expected_hash = _hash_secret(f"{user.id}:{otp}")
        if not record.otp_hash or not secrets.compare_digest(record.otp_hash, expected_hash):
            record.attempts += 1
            if record.attempts >= record.max_attempts:
                record.used = True
            db.session.commit()
            flash("Invalid or expired OTP code.", "danger")
            return render_template("auth/reset_password_otp.html", email=email), 400

        user.set_password(password)
        record.used = True
        log_activity(user.id, "PASSWORD_RESET_COMPLETED", "Password updated using 6-digit OTP")
        db.session.commit()
        flash("Password reset via OTP succeeded. Please sign in.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/reset_password_otp.html", email=request.args.get("email", ""))
