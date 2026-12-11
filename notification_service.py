"""Application notification center & user preference service (separate from OTP auth)."""
from email_service import send_application_notification_email
from models import ActivityLog, Announcement, Notification, NotificationPreference, User, db, utcnow


def get_or_create_preferences(user_id: int) -> NotificationPreference:
    pref = NotificationPreference.query.filter_by(user_id=user_id).first()
    if not pref:
        pref = NotificationPreference(
            user_id=user_id,
            email_notifications=True,
            task_notifications=True,
            admin_announcements=True,
            system_updates=True,
        )
        db.session.add(pref)
        db.session.flush()
    return pref


def _category_enabled(pref: NotificationPreference, notification_type: str) -> bool:
    if notification_type == "task_completed":
        return bool(pref.task_notifications)
    if notification_type == "admin_announcement":
        return bool(pref.admin_announcements)
    if notification_type == "system_update":
        return bool(pref.system_updates)
    # Support replies and account updates always notify in-app; email respects email_notifications
    return True


def notify_user(
    user_id: int,
    title: str,
    message: str,
    notification_type: str = "system_update",
    commit: bool = False,
) -> Notification | None:
    """Create an in-app notification and optionally send an email per user preferences."""
    user = db.session.get(User, user_id)
    if not user:
        return None
    pref = get_or_create_preferences(user.id)
    if not _category_enabled(pref, notification_type):
        return None

    notif = Notification(
        user_id=user.id,
        title=title[:160],
        message=message,
        notification_type=notification_type,
        is_read=False,
        created_at=utcnow(),
    )
    db.session.add(notif)

    if pref.email_notifications:
        send_application_notification_email(user.email, user.full_name, title, message)

    if commit:
        db.session.commit()
    return notif


def publish_announcement(
    admin_user: User,
    title: str,
    message: str,
    target_scope: str = "all",
    selected_user_ids: list[int] | None = None,
) -> tuple[Announcement, int]:
    """Publish an admin announcement to all active users or a selected subset."""
    if target_scope == "selected" and selected_user_ids:
        recipients = User.query.filter(
            User.id.in_(selected_user_ids),
            User.is_active.is_(True),
        ).all()
    else:
        target_scope = "all"
        recipients = User.query.filter_by(is_active=True).all()

    delivered = 0
    for u in recipients:
        notif = notify_user(
            u.id,
            title=title,
            message=message,
            notification_type="admin_announcement",
            commit=False,
        )
        if notif is not None:
            delivered += 1

    ann = Announcement(
        admin_id=admin_user.id,
        title=title[:160],
        message=message,
        target_scope=target_scope,
        recipient_count=delivered,
        created_at=utcnow(),
    )
    db.session.add(ann)
    db.session.add(
        ActivityLog(
            user_id=admin_user.id,
            action="ADMIN_ANNOUNCEMENT_PUBLISHED",
            details=f"Published announcement '{title}' ({target_scope}, {delivered} recipient(s))",
            timestamp=utcnow(),
        )
    )
    db.session.commit()
    return ann, delivered
