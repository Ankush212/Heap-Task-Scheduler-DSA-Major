"""TaskFlow – Intelligent Priority Scheduler Flask Application."""
from datetime import datetime
import os
import shutil
import click
from flask import Flask, jsonify, redirect, render_template, request, url_for
from flask_login import LoginManager
from flask_wtf.csrf import CSRFError, CSRFProtect
import pymysql
from sqlalchemy import inspect, text
from config import Config, build_engine_options
from models import ActivityLog, User, db, utcnow
from validators import (
    validate_email,
    validate_full_name,
    validate_password_strength,
    validate_username,
)

login_manager = LoginManager()
csrf = CSRFProtect()


def _ensure_mysql_database(app: Flask):
    """Create the target MySQL database if it does not already exist."""
    uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
    if not uri.startswith("mysql+pymysql://"):
        return
    conn = pymysql.connect(
        host=app.config.get("MYSQL_HOST", "127.0.0.1"),
        port=int(app.config.get("MYSQL_PORT", 3306)),
        user=app.config.get("MYSQL_USER", "root"),
        password=app.config.get("MYSQL_PASSWORD", ""),
        charset="utf8mb4",
        autocommit=True,
    )
    db_name = app.config.get("MYSQL_DATABASE", "taskflow_db").replace("`", "")
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
    finally:
        conn.close()


