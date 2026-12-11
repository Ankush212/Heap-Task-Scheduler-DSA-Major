"""SQLAlchemy models for TaskFlow multi-user priority scheduler, notifications, and support."""
from datetime import datetime, timezone
from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash
from scheduler_base import PRIORITY_LABELS

db = SQLAlchemy()

TICKET_CATEGORIES = (
    "General Query",
    "Technical Issue",
    "Login and Account Problem",
    "Task Scheduler Issue",
    "Heap Visualization Issue",
    "Benchmarking Issue",
    "Other",
)

TICKET_STATUSES = (
    "Open",
    "In Progress",
    "Waiting for User",
    "Resolved",
    "Closed",
)


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(16), nullable=False, default="user")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    is_verified = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    # Persistent per-user scheduler state & statistics
    next_arrival_order = db.Column(db.Integer, nullable=False, default=0)
    insert_ops = db.Column(db.Integer, nullable=False, default=0)
    extract_ops = db.Column(db.Integer, nullable=False, default=0)
    total_insert_us = db.Column(db.Float, nullable=False, default=0.0)
    total_extract_us = db.Column(db.Float, nullable=False, default=0.0)

    tasks = db.relationship("Task", backref="owner", lazy="dynamic", cascade="all, delete-orphan")
    activity_logs = db.relationship("ActivityLog", backref="user", lazy="dynamic", cascade="all, delete-orphan")
    reset_tokens = db.relationship("PasswordResetToken", backref="user", lazy="dynamic", cascade="all, delete-orphan")
    otp_codes = db.relationship("OtpVerification", backref="user", lazy="dynamic", cascade="all, delete-orphan")
    benchmark_runs = db.relationship("BenchmarkRun", backref="user", lazy="dynamic", cascade="all, delete-orphan")
    support_tickets = db.relationship("SupportTicket", backref="owner", lazy="dynamic", cascade="all, delete-orphan")
    notifications = db.relationship("Notification", backref="user", lazy="dynamic", cascade="all, delete-orphan")
    notification_preference = db.relationship(
        "NotificationPreference",
        backref="user",
        uselist=False,
        cascade="all, delete-orphan",
    )

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def to_public_dict(self):
        return {
            "id": self.id,
            "full_name": self.full_name,
            "username": self.username,
            "email": self.email,
            "role": self.role,
            "is_active": self.is_active,
            "is_verified": self.is_verified,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "insert_ops": self.insert_ops,
            "extract_ops": self.extract_ops,
        }


class Task(db.Model):
    __tablename__ = "tasks"
    __table_args__ = (
        db.UniqueConstraint("user_id", "task_id", name="uq_user_task_id"),
        db.CheckConstraint("priority >= 1 AND priority <= 5", name="ck_task_priority"),
    )

    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.String(64), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    priority = db.Column(db.Integer, nullable=False)
    arrival_order = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self, include_owner=False):
        data = {
            "id": self.id,
            "task_id": self.task_id,
            "user_id": self.user_id,
            "name": self.name,
            "description": self.description,
            "priority": self.priority,
            "label": PRIORITY_LABELS.get(self.priority, "Unknown"),
            "arrival": self.arrival_order,
            "arrival_order": self.arrival_order,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
        }
        if include_owner and self.owner:
            data["owner_username"] = self.owner.username
            data["owner_name"] = self.owner.full_name
        return data


class ActivityLog(db.Model):
    __tablename__ = "activity_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    action = db.Column(db.String(80), nullable=False, index=True)
    details = db.Column(db.Text, nullable=False, default="")
    timestamp = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "username": self.user.username if self.user else "system",
            "full_name": self.user.full_name if self.user else "System",
            "action": self.action,
            "details": self.details,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
        }


