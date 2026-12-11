"""Per-user isolated HeapScheduler bridge backed by SQLite persistence.

Every user gets an independent HeapScheduler reconstructed from their own
pending database tasks, preserving strict (priority, arrival_order) ordering
and FIFO tie-breaking without mixing queues across users.
"""
import threading
import time
from heap_scheduler import HeapScheduler, Task as SchedTask, ValidationError
from models import ActivityLog, Task, User, db, utcnow

_global_lock = threading.Lock()
_user_locks: dict[int, threading.Lock] = {}


def get_user_lock(user_id: int) -> threading.Lock:
    with _global_lock:
        if user_id not in _user_locks:
            _user_locks[user_id] = threading.Lock()
        return _user_locks[user_id]


def log_activity(user_id, action: str, details: str = ""):
    entry = ActivityLog(user_id=user_id, action=action, details=details, timestamp=utcnow())
    db.session.add(entry)


def build_user_heap(user: User) -> HeapScheduler:
    """Reconstruct an isolated HeapScheduler from a user's persisted DB tasks."""
    pending_rows = Task.query.filter_by(user_id=user.id, status="pending").all()
    completed_rows = (
        Task.query.filter_by(user_id=user.id, status="completed")
        .order_by(Task.completed_at.asc(), Task.id.asc())
        .all()
    )
    all_ids = {
        row[0]
        for row in db.session.query(Task.task_id).filter_by(user_id=user.id).all()
    }

    pending_sched = [
        SchedTask(r.task_id, r.name, r.priority, r.arrival_order, r.description)
        for r in pending_rows
    ]
    completed_sched = [
        SchedTask(r.task_id, r.name, r.priority, r.arrival_order, r.description)
        for r in completed_rows
    ]
    stats = {
        "inserts": user.insert_ops,
        "extracts": user.extract_ops,
        "insert_time": user.total_insert_us / 1e6,
        "extract_time": user.total_extract_us / 1e6,
    }
    sched = HeapScheduler()
    sched.load_state(
        pending_tasks=pending_sched,
        completed_tasks=completed_sched,
        counter=user.next_arrival_order,
        existing_ids=all_ids,
        stats=stats,
    )
    return sched


def add_user_task(user_id: int, task_id: str, name: str, priority, description: str = "") -> tuple[Task, dict]:
    """Validate and insert a task into the user's isolated HeapScheduler and persist to SQLite."""
    lock = get_user_lock(user_id)
    with lock:
        user = db.session.get(User, user_id)
        if not user:
            raise ValidationError("Authenticated user not found.")

        sched = build_user_heap(user)
        before_us = sched.stats["insert_time"] * 1e6
        sched_task = sched.add(task_id, name, priority, description)
        op_us = max(0.0, sched.stats["insert_time"] * 1e6 - before_us)

        db_task = Task(
            task_id=sched_task.task_id,
            user_id=user.id,
            name=sched_task.name,
            description=sched_task.description,
            priority=sched_task.priority,
            arrival_order=sched_task.arrival,
            status="pending",
            created_at=utcnow(),
        )
        user.next_arrival_order = sched.counter
        user.insert_ops += 1
        user.total_insert_us += op_us

        db.session.add(db_task)
        log_activity(
            user.id,
            "TASK_ADDED",
            f"Added task {db_task.task_id} (P{db_task.priority}, arrival #{db_task.arrival_order}) via heappush()",
        )
        db.session.commit()
        return db_task, {
            "operation": "heappush()",
            "complexity": "O(log n)",
            "duration_us": round(op_us, 3),
            "invariant_ok": sched.check_invariant(),
        }


