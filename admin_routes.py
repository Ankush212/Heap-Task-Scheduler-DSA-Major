"""Role-protected Administrator Panel routes and system management APIs."""
from datetime import timedelta
from functools import wraps
import json
import os
from flask import Blueprint, current_app, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
import benchmark
from email_service import smtp_status_summary
from models import (
    ActivityLog,
    Announcement,
    BenchmarkRun,
    SupportReply,
    SupportTicket,
    TICKET_CATEGORIES,
    TICKET_STATUSES,
    Task,
    User,
    db,
    utcnow,
)
from notification_service import notify_user, publish_announcement
from scheduler_service import build_user_heap, log_activity
from validators import validate_email, validate_full_name, validate_password_strength

admin_bp = Blueprint("admin", __name__)


def admin_required(fn):
    @wraps(fn)
    @login_required
    def wrapper(*args, **kwargs):
        if not current_user.is_admin:
            if request.path.startswith("/api/"):
                return jsonify(error="Administrator privileges required."), 403
            return render_template("errors/403.html"), 403
        return fn(*args, **kwargs)

    return wrapper


def _err(msg, code=400):
    return jsonify(error=msg), code


def _compute_admin_overview() -> dict:
    total_users = User.query.count()
    active_users = User.query.filter_by(is_active=True).count()
    inactive_users = User.query.filter_by(is_active=False).count()

    total_tasks = Task.query.count()
    pending_tasks = Task.query.filter_by(status="pending").count()
    completed_tasks = Task.query.filter_by(status="completed").count()
    critical_tasks = Task.query.filter_by(status="pending", priority=1).count()

    totals = db.session.query(
        func.coalesce(func.sum(User.insert_ops), 0),
        func.coalesce(func.sum(User.extract_ops), 0),
    ).first()
    total_inserts = int(totals[0] or 0)
    total_extracts = int(totals[1] or 0)

    # Priority distribution across all pending tasks (or all tasks)
    dist = {str(p): 0 for p in range(1, 6)}
    for p, cnt in (
        db.session.query(Task.priority, func.count(Task.id))
        .filter_by(status="pending")
        .group_by(Task.priority)
        .all()
    ):
        dist[str(p)] = cnt

    # Real daily registration and task activity series (last 7 days)
    today = utcnow().date()
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    reg_counts = {d.isoformat(): 0 for d in days}
    task_created_counts = {d.isoformat(): 0 for d in days}
    task_completed_counts = {d.isoformat(): 0 for d in days}

    since = utcnow() - timedelta(days=7)
    for u in User.query.filter(User.created_at >= since).all():
        key = u.created_at.date().isoformat()
        if key in reg_counts:
            reg_counts[key] += 1
    for t in Task.query.filter(Task.created_at >= since).all():
        key = t.created_at.date().isoformat()
        if key in task_created_counts:
            task_created_counts[key] += 1
    for t in Task.query.filter(Task.completed_at.isnot(None), Task.completed_at >= since).all():
        key = t.completed_at.date().isoformat()
        if key in task_completed_counts:
            task_completed_counts[key] += 1

    # Verify per-user heap invariants independently (never mixing user queues)
    all_users = User.query.all()
    all_heaps_ok = True
    isolated_queues_active = 0
    for u in all_users:
        sched = build_user_heap(u)
        if len(sched) > 0:
            isolated_queues_active += 1
        if not sched.check_invariant():
            all_heaps_ok = False

    recent_users = User.query.order_by(User.created_at.desc(), User.id.desc()).limit(6).all()
    recent_logs = ActivityLog.query.order_by(ActivityLog.timestamp.desc(), ActivityLog.id.desc()).limit(10).all()
    recent_admin_actions = (
        ActivityLog.query.filter(ActivityLog.action.like("ADMIN_%"))
        .order_by(ActivityLog.timestamp.desc(), ActivityLog.id.desc())
        .limit(6)
        .all()
    )

    return {
        "cards": {
            "total_users": total_users,
            "active_users": active_users,
            "inactive_users": inactive_users,
            "total_tasks": total_tasks,
            "pending_tasks": pending_tasks,
            "completed_tasks": completed_tasks,
            "critical_tasks": critical_tasks,
            "total_inserts": total_inserts,
            "total_extracts": total_extracts,
        },
        "priority_distribution": dist,
        "charts": {
            "labels": [d.strftime("%b %d") for d in days],
            "registrations": [reg_counts[d.isoformat()] for d in days],
            "tasks_created": [task_created_counts[d.isoformat()] for d in days],
            "tasks_completed": [task_completed_counts[d.isoformat()] for d in days],
        },
        "recent_users": [u.to_public_dict() for u in recent_users],
        "recent_activity": [a.to_dict() for a in recent_logs],
        "recent_admin_actions": [a.to_dict() for a in recent_admin_actions],
        "health": {
            "all_heaps_invariant_ok": all_heaps_ok,
            "isolated_queues_active": isolated_queues_active,
            "total_queues": len(all_users),
            "smtp": smtp_status_summary(),
            "database": f"{db.engine.dialect.name.upper()} Connected",
        },
    }


