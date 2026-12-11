"""Application configuration loaded from environment and .env.
Supports both MySQL (via PyMySQL) and SQLite."""
from datetime import timedelta
import os
import secrets
from urllib.parse import quote_plus
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _get_or_create_secret(instance_dir: str) -> str:
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key
    os.makedirs(instance_dir, exist_ok=True)
    key_file = os.path.join(instance_dir, ".secret_key")
    if os.path.exists(key_file):
        with open(key_file, "r", encoding="utf-8") as f:
            val = f.read().strip()
            if val:
                return val
    generated = secrets.token_hex(32)
    with open(key_file, "w", encoding="utf-8") as f:
        f.write(generated)
    return generated


def build_database_uri(instance_dir: str) -> str:
    explicit_url = os.environ.get("DATABASE_URL", "").strip()
    if explicit_url:
        return explicit_url

    db_type = os.environ.get("DB_TYPE", "mysql").strip().lower()
    if db_type == "mysql":
        host = os.environ.get("MYSQL_HOST", "127.0.0.1").strip()
        port = os.environ.get("MYSQL_PORT", "3306").strip()
        user = os.environ.get("MYSQL_USER", "root").strip()
        password = os.environ.get("MYSQL_PASSWORD", "")
        database = os.environ.get("MYSQL_DATABASE", "taskflow_db").strip()
        auth = f"{quote_plus(user)}:{quote_plus(password)}" if password else quote_plus(user)
        return f"mysql+pymysql://{auth}@{host}:{port}/{database}?charset=utf8mb4"

    return "sqlite:///" + os.path.join(instance_dir, "taskflow.db").replace("\\", "/")


def build_engine_options(uri: str) -> dict:
    if uri.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    return {"pool_pre_ping": True, "pool_recycle": 280}


class Config:
    BASE_DIR = BASE_DIR
    INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
    SQLALCHEMY_DATABASE_URI = build_database_uri(INSTANCE_DIR)
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = build_engine_options(SQLALCHEMY_DATABASE_URI)

    MYSQL_HOST = os.environ.get("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = int(os.environ.get("MYSQL_PORT", "3306"))
    MYSQL_USER = os.environ.get("MYSQL_USER", "root")
    MYSQL_PASSWORD = os.environ.get("MYSQL_PASSWORD", "")
    MYSQL_DATABASE = os.environ.get("MYSQL_DATABASE", "taskflow_db")

    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    REMEMBER_COOKIE_DURATION = timedelta(days=7)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"

    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600

    # SMTP & OTP configuration
    SMTP_SERVER = os.environ.get("SMTP_SERVER", "smtp.gmail.com")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
    SMTP_USE_TLS = os.environ.get("SMTP_USE_TLS", "True").lower() == "true"
    SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_SENDER_NAME = os.environ.get("SMTP_SENDER_NAME", "TaskFlow Scheduler")
    SMTP_SENDER_EMAIL = os.environ.get("SMTP_SENDER_EMAIL", os.environ.get("SMTP_USERNAME", ""))
    OTP_EXPIRY_MINUTES = int(os.environ.get("OTP_EXPIRY_MINUTES", "15"))

    FLASK_ENV = os.environ.get("FLASK_ENV", "development")

    @staticmethod
    def init_app(app):
        os.makedirs(Config.INSTANCE_DIR, exist_ok=True)
        if not app.config.get("SECRET_KEY"):
            app.config["SECRET_KEY"] = _get_or_create_secret(Config.INSTANCE_DIR)
        uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = build_engine_options(uri)
