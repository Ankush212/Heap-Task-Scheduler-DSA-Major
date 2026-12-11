"""Authenticated User Panel routes and isolated per-user Scheduler, Notification, & Support APIs."""
import json
import os
from flask import Blueprint, current_app, jsonify, redirect, render_template, request, send_file, send_from_directory, url_for
from flask_login import current_user, login_required
import benchmark
from heap_scheduler import HeapScheduler, InstrumentedHeap, ValidationError
from list_scheduler import ListScheduler
from models import (
    ActivityLog,
    BenchmarkRun,
    Notification,
    SupportReply,
    SupportTicket,
    TICKET_CATEGORIES,
    Task,
    User,
    db,
    utcnow,
)
from notification_service import get_or_create_preferences
from scheduler_service import (
    add_user_task,
    build_user_heap,
    clear_user_pending_queue,
    extract_user_task,
    get_user_dashboard_data,
    get_user_heap_snapshot,
    log_activity,
)
from support_service import generate_ticket_number, get_support_upload_dir, validate_and_save_screenshot
from validators import validate_email, validate_full_name, validate_password_strength

user_bp = Blueprint("user", __name__)


def _err(msg, code=400):
    return jsonify(error=msg), code


# ---------------------------------------------------------------------------
# User Page Routes
# ---------------------------------------------------------------------------

@user_bp.get("/user")
@user_bp.get("/user/")
@login_required
def index():
    return redirect(url_for("user.dashboard"))


@user_bp.get("/user/dashboard")
@login_required
def dashboard():
    data = get_user_dashboard_data(current_user)
    return render_template("user/dashboard.html", data=data)


@user_bp.get("/user/tasks")
@login_required
def tasks_page():
    return render_template("user/tasks.html")


@user_bp.get("/user/add-task")
@login_required
def add_task_page():
    return render_template("user/add_task.html")


@user_bp.get("/user/completed")
@login_required
def completed_page():
    return render_template("user/completed.html")


@user_bp.get("/user/heap")
@login_required
def heap_page():
    return render_template("user/heap.html")


@user_bp.get("/user/compare")
@login_required
def compare_page():
    return render_template("user/compare.html")