# ---------------------------------------------------------------------------
# Admin Page Routes
# ---------------------------------------------------------------------------

@admin_bp.get("/admin")
@admin_bp.get("/admin/")
@admin_required
def index():
    return redirect(url_for("admin.dashboard"))


@admin_bp.get("/admin/dashboard")
@admin_required
def dashboard():
    overview = _compute_admin_overview()
    return render_template("admin/dashboard.html", overview=overview)


@admin_bp.get("/admin/users")
@admin_required
def users_page():
    return render_template("admin/users.html")


@admin_bp.get("/admin/tasks")
@admin_required
def tasks_page():
    users = User.query.order_by(User.username.asc()).all()
    selected_user_id = request.args.get("user_id", "")
    return render_template("admin/tasks.html", users=users, selected_user_id=selected_user_id)


@admin_bp.get("/admin/analytics")
@admin_required
def analytics_page():
    overview = _compute_admin_overview()
    per_user_queues = []
    for u in User.query.order_by(User.id.asc()).all():
        sched = build_user_heap(u)
        pending = len(sched)
        completed = Task.query.filter_by(user_id=u.id, status="completed").count()
        per_user_queues.append(
            {
                "id": u.id,
                "username": u.username,
                "full_name": u.full_name,
                "role": u.role,
                "is_active": u.is_active,
                "pending": pending,
                "completed": completed,
                "insert_ops": u.insert_ops,
                "extract_ops": u.extract_ops,
                "invariant_ok": sched.check_invariant(),
                "next_task": sched.peek().to_dict() if sched.peek() else None,
            }
        )
    logs = ActivityLog.query.order_by(ActivityLog.timestamp.desc(), ActivityLog.id.desc()).limit(30).all()
    return render_template(
        "admin/analytics.html",
        overview=overview,
        per_user_queues=per_user_queues,
        logs=[l.to_dict() for l in logs],
    )


