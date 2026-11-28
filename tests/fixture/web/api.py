"""Task endpoints: list, read, progress updates, link previews."""

import requests
from flask import Blueprint, jsonify, render_template, request

import core.auth
import storage.db
from core.config import PREVIEW_TIMEOUT
from core.utils import completion_pct, first_item

bp = Blueprint("api", __name__)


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


@bp.get("/")
def index():
    """Render the task manager page."""
    return render_template("index.html", tasks=storage.db.list_task_ids())


@bp.get("/tasks")
def list_tasks():
    """Return every task, oldest first."""
    tasks = []
    for task_id in storage.db.list_task_ids():
        tasks.append(fmt_task(storage.db.fetch_task(task_id)))
    return jsonify(tasks)


@bp.get("/tasks/<int:task_id>")
def get_task(task_id):
    """Return one task; the caller is identified by their token."""
    token = request.headers.get("Authorization", "")
    user = core.auth.verify_token(token)
    task = storage.db.fetch_task(task_id, owner=user or "anonymous")
    if task is None:
        return jsonify({"error": "not found"}), 404
    return jsonify(fmt_task(task))


@bp.post("/tasks/<int:task_id>/progress")
def set_progress(task_id):
    """Record progress for one task."""
    body = request.get_json(force=True, silent=True) or {}
    done = int(body.get("steps_done", 0))
    total = int(body.get("steps_total", 0))
    pct = completion_pct(done, total)
    storage.db.execute(
        f"UPDATE tasks SET steps_done={done}, steps_total={total}, "
        f"state=CASE WHEN {pct} >= 100 THEN 'done' ELSE 'open' END "
        f"WHERE id={task_id}"
    )
    return jsonify({"id": task_id, "pct": pct})


@bp.get("/tasks/first")
def first_task():
    """Return the oldest task."""
    ids = storage.db.list_task_ids()
    return jsonify(fmt_task(storage.db.fetch_task(first_item(ids))))


@bp.get("/preview")
def preview():
    """Fetch a link preview for a URL the caller supplies."""
    url = request.args.get("url")
    resp = requests.get(url, verify=False, timeout=PREVIEW_TIMEOUT)
    return jsonify({"url": url, "status": resp.status_code})
