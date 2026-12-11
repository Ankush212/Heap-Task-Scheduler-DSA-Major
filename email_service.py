"""Backend-only SMTP messaging, authentication OTP, and application email notifications."""
from email.message import EmailMessage
import html
import smtplib
from flask import current_app


PLACEHOLDER_PASSWORDS = {
    "",
    "your_16_char_gmail_app_password",
    "your-app-password",
    "changeme",
    "placeholder",
}


def is_smtp_configured(app=None) -> bool:
    """Return True only when real SMTP credentials are configured and not testing."""
    cfg = (app or current_app).config
    if cfg.get("TESTING"):
        return False
    server = str(cfg.get("SMTP_SERVER", "")).strip()
    username = str(cfg.get("SMTP_USERNAME", "")).strip()
    password = str(cfg.get("SMTP_PASSWORD", "")).strip()
    return bool(server and username and password and password not in PLACEHOLDER_PASSWORDS)


def smtp_status_summary(app=None) -> dict:
    """Internal admin-only diagnostic summary (never exposes credentials or user-facing config)."""
    configured = is_smtp_configured(app)
    return {
        "configured": configured,
        "status": "Active" if configured else "Standby (Local Development)",
    }


def send_email(to_email: str, subject: str, html_body: str, text_body: str) -> tuple[bool, str]:
    """Send an email via configured backend SMTP server."""
    cfg = current_app.config
    if not is_smtp_configured():
        return False, "Mail delivery is currently in local standby mode."

    msg = EmailMessage()
    sender_name = cfg.get("SMTP_SENDER_NAME", "TaskFlow Scheduler")
    sender_email = cfg.get("SMTP_SENDER_EMAIL") or cfg.get("SMTP_USERNAME")
    msg["Subject"] = subject
    msg["From"] = f"{sender_name} <{sender_email}>"
    msg["To"] = to_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    try:
        server = cfg.get("SMTP_SERVER", "smtp.gmail.com")
        port = int(cfg.get("SMTP_PORT", 587))
        with smtplib.SMTP(server, port, timeout=10) as smtp:
            if cfg.get("SMTP_USE_TLS", True):
                smtp.starttls()
            smtp.login(cfg["SMTP_USERNAME"], cfg["SMTP_PASSWORD"])
            smtp.send_message(msg)
        return True, "Email dispatched."
    except Exception:
        return False, "Email delivery failed."


def send_signup_otp_email(to_email: str, full_name: str, otp_code: str, expiry_minutes: int) -> tuple[bool, str]:
    safe_name = html.escape(full_name)
    subject = "TaskFlow – Verify Your Account (OTP)"
    text_body = (
        f"Hello {full_name},\n\n"
        f"Welcome to TaskFlow! Use the following single-use verification OTP to activate your account:\n\n"
        f"Verification OTP: {otp_code}\n\n"
        f"This code expires in {expiry_minutes} minutes.\n"
    )
    html_body = f"""
    <div style="font-family:Inter,Arial,sans-serif;max-width:540px;margin:0 auto;padding:24px;background:#F4F7FA;color:#1E293B;">
      <div style="background:#101B2B;color:#FFFFFF;padding:20px 24px;border-radius:12px 12px 0 0;">
        <h2 style="margin:0;font-size:20px;color:#10B981;">TaskFlow – Account Verification</h2>
      </div>
      <div style="background:#FFFFFF;padding:24px;border:1px solid #E2E8F0;border-top:0;border-radius:0 0 12px 12px;">
        <p>Hello <strong>{safe_name}</strong>,</p>
        <p>Enter this single-use 6-digit OTP to verify your email address and activate your workspace:</p>
        <div style="margin:18px 0;padding:16px;background:#F4F7FA;border:1px solid #E2E8F0;border-radius:10px;text-align:center;">
          <div style="font-size:28px;font-weight:700;letter-spacing:6px;color:#0D9488;">{otp_code}</div>
        </div>
        <p style="font-size:13px;color:#64748B;">Valid for {expiry_minutes} minutes · Single-use only.</p>
      </div>
    </div>
    """
    return send_email(to_email, subject, html_body, text_body)