def _backup_sqlite_if_needed(app: Flask):
    """Back up an existing SQLite database file before applying schema initialization."""
    uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
    if not uri.startswith("sqlite:///") or ":memory:" in uri:
        return
    raw_path = uri.replace("sqlite:///", "", 1)
    if not os.path.isabs(raw_path):
        raw_path = os.path.join(app.instance_path, raw_path)
    if not os.path.exists(raw_path) or os.path.getsize(raw_path) == 0:
        return

    inspector = inspect(db.engine)
    existing_tables = set(inspector.get_table_names())
    expected_tables = {
        "users",
        "tasks",
        "activity_logs",
        "password_reset_tokens",
        "otp_verifications",
        "benchmark_runs",
        "support_tickets",
        "support_replies",
        "notifications",
        "notification_preferences",
        "announcements",
    }
    if existing_tables and not expected_tables.issubset(existing_tables):
        backup_dir = os.path.join(app.instance_path, "backups")
        os.makedirs(backup_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = os.path.join(backup_dir, f"taskflow_backup_{stamp}.db")
        shutil.copy2(raw_path, backup_path)
        print(f"[INFO] Backed up existing SQLite database to {backup_path}", flush=True)


def _apply_safe_column_upgrades():
    """Add new columns to pre-existing tables without dropping or altering existing rows."""
    inspector = inspect(db.engine)
    tables = set(inspector.get_table_names())
    dialect = db.engine.dialect.name

    if "users" in tables:
        user_cols = {c["name"] for c in inspector.get_columns("users")}
        if "is_verified" not in user_cols:
            default_true = "1" if dialect in ("sqlite", "mysql") else "TRUE"
            db.session.execute(
                text(f"ALTER TABLE users ADD COLUMN is_verified BOOLEAN NOT NULL DEFAULT {default_true}")
            )
            db.session.commit()

    if "password_reset_tokens" in tables:
        prt_cols = {c["name"] for c in inspector.get_columns("password_reset_tokens")}
        if "attempts" not in prt_cols:
            db.session.execute(text("ALTER TABLE password_reset_tokens ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0"))
        if "max_attempts" not in prt_cols:
            db.session.execute(text("ALTER TABLE password_reset_tokens ADD COLUMN max_attempts INTEGER NOT NULL DEFAULT 5"))
        if "last_sent_at" not in prt_cols:
            now_expr = "CURRENT_TIMESTAMP"
            db.session.execute(text(f"ALTER TABLE password_reset_tokens ADD COLUMN last_sent_at DATETIME NOT NULL DEFAULT {now_expr}"))
        db.session.commit()


def init_database(app: Flask):
    with app.app_context():
        _ensure_mysql_database(app)
        _backup_sqlite_if_needed(app)
        _apply_safe_column_upgrades()
        db.create_all()


def create_app(test_config=None):
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
    Config.init_app(app)
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = build_engine_options(
        app.config.get("SQLALCHEMY_DATABASE_URI", "")
    )

    app.bench = None

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to access TaskFlow."
    login_manager.login_message_category = "warning"

    @login_manager.user_loader
    def load_user(user_id):
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return None
        user = db.session.get(User, uid)
        if not user or not user.is_active:
            return None
        return user

    @login_manager.unauthorized_handler
    def unauthorized():
        if request.path.startswith("/api/"):
            return jsonify(error="Authentication required."), 401
        return redirect(url_for("auth.login", next=request.path))

    # Register modular blueprints
    from auth_routes import auth_bp
    from user_routes import user_bp
    from admin_routes import admin_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(user_bp)
    app.register_blueprint(admin_bp)

    # Error handlers
    @app.errorhandler(CSRFError)
    def handle_csrf_error(e):
        if request.path.startswith("/api/"):
            return jsonify(error=f"CSRF validation failed: {e.description}"), 400
        return render_template("errors/403.html", message="Security token expired or missing. Please refresh and try again."), 400

    @app.errorhandler(403)
    def forbidden(e):
        if request.path.startswith("/api/"):
            return jsonify(error="Forbidden."), 403
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith("/api/"):
            return jsonify(error="Resource not found."), 404
        return render_template("errors/404.html"), 404

    @app.errorhandler(Exception)
    def internal_error(e):
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            if request.path.startswith("/api/"):
                return jsonify(error=e.description), e.code
            return render_template("errors/404.html", message=e.description, code=e.code), e.code
        if request.path.startswith("/api/"):
            return jsonify(error=f"Internal error: {e}"), 500
        return render_template("errors/404.html", message="An unexpected server error occurred.", code=500), 500

    # CLI commands
    @app.cli.command("test-db")
    def test_db_command():
        """Verify database connection (MySQL or SQLite)."""
        try:
            init_database(app)
            with app.app_context():
                db.session.execute(text("SELECT 1"))
                dialect = db.engine.dialect.name.upper()
                click.secho(f"{dialect} connection verified successfully!", fg="green")
        except Exception as exc:
            click.secho(f"Database connection failed: {exc}", fg="red")
            click.echo("Check DB_TYPE, MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_PASSWORD, and MYSQL_DATABASE in .env")
            raise SystemExit(1)

    @app.cli.command("init-db")
    def init_db_command():
        """Initialize database tables safely (auto-creates MySQL schema if needed)."""
        try:
            init_database(app)
            with app.app_context():
                dialect = db.engine.dialect.name.upper()
            click.secho(f"TaskFlow {dialect} database initialized successfully.", fg="green")
        except Exception as exc:
            click.secho(f"Database initialization failed: {exc}", fg="red")
            click.echo("Verify your MySQL credentials in .env (MYSQL_USER / MYSQL_PASSWORD) and try again.")
            raise SystemExit(1)

    @app.cli.command("create-admin")
    def create_admin_command():
        """Securely create an administrator account from the CLI."""
        init_database(app)
        click.echo("=== TaskFlow Secure Admin Provisioning ===")
        while True:
            raw_name = click.prompt("Full Name")
            try:
                full_name = validate_full_name(raw_name)
                break
            except ValueError as exc:
                click.secho(f"Error: {exc}", fg="red")

        while True:
            raw_username = click.prompt("Username")
            try:
                username = validate_username(raw_username)
                if User.query.filter_by(username=username).first():
                    raise ValueError(f"Username '{username}' already exists.")
                break
            except ValueError as exc:
                click.secho(f"Error: {exc}", fg="red")

        while True:
            raw_email = click.prompt("Email Address")
            try:
                email = validate_email(raw_email)
                if User.query.filter_by(email=email).first():
                    raise ValueError(f"Email '{email}' already exists.")
                break
            except ValueError as exc:
                click.secho(f"Error: {exc}", fg="red")

        while True:
            password = click.prompt("Password", hide_input=True, confirmation_prompt=True)
            try:
                validate_password_strength(password)
                break
            except ValueError as exc:
                click.secho(f"Error: {exc}", fg="red")

        admin = User(
            full_name=full_name,
            username=username,
            email=email,
            role="admin",
            is_active=True,
        )
        admin.set_password(password)
        db.session.add(admin)
        db.session.flush()
        db.session.add(
            ActivityLog(
                user_id=admin.id,
                action="ADMIN_CREATED_CLI",
                details=f"Administrator '{admin.username}' provisioned via flask create-admin",
                timestamp=utcnow(),
            )
        )
        db.session.commit()
        click.secho(f"Administrator '{admin.username}' created successfully (ID #{admin.id}).", fg="green")

    if not app.config.get("TESTING"):
        try:
            init_database(app)
        except Exception as exc:
            print(f"[WARN] Database auto-init skipped ({exc}). Configure .env and run 'flask --app app init-db'.", flush=True)

    return app


if __name__ == "__main__":
    app = create_app()
    app.run(host="127.0.0.1", port=5000, debug=False)