@user_bp.get("/user/benchmarks")
@login_required
def benchmarks_page():
    runs = (
        BenchmarkRun.query.filter_by(user_id=current_user.id)
        .order_by(BenchmarkRun.created_at.desc())
        .limit(10)
        .all()
    )
    parsed_runs = [
        {
            "id": r.id,
            "scope": r.scope,
            "sizes": json.loads(r.sizes_json),
            "reps": r.reps,
            "summary": json.loads(r.summary_json),
            "environment": json.loads(r.environment_json),
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for r in runs
    ]
    return render_template("user/benchmarks.html", recent_runs=parsed_runs)


@user_bp.get("/user/profile")
@login_required
def profile_page():
    stats = get_user_dashboard_data(current_user)
    return render_template("user/profile.html", stats=stats)


@user_bp.get("/user/settings")
@login_required
def settings_page():
    pref = get_or_create_preferences(current_user.id)
    db.session.commit()
    login_activity = (
        ActivityLog.query.filter(
            ActivityLog.user_id == current_user.id,
            ActivityLog.action.in_(["LOGIN_SUCCESS", "LOGIN_FAILED", "PASSWORD_CHANGED", "PASSWORD_RESET_COMPLETED"]),
        )
        .order_by(ActivityLog.timestamp.desc(), ActivityLog.id.desc())
        .limit(8)
        .all()
    )
    total_tickets = SupportTicket.query.filter_by(user_id=current_user.id).count()
    open_tickets = SupportTicket.query.filter(
        SupportTicket.user_id == current_user.id,
        SupportTicket.status.notin_(["Resolved", "Closed"]),
    ).count()
    return render_template(
        "user/settings.html",
        pref=pref.to_dict(),
        login_activity=[a.to_dict() for a in login_activity],
        ticket_stats={"total": total_tickets, "open": open_tickets},
    )


@user_bp.get("/user/support")
@login_required
def support_page():
    return render_template(
        "user/support.html",
        categories=TICKET_CATEGORIES,
        preselected_category=request.args.get("category", "General Query"),
    )


@user_bp.get("/user/notifications")
@login_required
def notifications_page():
    return render_template("user/notifications.html")


# ---------------------------------------------------------------------------
# Authenticated User API Endpoints (strictly scoped to current_user.id)
# ---------------------------------------------------------------------------

@user_bp.get("/api/dashboard")
@login_required
def api_dashboard():
    return jsonify(get_user_dashboard_data(current_user))


@user_bp.get("/api/tasks")
@login_required
def api_tasks():
    q = (request.args.get("q") or "").strip().lower()
    pr = (request.args.get("priority") or "").strip()

    sched = build_user_heap(current_user)
    ordered_sched = sched.pending_sorted()
    db_map = {
        t.task_id: t
        for t in Task.query.filter_by(user_id=current_user.id, status="pending").all()
    }

    items = []
    for t in ordered_sched:
        if pr and str(t.priority) != pr:
            continue
        if q and not (
            q in t.task_id.lower() or q in t.name.lower() or q in t.description.lower()
        ):
            continue
        db_t = db_map.get(t.task_id)
        items.append(db_t.to_dict() if db_t else t.to_dict())

    return jsonify(tasks=items)


@user_bp.get("/api/tasks/<task_id>")
@login_required
def api_task_detail(task_id):
    t = Task.query.filter_by(user_id=current_user.id, task_id=task_id).first()
    if not t:
        return _err("Task not found.", 404)
    return jsonify(task=t.to_dict())


@user_bp.post("/api/tasks")
@login_required
def api_add_task():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return _err("JSON body required.", 400)

    try:
        db_task, meta = add_user_task(
            current_user.id,
            d.get("task_id", ""),
            d.get("name", ""),
            d.get("priority", ""),
            d.get("description", ""),
        )
    except ValidationError as exc:
        msg = str(exc)
        return _err(msg, 409 if "exists" in msg.lower() else 400)

    return jsonify(task=db_task.to_dict(), **meta), 201


@user_bp.post("/api/tasks/extract")
@login_required
def api_extract_task():
    db_task, meta = extract_user_task(current_user.id)
    if db_task is None:
        return jsonify(task=None, message="Queue is empty.", **meta), 200
    return jsonify(task=db_task.to_dict(), **meta), 200


@user_bp.get("/api/tasks/completed")
@login_required
def api_completed_tasks():
    q = (request.args.get("q") or "").strip().lower()
    pr = (request.args.get("priority") or "").strip()

    query = Task.query.filter_by(user_id=current_user.id, status="completed")
    if pr and pr.isdigit():
        query = query.filter_by(priority=int(pr))
    rows = query.order_by(Task.completed_at.desc(), Task.id.desc()).all()
    if q:
        rows = [
            r
            for r in rows
            if q in r.task_id.lower() or q in r.name.lower() or q in r.description.lower()
        ]
    return jsonify(tasks=[r.to_dict() for r in rows])


@user_bp.delete("/api/tasks")
@login_required
def api_clear_tasks():
    cleared = clear_user_pending_queue(current_user.id)
    return jsonify(cleared=cleared)


@user_bp.get("/api/heap")
@login_required
def api_heap():
    return jsonify(get_user_heap_snapshot(current_user))


@user_bp.get("/api/statistics")
@login_required
def api_statistics():
    d = get_user_dashboard_data(current_user)
    return jsonify(
        inserts=d["inserts"],
        extracts=d["extracts"],
        pending=d["pending"],
        completed=d["completed"],
        avg_insert_us=d["avg_insert_us"],
        avg_extract_us=d["avg_extract_us"],
        invariant_ok=d["invariant_ok"],
    )


@user_bp.post("/api/compare")
@login_required
def api_compare():
    d = request.get_json(silent=True) or {}
    n = d.get("n", 1000)
    if isinstance(n, bool) or not isinstance(n, int) or not (10 <= n <= 5000):
        return _err("n must be an integer between 10 and 5000.", 400)

    data = benchmark.dataset(n)
    results = {}
    for cls in (HeapScheduler, ListScheduler):
        ti, te, st = benchmark.timed(cls, data)
        results[cls.label] = {
            "insert_ms": round(ti * 1000, 4),
            "extract_ms": round(te * 1000, 4),
            "total_ms": round((ti + te) * 1000, 4),
            "inspected": st["inspected"],
            "inserts": st["inserts"],
            "extracts": st["extracts"],
        }

    inst = InstrumentedHeap()
    for tid, _, p in data:
        inst.push((p, int(tid[1:])))
    while inst.a:
        inst.pop()

    return jsonify(
        n=n,
        seed=benchmark.SEED,
        results=results,
        instrumented_comparisons=inst.comparisons,
    )


@user_bp.post("/api/benchmark")
@login_required
def api_run_benchmark():
    d = request.get_json(silent=True) or {}
    sizes = d.get("sizes", [100, 500, 1000])
    reps = d.get("reps", 3)
    max_n = 10000 if current_user.is_admin else 2000

    if not (
        isinstance(sizes, list)
        and 1 <= len(sizes) <= 6
        and all(not isinstance(n, bool) and isinstance(n, int) and 10 <= n <= max_n for n in sizes)
    ):
        return _err(f"sizes must be a list of 1-6 integers between 10 and {max_n}.", 400)
    if isinstance(reps, bool) or not isinstance(reps, int) or not (1 <= reps <= 10):
        return _err("reps must be between 1 and 10.", 400)

    res = benchmark.main(sizes, reps, progress=lambda m: None)
    run_row = BenchmarkRun(
        user_id=current_user.id,
        scope="admin" if current_user.is_admin else "user",
        sizes_json=json.dumps(sizes),
        reps=reps,
        summary_json=json.dumps(res["summary"]),
        environment_json=json.dumps(res["environment"]),
    )
    db.session.add(run_row)
    log_activity(current_user.id, "BENCHMARK_RUN", f"Ran benchmark sizes={sizes}, reps={reps}")
    db.session.commit()
    current_app.bench = res
    return jsonify(res)


@user_bp.get("/api/benchmark/results")
@login_required
def api_benchmark_results():
    latest = (
        BenchmarkRun.query.filter_by(user_id=current_user.id)
        .order_by(BenchmarkRun.created_at.desc())
        .first()
    )
    if latest:
        return jsonify(
            environment=json.loads(latest.environment_json),
            summary=json.loads(latest.summary_json),
            sizes=json.loads(latest.sizes_json),
            reps=latest.reps,
            seed=benchmark.SEED,
        )
    if getattr(current_app, "bench", None) is not None:
        return jsonify(current_app.bench)
    return _err("No benchmark has been run yet.", 404)


@user_bp.get("/api/benchmark/export")
@login_required
def api_benchmark_export():
    p = os.path.join(benchmark.OUT, "benchmark_results.csv")
    if not os.path.exists(p):
        return _err("No benchmark CSV generated yet.", 404)
    return send_file(p, as_attachment=True, download_name="benchmark_results.csv")


@user_bp.post("/api/user/profile")
@login_required
def api_update_profile():
    d = request.get_json(silent=True) or {}
    try:
        full_name = validate_full_name(d.get("full_name", ""))
        email = validate_email(d.get("email", ""))
    except ValueError as exc:
        return _err(str(exc), 400)

    existing_email = User.query.filter(User.email == email, User.id != current_user.id).first()
    if existing_email:
        return _err("That email address is already in use by another account.", 409)

    current_user.full_name = full_name
    current_user.email = email
    log_activity(current_user.id, "PROFILE_UPDATED", "Updated full name and/or email")
    db.session.commit()
    return jsonify(user=current_user.to_public_dict(), message="Profile updated successfully.")


@user_bp.post("/api/user/password")
@login_required
def api_change_password():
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
    log_activity(current_user.id, "PASSWORD_CHANGED", "Account password updated by user")
    db.session.commit()
    return jsonify(message="Password changed successfully.")


@user_bp.get("/api/user/preferences")
@login_required
def api_get_preferences():
    pref = get_or_create_preferences(current_user.id)
    db.session.commit()
    return jsonify(preferences=pref.to_dict())


@user_bp.post("/api/user/preferences")
@login_required
def api_update_preferences():
    d = request.get_json(silent=True) or {}
    pref = get_or_create_preferences(current_user.id)
    for field in ("email_notifications", "task_notifications", "admin_announcements", "system_updates"):
        if field in d:
            setattr(pref, field, bool(d[field]))
    log_activity(current_user.id, "PREFERENCES_UPDATED", "Updated notification preferences")
    db.session.commit()
    return jsonify(preferences=pref.to_dict(), message="Notification preferences saved.")


# ---------------------------------------------------------------------------
# User Notification Center APIs (strictly scoped to current_user.id)
# ---------------------------------------------------------------------------

@user_bp.get("/api/notifications")
@login_required
def api_notifications():
    items = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(50)
        .all()
    )
    unread_count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify(notifications=[n.to_dict() for n in items], unread_count=unread_count)


