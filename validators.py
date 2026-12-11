"""Input validation helpers for authentication, profiles, and scheduling APIs."""
import re
from urllib.parse import urlparse

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")


def validate_email(email: str) -> str:
    val = (email or "").strip().lower()
    if not val or len(val) > 120 or not EMAIL_RE.match(val):
        raise ValueError("Please enter a valid email address.")
    return val


def validate_username(username: str) -> str:
    val = (username or "").strip()
    if not USERNAME_RE.match(val):
        raise ValueError("Username must be 3-32 characters (letters, numbers, _, ., -).")
    return val


def validate_full_name(name: str) -> str:
    val = " ".join((name or "").strip().split())
    if len(val) < 2 or len(val) > 120:
        raise ValueError("Full name must be between 2 and 120 characters.")
    return val


def validate_password_strength(password: str) -> str:
    if not password or len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if len(password) > 128:
        raise ValueError("Password must be 128 characters or fewer.")
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        raise ValueError("Password must include at least one letter and one number.")
    return password


def is_safe_redirect_url(target: str) -> bool:
    if not target:
        return False
    parsed = urlparse(target)
    return parsed.scheme == "" and parsed.netloc == "" and target.startswith("/") and not target.startswith("//")
