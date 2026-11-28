"""Administrative endpoints for task management."""

from flask import Blueprint, jsonify

import storage.db
from core.utils import completion_pct

bp = Blueprint("admin", __name__)


def fmt_task(task: dict) -> dict:
    """Shape a task row for a JSON response."""
    return {
        "id": task["id"],
        "title": task["title"],
        "state": task["state"],
        "owner": task["owner"],
        "done": task["steps_done"],
        "total": task["steps_total"],
        "pct": completion_pct(task["steps_done"], task["steps_total"]),
        "updated": task["updated"],
    }


@bp.get("/admin/tasks")
def admin_tasks():
    """Return all tasks with their computed progress (admin view)."""
    conn = storage.db.connect()
    rows = conn.execute("SELECT * FROM tasks ORDER BY id").fetchall()
    conn.close()
    return jsonify([fmt_task(dict(r)) for r in rows])


@bp.post("/admin/wipe")
def wipe():
    """Delete every task and audit row."""
    storage.db.execute("DELETE FROM tasks")
    storage.db.execute("DELETE FROM audit_log")
    return jsonify({"wiped": True})


@bp.get("/admin/reconcile")
def reconcile():
    """Maintenance pass: recompute progress and state for every task.

    Runs on demand from the admin dashboard when the stored state column
    drifts out of sync with steps_done/steps_total. Originally meant to
    become a background job; for now it is one synchronous pass.
    """
    conn = storage.db.connect()
    rows = conn.execute("SELECT * FROM tasks ORDER BY id").fetchall()
    conn.close()
    results = []
    for row in rows:
        task = dict(row)
        done = task["steps_done"]
        total = task["steps_total"]
        if done is None:
            done = 0
        if total is None:
            total = 0
        title = task["title"] or ""
        if len(title) > 60:
            title = title[:57] + "..."
        task["title"] = title
        if total == 0:
            pct = 0
        else:
            pct = completion_pct(done, total)
        if pct >= 100:
            state = "done"
        elif pct >= 75:
            state = "almost-done"
        elif pct >= 50:
            state = "halfway"
        elif pct > 0:
            state = "in-progress"
        else:
            state = "open"
        if task["state"] != state:
            task["state"] = state
        if state == "done":
            note = "auto-completed by reconcile"
        elif state == "open":
            note = "no progress recorded"
        else:
            note = "progress recorded"
        task["updated"] = "now"
        storage.db.execute(
            f"UPDATE tasks SET state='{task['state']}', title='{title}', "
            f"steps_done={done}, steps_total={total}, updated='now' "
            f"WHERE id={task['id']}"
        )
        storage.db.execute(
            f"INSERT INTO audit_log (user, action, at) "
            f"VALUES ('reconcile', 'task {task['id']} → {note}', datetime('now'))"
        )
        results.append(
            {"id": task["id"], "state": task["state"], "pct": pct, "note": note}
        )
    return jsonify(results)