@admin_bp.get("/admin/benchmarks")
@admin_required
def benchmarks_page():
    runs = (
        BenchmarkRun.query.order_by(BenchmarkRun.created_at.desc())
        .limit(15)
        .all()
    )
    parsed_runs = [
        {
            "id": r.id,
            "username": r.user.username if r.user else "system",
            "scope": r.scope,
            "sizes": json.loads(r.sizes_json),
            "reps": r.reps,
            "summary": json.loads(r.summary_json),
            "environment": json.loads(r.environment_json),
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for r in runs
    ]
    plot_files = [
        f
        for f in (
            "insertion_comparison.png",
            "extraction_comparison.png",
            "benchmark_comparison.png",
            "memory_comparison.png",
        )
        if os.path.exists(os.path.join(benchmark.OUT, f))
    ]
    return render_template("admin/benchmarks.html", runs=parsed_runs, plot_files=plot_files)


@admin_bp.get("/admin/results/<filename>")
@admin_required
def benchmark_plot(filename):
    allowed = {
        "insertion_comparison.png",
        "extraction_comparison.png",
        "benchmark_comparison.png",
        "memory_comparison.png",
    }
    if filename not in allowed:
        return _err("Invalid file.", 404)
    path = os.path.join(benchmark.OUT, filename)
    if not os.path.exists(path):
        return _err("Plot not generated yet.", 404)
    return send_file(path)


@admin_bp.get("/admin/profile")
@admin_required
def profile_page():
    overview = _compute_admin_overview()
    return render_template("admin/profile.html", overview=overview, smtp_info=smtp_status_summary())


@admin_bp.get("/admin/monitoring")
@admin_required
def monitoring_page():
    per_user_queues = []
    for u in User.query.order_by(User.id.asc()).all():
        sched = build_user_heap(u)
        pending = len(sched)
        completed = Task.query.filter_by(user_id=u.id, status="completed").count()
        per_user_queues.append(
            {
                "id": u.id,
                "username": u.username,
                "full_name": u.full_name,
                "role": u.role,
                "is_active": u.is_active,
                "pending": pending,
                "completed": completed,
                "insert_ops": u.insert_ops,
                "extract_ops": u.extract_ops,
                "invariant_ok": sched.check_invariant(),
                "next_task": sched.peek().to_dict() if sched.peek() else None,
            }
        )
    overview = _compute_admin_overview()
    return render_template("admin/monitoring.html", overview=overview, per_user_queues=per_user_queues)


@admin_bp.get("/admin/activity-logs")
@admin_required
def activity_logs_page():
    users = User.query.order_by(User.username.asc()).all()
    actions = [row[0] for row in db.session.query(ActivityLog.action).distinct().order_by(ActivityLog.action.asc()).all()]
    return render_template("admin/activity_logs.html", users=users, actions=actions)


@admin_bp.get("/admin/settings")
@admin_required
def settings_page():
    overview = _compute_admin_overview()
    return render_template(
        "admin/settings.html",
        overview=overview,
        smtp_info=smtp_status_summary(),
        csrf_enabled=current_app.config.get("WTF_CSRF_ENABLED", True),
        session_secure=current_app.config.get("SESSION_COOKIE_SECURE", False),
    )


@admin_bp.get("/admin/support")
@admin_required
def support_page():
    return render_template(
        "admin/support.html",
        categories=TICKET_CATEGORIES,
        statuses=TICKET_STATUSES,
    )


@admin_bp.get("/admin/announcements")
@admin_required
def announcements_page():
    users = User.query.filter_by(is_active=True).order_by(User.username.asc()).all()
    history = Announcement.query.order_by(Announcement.created_at.desc(), Announcement.id.desc()).limit(25).all()
    return render_template(
        "admin/announcements.html",
        users=[u.to_public_dict() for u in users],
        history=[a.to_dict() for a in history],
    )


# ---------------------------------------------------------------------------
# Admin API Endpoints
# ---------------------------------------------------------------------------

@admin_bp.get("/api/admin/overview")
@admin_required
def api_overview():
    return jsonify(_compute_admin_overview())


@admin_bp.get("/api/admin/activity-logs")
@admin_required
def api_activity_logs():
    q = (request.args.get("q") or "").strip().lower()
    action = (request.args.get("action") or "").strip()
    uid = (request.args.get("user_id") or "").strip()

    query = ActivityLog.query
    if action:
        query = query.filter_by(action=action)
    if uid and uid.isdigit():
        query = query.filter_by(user_id=int(uid))

    rows = query.order_by(ActivityLog.timestamp.desc(), ActivityLog.id.desc()).limit(150).all()
    if q:
        rows = [
            r
            for r in rows
            if q in r.action.lower()
            or q in r.details.lower()
            or (r.user and q in r.user.username.lower())
        ]
    return jsonify(logs=[r.to_dict() for r in rows])


@admin_bp.get("/api/admin/users")
@admin_required
def api_users():
    q = (request.args.get("q") or "").strip().lower()
    status = (request.args.get("status") or "").strip().lower()
    role = (request.args.get("role") or "").strip().lower()

    query = User.query
    if status == "active":
        query = query.filter_by(is_active=True)
    elif status == "inactive":
        query = query.filter_by(is_active=False)
    if role in ("user", "admin"):
        query = query.filter_by(role=role)

    users = query.order_by(User.id.asc()).all()
    if q:
        users = [
            u
            for u in users
            if q in u.username.lower() or q in u.full_name.lower() or q in u.email.lower()
        ]

    payload = []
    for u in users:
        d = u.to_public_dict()
        d["pending_tasks"] = Task.query.filter_by(user_id=u.id, status="pending").count()
        d["completed_tasks"] = Task.query.filter_by(user_id=u.id, status="completed").count()
        payload.append(d)

    return jsonify(users=payload)


@admin_bp.get("/api/admin/users/<int:user_id>")
@admin_required
def api_user_detail(user_id):
    user = db.session.get(User, user_id)
    if not user:
        return _err("User not found.", 404)

    sched = build_user_heap(user)
    pending = Task.query.filter_by(user_id=user.id, status="pending").order_by(Task.priority.asc(), Task.arrival_order.asc()).all()
    completed = Task.query.filter_by(user_id=user.id, status="completed").order_by(Task.completed_at.desc()).limit(10).all()
    logs = ActivityLog.query.filter_by(user_id=user.id).order_by(ActivityLog.timestamp.desc()).limit(10).all()

    return jsonify(
        user=user.to_public_dict(),
        stats={
            "pending": len(pending),
            "completed": Task.query.filter_by(user_id=user.id, status="completed").count(),
            "critical": sum(1 for t in pending if t.priority == 1),
            "insert_ops": user.insert_ops,
            "extract_ops": user.extract_ops,
            "invariant_ok": sched.check_invariant(),
        },
        pending_tasks=[t.to_dict() for t in pending[:15]],
        completed_tasks=[t.to_dict() for t in completed],
        recent_activity=[l.to_dict() for l in logs],
    )


@admin_bp.post("/api/admin/users/<int:user_id>/toggle-status")
@admin_required
def api_toggle_user_status(user_id):
    target = db.session.get(User, user_id)
    if not target:
        return _err("User not found.", 404)

    if target.id == current_user.id:
        return _err("Administrators cannot deactivate their own account.", 400)

    if target.role == "admin" and target.is_active:
        active_admins = User.query.filter_by(role="admin", is_active=True).count()
        if active_admins <= 1:
            return _err("Cannot deactivate the last active administrator.", 400)

    target.is_active = not target.is_active
    action = "ADMIN_ACTIVATED_USER" if target.is_active else "ADMIN_DEACTIVATED_USER"
    log_activity(
        current_user.id,
        action,
        f"Admin '{current_user.username}' {'activated' if target.is_active else 'deactivated'} user '{target.username}' (#{target.id})",
    )
    db.session.commit()
    return jsonify(user=target.to_public_dict(), message=f"User {target.username} is now {'Active' if target.is_active else 'Inactive'}.")


@admin_bp.get("/api/admin/tasks")
@admin_required
def api_admin_tasks():
    q = (request.args.get("q") or "").strip().lower()
    pr = (request.args.get("priority") or "").strip()
    status = (request.args.get("status") or "").strip().lower()
    uid = (request.args.get("user_id") or "").strip()

    query = Task.query
    if pr and pr.isdigit():
        query = query.filter_by(priority=int(pr))
    if status in ("pending", "completed"):
        query = query.filter_by(status=status)
    if uid and uid.isdigit():
        query = query.filter_by(user_id=int(uid))

    tasks = query.order_by(Task.created_at.desc(), Task.id.desc()).all()
    if q:
        tasks = [
            t
            for t in tasks
            if q in t.task_id.lower()
            or q in t.name.lower()
            or q in t.description.lower()
            or (t.owner and q in t.owner.username.lower())
        ]
    return jsonify(tasks=[t.to_dict(include_owner=True) for t in tasks])


@admin_bp.get("/api/admin/tasks/<int:db_id>")
@admin_required
def api_admin_task_detail(db_id):
    t = db.session.get(Task, db_id)
    if not t:
        return _err("Task not found.", 404)
    return jsonify(task=t.to_dict(include_owner=True))


@admin_bp.delete("/api/admin/tasks/<int:db_id>")
@admin_required
def api_admin_delete_task(db_id):
    """Explicit, logged, protected admin task removal (never alters arrival_order of other tasks)."""
    t = db.session.get(Task, db_id)
    if not t:
        return _err("Task not found.", 404)

    d = request.get_json(silent=True) or {}
    reason = (d.get("reason") or "").strip()
    if len(reason) < 3:
        return _err("Please provide an explicit administrative reason (at least 3 characters).", 400)

    owner_name = t.owner.username if t.owner else f"user#{t.user_id}"
    tid = t.task_id
    db.session.delete(t)
    log_activity(
        current_user.id,
        "ADMIN_REMOVED_TASK",
        f"Admin '{current_user.username}' removed task '{tid}' (owner: {owner_name}). Reason: {reason}",
    )
    db.session.commit()
    return jsonify(deleted=db_id, message=f"Task {tid} removed and logged.")


@admin_bp.post("/api/admin/benchmark")
@admin_required
def api_admin_benchmark():
    d = request.get_json(silent=True) or {}
    sizes = d.get("sizes", [100, 500, 1000, 5000])
    reps = d.get("reps", 3)
    if not (
        isinstance(sizes, list)
        and 1 <= len(sizes) <= 6
        and all(not isinstance(n, bool) and isinstance(n, int) and 10 <= n <= 20000 for n in sizes)
    ):
        return _err("sizes must be a list of 1-6 integers between 10 and 20000.", 400)
    if isinstance(reps, bool) or not isinstance(reps, int) or not (1 <= reps <= 10):
        return _err("reps must be between 1 and 10.", 400)

    res = benchmark.main(sizes, reps, progress=lambda m: None)
    run_row = BenchmarkRun(
        user_id=current_user.id,
        scope="admin-system",
        sizes_json=json.dumps(sizes),
        reps=reps,
        summary_json=json.dumps(res["summary"]),
        environment_json=json.dumps(res["environment"]),
    )
    db.session.add(run_row)
    log_activity(current_user.id, "ADMIN_BENCHMARK_RUN", f"System benchmark sizes={sizes}, reps={reps}")
    db.session.commit()
    current_app.bench = res
    return jsonify(res)


@admin_bp.post("/api/admin/profile")
@admin_required
def api_admin_profile():
    d = request.get_json(silent=True) or {}
    try:
        full_name = validate_full_name(d.get("full_name", ""))
        email = validate_email(d.get("email", ""))
    except ValueError as exc:
        return _err(str(exc), 400)

    existing = User.query.filter(User.email == email, User.id != current_user.id).first()
    if existing:
        return _err("That email address is already in use.", 409)

    current_user.full_name = full_name
    current_user.email = email
    log_activity(current_user.id, "PROFILE_UPDATED", "Admin updated profile information")
    db.session.commit()
    return jsonify(user=current_user.to_public_dict(), message="Profile updated successfully.")


@admin_bp.post("/api/admin/password")
@admin_required
def api_admin_password():
    d = request.get_json(silent=True) or {}
    current_pw = d.get("current_password", "")
    new_pw = d.get("new_password", "")
    confirm_pw = d.get("confirm_password", "")

    if not current_user.check_password(current_pw):
        return _err("Current password is incorrect.", 400)
    try:
        validate_password_strength(new_pw)
        if new_pw != confirm_pw:
            raise ValueError("New password and confirm password do not match.")
    except ValueError as exc:
        return _err(str(exc), 400)

    current_user.set_password(new_pw)
    log_activity(current_user.id, "PASSWORD_CHANGED", "Admin password updated")
    db.session.commit()
    return jsonify(message="Password updated successfully.")


# ---------------------------------------------------------------------------
# Admin Support Ticket Management & Announcement APIs
# ---------------------------------------------------------------------------

@admin_bp.get("/api/admin/support/tickets")
@admin_required
def api_admin_support_tickets():
    q = (request.args.get("q") or "").strip().lower()
    category = (request.args.get("category") or "").strip()
    status = (request.args.get("status") or "").strip()

    query = SupportTicket.query
    if category:
        query = query.filter_by(category=category)
    if status:
        query = query.filter_by(status=status)

    rows = query.order_by(SupportTicket.updated_at.desc(), SupportTicket.id.desc()).all()
    if q:
        rows = [
            t for t in rows
            if q in t.ticket_number.lower()
            or q in t.subject.lower()
            or q in t.message.lower()
            or (t.owner and (q in t.owner.username.lower() or q in t.owner.email.lower()))
        ]
    return jsonify(tickets=[t.to_dict(include_owner=True) for t in rows])


@admin_bp.get("/api/admin/support/tickets/<int:ticket_id>")
@admin_required
def api_admin_support_ticket_detail(ticket_id):
    ticket = db.session.get(SupportTicket, ticket_id)
    if not ticket:
        return _err("Support ticket not found.", 404)
    return jsonify(ticket=ticket.to_dict(include_owner=True, include_replies=True))


@admin_bp.post("/api/admin/support/tickets/<int:ticket_id>/reply")
@admin_required
def api_admin_support_reply(ticket_id):
    ticket = db.session.get(SupportTicket, ticket_id)
    if not ticket:
        return _err("Support ticket not found.", 404)

    d = request.get_json(silent=True) or {}
    msg = (d.get("message") or "").strip()
    new_status = (d.get("status") or "").strip()
    if len(msg) < 2:
        return _err("Reply message cannot be empty.", 400)
    if new_status and new_status not in TICKET_STATUSES:
        return _err("Invalid ticket status.", 400)

    reply = SupportReply(
        ticket_id=ticket.id,
        sender_id=current_user.id,
        sender_role="admin",
        message=msg,
        created_at=utcnow(),
    )
    if new_status:
        ticket.status = new_status
    elif ticket.status == "Open":
        ticket.status = "In Progress"
    ticket.updated_at = utcnow()
    db.session.add(reply)
    log_activity(
        current_user.id,
        "ADMIN_SUPPORT_REPLY",
        f"Admin '{current_user.username}' replied to {ticket.ticket_number} (status: {ticket.status})",
    )
    notify_user(
        ticket.user_id,
        title=f"Support Reply: {ticket.ticket_number}",
        message=f"An administrator replied to '{ticket.subject}': {msg[:180]}",
        notification_type="support_reply",
        commit=False,
    )
    db.session.commit()
    return jsonify(ticket=ticket.to_dict(include_owner=True, include_replies=True), message="Admin reply sent and user notified.")


@admin_bp.post("/api/admin/support/tickets/<int:ticket_id>/status")
@admin_required
def api_admin_support_status(ticket_id):
    ticket = db.session.get(SupportTicket, ticket_id)
    if not ticket:
        return _err("Support ticket not found.", 404)

    d = request.get_json(silent=True) or {}
    new_status = (d.get("status") or "").strip()
    if new_status not in TICKET_STATUSES:
        return _err("Invalid ticket status.", 400)

    old_status = ticket.status
    ticket.status = new_status
    ticket.updated_at = utcnow()
    log_activity(
        current_user.id,
        "ADMIN_SUPPORT_STATUS",
        f"Admin '{current_user.username}' changed {ticket.ticket_number} status from '{old_status}' to '{new_status}'",
    )
    notify_user(
        ticket.user_id,
        title=f"Ticket {ticket.ticket_number} Status Updated",
        message=f"Your support ticket '{ticket.subject}' status changed from {old_status} to {new_status}.",
        notification_type="support_status",
        commit=False,
    )
    db.session.commit()
    return jsonify(ticket=ticket.to_dict(include_owner=True, include_replies=True), message=f"Status updated to {new_status}.")


@admin_bp.get("/api/admin/announcements")
@admin_required
def api_admin_announcements():
    rows = Announcement.query.order_by(Announcement.created_at.desc(), Announcement.id.desc()).limit(50).all()
    return jsonify(announcements=[a.to_dict() for a in rows])


@admin_bp.post("/api/admin/announcements")
@admin_required
def api_admin_publish_announcement():
    d = request.get_json(silent=True) or {}
    title = (d.get("title") or "").strip()
    message = (d.get("message") or "").strip()
    target_scope = (d.get("target_scope") or "all").strip()
    user_ids = d.get("user_ids") or []

    if len(title) < 3 or len(title) > 160:
        return _err("Announcement title must be 3-160 characters.", 400)
    if len(message) < 5:
        return _err("Announcement message must be at least 5 characters.", 400)
    if target_scope not in ("all", "selected"):
        return _err("Invalid target_scope.", 400)
    if target_scope == "selected":
        if not isinstance(user_ids, list) or not user_ids or not all(isinstance(x, int) for x in user_ids):
            return _err("Please select at least one recipient user.", 400)

    ann, delivered = publish_announcement(
        current_user,
        title=title,
        message=message,
        target_scope=target_scope,
        selected_user_ids=user_ids,
    )
    return jsonify(announcement=ann.to_dict(), delivered=delivered, message=f"Announcement published to {delivered} user(s)."), 201