@user_bp.post("/api/notifications/<int:notif_id>/read")
@login_required
def api_mark_notification_read(notif_id):
    notif = Notification.query.filter_by(id=notif_id, user_id=current_user.id).first()
    if not notif:
        return _err("Notification not found.", 404)
    notif.is_read = True
    db.session.commit()
    return jsonify(notification=notif.to_dict())


@user_bp.post("/api/notifications/read-all")
@login_required
def api_mark_all_notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return jsonify(message="All notifications marked as read.")


# ---------------------------------------------------------------------------
# User Support Ticket APIs (strictly owned by current_user.id)
# ---------------------------------------------------------------------------

@user_bp.get("/api/support/tickets")
@login_required
def api_user_tickets():
    q = (request.args.get("q") or "").strip().lower()
    status = (request.args.get("status") or "").strip()
    category = (request.args.get("category") or "").strip()

    query = SupportTicket.query.filter_by(user_id=current_user.id)
    if status:
        query = query.filter_by(status=status)
    if category:
        query = query.filter_by(category=category)

    rows = query.order_by(SupportTicket.updated_at.desc(), SupportTicket.id.desc()).all()
    if q:
        rows = [
            t for t in rows
            if q in t.ticket_number.lower() or q in t.subject.lower() or q in t.message.lower()
        ]
    return jsonify(tickets=[t.to_dict() for t in rows])