def send_login_otp_email(to_email: str, full_name: str, otp_code: str, expiry_minutes: int) -> tuple[bool, str]:
    safe_name = html.escape(full_name)
    subject = "TaskFlow – Sign-In Verification OTP"
    text_body = (
        f"Hello {full_name},\n\n"
        f"Your single-use sign-in verification OTP is: {otp_code}\n"
        f"Valid for {expiry_minutes} minutes.\n"
    )
    html_body = f"""
    <div style="font-family:Inter,Arial,sans-serif;max-width:540px;margin:0 auto;padding:24px;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:12px;">
      <h3 style="color:#101B2B;margin-top:0;">TaskFlow Sign-In Verification</h3>
      <p>Hello <strong>{safe_name}</strong>, enter this OTP to complete sign-in:</p>
      <div style="font-size:28px;font-weight:700;letter-spacing:6px;color:#0D9488;padding:12px;background:#F4F7FA;border-radius:8px;text-align:center;">{otp_code}</div>
      <p style="font-size:12px;color:#64748B;margin-bottom:0;">Valid for {expiry_minutes} minutes · Single-use only.</p>
    </div>
    """
    return send_email(to_email, subject, html_body, text_body)


def send_password_reset_email(to_email: str, full_name: str, reset_url: str, otp_code: str, expiry_minutes: int) -> tuple[bool, str]:
    safe_name = html.escape(full_name)
    subject = "TaskFlow – Password Reset Link & Verification OTP"
    text_body = (
        f"Hello {full_name},\n\n"
        f"You requested a password reset for your TaskFlow account.\n\n"
        f"One-Time Verification Code (OTP): {otp_code}\n"
        f"Direct Reset Link: {reset_url}\n\n"
        f"This code and link expire in {expiry_minutes} minutes and can only be used once.\n"
        f"If you did not request this, you can safely ignore this message.\n"
    )
    html_body = f"""
    <div style="font-family:Inter,Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px;background:#F4F7FA;color:#1E293B;">
      <div style="background:#101B2B;color:#FFFFFF;padding:20px 24px;border-radius:12px 12px 0 0;">
        <h2 style="margin:0;font-size:20px;color:#10B981;">TaskFlow – Intelligent Priority Scheduler</h2>
        <p style="margin:4px 0 0;font-size:13px;color:#CBD5E1;">Account Security &amp; Password Recovery</p>
      </div>
      <div style="background:#FFFFFF;padding:24px;border:1px solid #E2E8F0;border-top:0;border-radius:0 0 12px 12px;">
        <p>Hello <strong>{safe_name}</strong>,</p>
        <p>We received a request to reset your TaskFlow password. Use either the 6-digit OTP code or the single-use reset link below:</p>
        <div style="margin:18px 0;padding:16px;background:#F4F7FA;border:1px solid #E2E8F0;border-radius:10px;text-align:center;">
          <div style="font-size:12px;color:#64748B;text-transform:uppercase;letter-spacing:1px;">Verification OTP</div>
          <div style="font-size:28px;font-weight:700;letter-spacing:6px;color:#101B2B;margin-top:4px;">{otp_code}</div>
        </div>
        <p style="text-align:center;margin:20px 0;">
          <a href="{reset_url}" style="display:inline-block;padding:12px 24px;background:#0D9488;color:#FFFFFF;text-decoration:none;border-radius:8px;font-weight:600;">Reset Password</a>
        </p>
        <p style="font-size:13px;color:#64748B;">Valid for {expiry_minutes} minutes · Single-use only. If you did not request this, ignore this email.</p>
      </div>
    </div>
    """
    return send_email(to_email, subject, html_body, text_body)


def send_application_notification_email(to_email: str, full_name: str, title: str, message: str) -> tuple[bool, str]:
    """Send non-OTP application notifications (support updates, announcements, task updates)."""
    safe_name = html.escape(full_name)
    safe_title = html.escape(title)
    safe_message = html.escape(message)
    subject = f"TaskFlow Notification – {title}"
    text_body = f"Hello {full_name},\n\n{title}\n\n{message}\n\n— TaskFlow"
    html_body = f"""
    <div style="font-family:Inter,Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px;background:#F4F7FA;color:#1E293B;">
      <div style="background:#101B2B;color:#FFFFFF;padding:18px 24px;border-radius:12px 12px 0 0;">
        <h3 style="margin:0;font-size:18px;color:#10B981;">TaskFlow Notification</h3>
      </div>
      <div style="background:#FFFFFF;padding:24px;border:1px solid #E2E8F0;border-top:0;border-radius:0 0 12px 12px;">
        <p>Hello <strong>{safe_name}</strong>,</p>
        <h4 style="margin:8px 0;color:#101B2B;">{safe_title}</h4>
        <p style="color:#475569;line-height:1.5;">{safe_message}</p>
      </div>
    </div>
    """
    return send_email(to_email, subject, html_body, text_body)