class PasswordResetToken(db.Model):
    __tablename__ = "password_reset_tokens"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = db.Column(db.String(128), unique=True, nullable=False, index=True)
    otp_hash = db.Column(db.String(128), nullable=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    max_attempts = db.Column(db.Integer, nullable=False, default=5)
    expires_at = db.Column(db.DateTime, nullable=False)
    last_sent_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    used = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class OtpVerification(db.Model):
    __tablename__ = "otp_verifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    purpose = db.Column(db.String(32), nullable=False, index=True)  # 'signup', 'login'
    otp_hash = db.Column(db.String(128), nullable=False)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    max_attempts = db.Column(db.Integer, nullable=False, default=5)
    expires_at = db.Column(db.DateTime, nullable=False)
    last_sent_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    used = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class BenchmarkRun(db.Model):
    __tablename__ = "benchmark_runs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    scope = db.Column(db.String(32), nullable=False, default="custom")
    sizes_json = db.Column(db.Text, nullable=False)
    reps = db.Column(db.Integer, nullable=False)
    summary_json = db.Column(db.Text, nullable=False)
    environment_json = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class SupportTicket(db.Model):
    __tablename__ = "support_tickets"

    id = db.Column(db.Integer, primary_key=True)
    ticket_number = db.Column(db.String(32), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    subject = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(64), nullable=False, index=True)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(32), nullable=False, default="Open", index=True)
    attachment_filename = db.Column(db.String(128), nullable=True)
    attachment_original_name = db.Column(db.String(200), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    replies = db.relationship(
        "SupportReply",
        backref="ticket",
        lazy="dynamic",
        cascade="all, delete-orphan",
        order_by="SupportReply.created_at.asc(), SupportReply.id.asc()",
    )

    def to_dict(self, include_owner=False, include_replies=False):
        data = {
            "id": self.id,
            "ticket_number": self.ticket_number,
            "user_id": self.user_id,
            "subject": self.subject,
            "category": self.category,
            "message": self.message,
            "status": self.status,
            "has_attachment": bool(self.attachment_filename),
            "attachment_original_name": self.attachment_original_name,
            "reply_count": self.replies.count(),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_owner and self.owner:
            data["owner"] = {
                "id": self.owner.id,
                "full_name": self.owner.full_name,
                "username": self.owner.username,
                "email": self.owner.email,
                "role": self.owner.role,
                "is_active": self.owner.is_active,
            }
        if include_replies:
            data["replies"] = [r.to_dict() for r in self.replies.all()]
        return data


class SupportReply(db.Model):
    __tablename__ = "support_replies"

    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    sender_role = db.Column(db.String(16), nullable=False)  # 'user' or 'admin'
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    sender = db.relationship("User", foreign_keys=[sender_id])

    def to_dict(self):
        return {
            "id": self.id,
            "ticket_id": self.ticket_id,
            "sender_id": self.sender_id,
            "sender_role": self.sender_role,
            "sender_name": self.sender.full_name if self.sender else ("Support Admin" if self.sender_role == "admin" else "User"),
            "sender_username": self.sender.username if self.sender else "system",
            "message": self.message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(160), nullable=False)
    message = db.Column(db.Text, nullable=False)
    notification_type = db.Column(db.String(40), nullable=False, default="system_update", index=True)
    is_read = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "title": self.title,
            "message": self.message,
            "notification_type": self.notification_type,
            "is_read": self.is_read,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class NotificationPreference(db.Model):
    __tablename__ = "notification_preferences"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    email_notifications = db.Column(db.Boolean, nullable=False, default=True)
    task_notifications = db.Column(db.Boolean, nullable=False, default=True)
    admin_announcements = db.Column(db.Boolean, nullable=False, default=True)
    system_updates = db.Column(db.Boolean, nullable=False, default=True)

    def to_dict(self):
        return {
            "email_notifications": self.email_notifications,
            "task_notifications": self.task_notifications,
            "admin_announcements": self.admin_announcements,
            "system_updates": self.system_updates,
        }


class Announcement(db.Model):
    __tablename__ = "announcements"

    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    title = db.Column(db.String(160), nullable=False)
    message = db.Column(db.Text, nullable=False)
    target_scope = db.Column(db.String(24), nullable=False, default="all")  # 'all' or 'selected'
    recipient_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    admin = db.relationship("User", foreign_keys=[admin_id])

    def to_dict(self):
        return {
            "id": self.id,
            "admin_username": self.admin.username if self.admin else "system",
            "title": self.title,
            "message": self.message,
            "target_scope": self.target_scope,
            "recipient_count": self.recipient_count,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