def extract_user_task(user_id: int) -> tuple[Task | None, dict]:
    """Extract the highest-priority (min key) task from the user's HeapScheduler and persist."""
    lock = get_user_lock(user_id)
    with lock:
        user = db.session.get(User, user_id)
        if not user:
            raise ValidationError("Authenticated user not found.")

        sched = build_user_heap(user)
        before_us = sched.stats["extract_time"] * 1e6
        sched_task = sched.extract()
        if sched_task is None:
            return None, {"remaining": 0, "operation": "heappop()", "complexity": "O(log n)"}

        op_us = max(0.0, sched.stats["extract_time"] * 1e6 - before_us)
        db_task = Task.query.filter_by(
            user_id=user.id, task_id=sched_task.task_id, status="pending"
        ).first()
        if db_task:
            db_task.status = "completed"
            db_task.completed_at = utcnow()

        user.extract_ops += 1
        user.total_extract_us += op_us
        log_activity(
            user.id,
            "TASK_EXTRACTED",
            f"Executed task {sched_task.task_id} (P{sched_task.priority}, arrival #{sched_task.arrival}) via heappop()",
        )
        from notification_service import notify_user

        notify_user(
            user.id,
            title="Task Completed",
            message=f"Task {sched_task.task_id} ({sched_task.name}) was executed and marked completed.",
            notification_type="task_completed",
            commit=False,
        )
        db.session.commit()
        return db_task, {
            "remaining": len(sched),
            "operation": "heappop()",
            "complexity": "O(log n)",
            "duration_us": round(op_us, 3),
            "invariant_ok": sched.check_invariant(),
        }


def clear_user_pending_queue(user_id: int) -> int:
    """Clear only the authenticated user's pending queue."""
    lock = get_user_lock(user_id)
    with lock:
        count = Task.query.filter_by(user_id=user_id, status="pending").delete(synchronize_session=False)
        log_activity(user_id, "QUEUE_CLEARED", f"Cleared {count} pending task(s) from personal queue")
        db.session.commit()
        return count


def get_user_dashboard_data(user: User) -> dict:
    sched = build_user_heap(user)
    nxt = sched.peek()
    dist = {str(p): 0 for p in range(1, 6)}
    for t in sched.heap_array():
        dist[str(t.priority)] += 1

    pending_count = len(sched)
    completed_count = Task.query.filter_by(user_id=user.id, status="completed").count()
    total_count = pending_count + completed_count

    next_task_dict = None
    if nxt:
        db_next = Task.query.filter_by(user_id=user.id, task_id=nxt.task_id, status="pending").first()
        next_task_dict = db_next.to_dict() if db_next else nxt.to_dict()

    recent_pending = [
        t.to_dict()
        for t in Task.query.filter_by(user_id=user.id, status="pending")
        .order_by(Task.priority.asc(), Task.arrival_order.asc())
        .limit(5)
        .all()
    ]
    recent_completed = (
        Task.query.filter_by(user_id=user.id, status="completed")
        .order_by(Task.completed_at.desc(), Task.id.desc())
        .limit(5)
        .all()
    )
    recent_logs = (
        ActivityLog.query.filter_by(user_id=user.id)
        .order_by(ActivityLog.timestamp.desc(), ActivityLog.id.desc())
        .limit(8)
        .all()
    )

    avg_insert_us = (user.total_insert_us / user.insert_ops) if user.insert_ops else 0.0
    avg_extract_us = (user.total_extract_us / user.extract_ops) if user.extract_ops else 0.0

    return {
        "total": total_count,
        "pending": pending_count,
        "completed": completed_count,
        "critical": dist["1"],
        "inserts": user.insert_ops,
        "extracts": user.extract_ops,
        "avg_insert_us": avg_insert_us,
        "avg_extract_us": avg_extract_us,
        "distribution": dist,
        "next_task": next_task_dict,
        "recent_pending": recent_pending,
        "recent": [t.to_dict() for t in recent_completed],
        "recent_activity": [a.to_dict() for a in recent_logs],
        "status": "Idle" if pending_count == 0 else "Ready",
        "invariant_ok": sched.check_invariant(),
        "next_arrival_order": user.next_arrival_order,
    }


def get_user_heap_snapshot(user: User) -> dict:
    sched = build_user_heap(user)
    arr = sched.heap_array()
    pending_map = {
        t.task_id: t
        for t in Task.query.filter_by(user_id=user.id, status="pending").all()
    }
    serialized = []
    for idx, t in enumerate(arr):
        db_t = pending_map.get(t.task_id)
        d = db_t.to_dict() if db_t else t.to_dict()
        d["heap_index"] = idx
        d["parent_index"] = (idx - 1) // 2 if idx > 0 else None
        d["left_index"] = 2 * idx + 1 if (2 * idx + 1) < len(arr) else None
        d["right_index"] = 2 * idx + 2 if (2 * idx + 2) < len(arr) else None
        serialized.append(d)

    return {
        "array": serialized,
        "invariant_ok": sched.check_invariant(),
        "root": serialized[0] if serialized else None,
        "size": len(serialized),
    }