@user_bp.post("/api/support/tickets")
@login_required
def api_create_support_ticket():
    if request.content_type and "multipart/form-data" in request.content_type:
        category = (request.form.get("category") or "").strip()
        subject = (request.form.get("subject") or "").strip()
        message = (request.form.get("message") or "").strip()
        file_obj = request.files.get("screenshot")
    else:
        d = request.get_json(silent=True) or {}
        category = (d.get("category") or "").strip()
        subject = (d.get("subject") or "").strip()
        message = (d.get("message") or "").strip()
        file_obj = None

    if category not in TICKET_CATEGORIES:
        return _err("Please select a valid support category.", 400)
    if len(subject) < 3 or len(subject) > 200:
        return _err("Subject must be between 3 and 200 characters.", 400)
    if len(message) < 10:
        return _err("Please provide a detailed message (at least 10 characters).", 400)

    safe_fname, orig_fname = None, None
    if file_obj and file_obj.filename:
        try:
            safe_fname, orig_fname = validate_and_save_screenshot(file_obj, current_app.instance_path)
        except ValueError as exc:
            return _err(str(exc), 400)

    ticket = SupportTicket(
        ticket_number=generate_ticket_number(),
        user_id=current_user.id,
        subject=subject,
        category=category,
        message=message,
        status="Open",
        attachment_filename=safe_fname,
        attachment_original_name=orig_fname,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.session.add(ticket)
    log_activity(current_user.id, "SUPPORT_TICKET_CREATED", f"Submitted ticket {ticket.ticket_number} ({category})")
    db.session.commit()
    return jsonify(ticket=ticket.to_dict(include_replies=True), message=f"Ticket {ticket.ticket_number} created."), 201


@user_bp.get("/api/support/tickets/<int:ticket_id>")
@login_required
def api_user_ticket_detail(ticket_id):
    ticket = SupportTicket.query.filter_by(id=ticket_id, user_id=current_user.id).first()
    if not ticket:
        return _err("Support ticket not found.", 404)
    return jsonify(ticket=ticket.to_dict(include_replies=True))


@user_bp.post("/api/support/tickets/<int:ticket_id>/reply")
@login_required
def api_user_ticket_reply(ticket_id):
    ticket = SupportTicket.query.filter_by(id=ticket_id, user_id=current_user.id).first()
    if not ticket:
        return _err("Support ticket not found.", 404)
    if ticket.status == "Closed":
        return _err("This ticket is closed and cannot receive new replies.", 400)

    d = request.get_json(silent=True) or {}
    msg = (d.get("message") or "").strip()
    if len(msg) < 2:
        return _err("Reply message cannot be empty.", 400)

    reply = SupportReply(
        ticket_id=ticket.id,
        sender_id=current_user.id,
        sender_role="user",
        message=msg,
        created_at=utcnow(),
    )
    if ticket.status == "Waiting for User":
        ticket.status = "In Progress"
    ticket.updated_at = utcnow()
    db.session.add(reply)
    log_activity(current_user.id, "SUPPORT_USER_REPLY", f"Replied on {ticket.ticket_number}")
    db.session.commit()
    return jsonify(ticket=ticket.to_dict(include_replies=True), message="Reply added.")


@user_bp.get("/support/attachments/<int:ticket_id>")
@login_required
def support_attachment(ticket_id):
    ticket = db.session.get(SupportTicket, ticket_id)
    if not ticket or not ticket.attachment_filename:
        return _err("Attachment not found.", 404)
    if ticket.user_id != current_user.id and not current_user.is_admin:
        return _err("Forbidden.", 403)
    upload_dir = get_support_upload_dir(current_app.instance_path)
    return send_from_directory(upload_dir, ticket.attachment_filename, as_attachment=False)
