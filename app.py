"""MotionLoop — free, clean-room clone of Motion (AI auto-scheduler work app).

Flask + SQLite, zero runtime network calls. All "AI" features are local
rule-based stand-ins (see ai_local.py) with BYOK key slots in Settings.
Live calendar sync (Google/Outlook/iCloud OAuth) and live meeting
recording/transcription are physical-only gaps — see README.
"""

import csv
import io
import json
import os
import secrets
import sqlite3
from datetime import date, datetime, time, timedelta

from flask import (Flask, abort, g, jsonify, redirect, render_template,
                   request, url_for, Response)

import scheduler as sched
import ai_local

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("MOTIONLOOP_DB", os.path.join(APP_DIR, "motionloop.db"))

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("MOTIONLOOP_SECRET", "motionloop-dev-key")

PRIORITIES = ["ASAP", "High", "Medium", "Low"]
STATUSES = ["todo", "in_progress", "done"]
STATUS_LABEL = {"todo": "To do", "in_progress": "In progress", "done": "Done"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
    email TEXT, role TEXT DEFAULT 'member',
    capacity_min_per_day INTEGER DEFAULT 360, timezone TEXT DEFAULT 'Asia/Kolkata');
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
    description TEXT DEFAULT '', duration_min INTEGER DEFAULT 60,
    deadline TEXT, do_date TEXT, priority TEXT DEFAULT 'Medium',
    status TEXT DEFAULT 'todo', project_id INTEGER, assignee_id INTEGER,
    parent_id INTEGER, labels TEXT DEFAULT '', recurrence TEXT DEFAULT '',
    depends_on TEXT DEFAULT '', created_at TEXT, completed_at TEXT);
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT DEFAULT 'task',
    ref_id INTEGER, author TEXT DEFAULT 'You', body TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
    description TEXT DEFAULT '', owner_id INTEGER, status TEXT DEFAULT 'active',
    deadline TEXT, template TEXT DEFAULT '', created_at TEXT);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
    start TEXT NOT NULL, end TEXT NOT NULL, kind TEXT DEFAULT 'meeting',
    project_id INTEGER, task_id INTEGER, attendee TEXT DEFAULT '',
    location TEXT DEFAULT '', notes TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
    body TEXT DEFAULT '', folder TEXT DEFAULT 'General', created_at TEXT);
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
    held_on TEXT, transcript TEXT DEFAULT '', summary TEXT DEFAULT '',
    topics TEXT DEFAULT '', notes TEXT DEFAULT '',
    action_items TEXT DEFAULT '[]', followup TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS time_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER, user_id INTEGER,
    start TEXT, end TEXT, minutes INTEGER DEFAULT 0, note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS workflows (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
    sop_text TEXT DEFAULT '', steps TEXT DEFAULT '[]', created_at TEXT);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER DEFAULT 1,
    guest_name TEXT, guest_email TEXT, start TEXT, end TEXT,
    status TEXT DEFAULT 'confirmed', created_at TEXT);
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT, key TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, message TEXT,
    due TEXT, is_read INTEGER DEFAULT 0, created_at TEXT);
"""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.executescript(SCHEMA)
    db.commit()
    db.close()


def q(sql, args=(), one=False):
    cur = get_db().execute(sql, args)
    rows = cur.fetchall()
    cur.close()
    return (rows[0] if rows else None) if one else rows


def row_to_dict(row):
    return dict(row) if row is not None else None


def rows_to_dicts(rows):
    return [dict(r) for r in rows]


def get_setting(key, default=""):
    r = q("SELECT value FROM settings WHERE key=?", (key,), one=True)
    return r["value"] if r else default


def set_setting(key, value):
    get_db().execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)))
    get_db().commit()


def now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def today_iso():
    return date.today().isoformat()


def work_hours():
    return (get_setting("work_start", "09:00"), get_setting("work_end", "17:00"))


def task_dicts(where="1=1", args=()):
    rows = q(f"SELECT * FROM tasks WHERE {where} ORDER BY id", args)
    out = []
    for r in rows:
        t = dict(r)
        t["depends_on"] = [int(x) for x in (t.get("depends_on") or "").split(",") if x.strip()]
        out.append(t)
    return out


def event_dicts(where="1=1", args=()):
    return rows_to_dicts(q(f"SELECT * FROM events WHERE {where} ORDER BY start", args))


def plan_for_day(day_str):
    """Auto-plan one day, carrying work forward from today (or the day itself
    if it is in the past) so a task blocked on an earlier day is not
    re-planned into every later day."""
    day = sched._parse_date(day_str)
    anchor = min(date.today(), day)
    tasks = task_dicts("status != 'done'")
    done_ids = {t["id"] for t in task_dicts("status='done'")}
    expanded = []
    for t in tasks:
        expanded.extend(sched.expand_recurrence(t, anchor.isoformat(), day_str))
    events = event_dicts("date(start) BETWEEN ? AND ?",
                         (anchor.isoformat(), day_str))
    events_by_day = {}
    for e in events:
        events_by_day.setdefault(e["start"][:10], []).append(e)
    start, end = work_hours()
    focus = json.loads(get_setting("focus_blocks", "[]"))
    plans = sched.plan_range(anchor.isoformat(), day_str, expanded,
                             events_by_day, start, end, focus,
                             done_task_ids=done_ids)
    return plans[day_str]


def refresh_notifications():
    """Rebuild deadline-at-risk + overdue notifications (idempotent)."""
    db = get_db()
    db.execute("DELETE FROM notifications WHERE kind IN ('risk','overdue')")
    tasks = task_dicts("status != 'done'")
    horizon = (date.today() + timedelta(days=14)).isoformat()
    plans = {}
    d = date.today()
    while d.isoformat() <= horizon:
        plans[d.isoformat()] = plan_for_day(d.isoformat())
        d += timedelta(days=1)
    for r in sched.deadline_risk(tasks, plans):
        msg = (f"Task '{r['title']}' is {r['risk']}: due {r.get('deadline')}, "
               f"needs {r.get('needed_min', r.get('duration_min'))} min, "
               f"only {r.get('planned_min', 0)} min fits before the deadline.")
        db.execute("INSERT INTO notifications(kind, message, due, created_at) "
                   "VALUES('risk', ?, ?, ?)", (msg, r.get("deadline"), now_iso()))
    db.commit()


# ------------------------------------------------------------------ pages
@app.route("/")
def dashboard():
    today = today_iso()
    plan = plan_for_day(today)
    tasks = task_dicts()
    open_tasks = [t for t in tasks if t["status"] != "done"]
    done_count = len(tasks) - len(open_tasks)
    nxt = sched.next_task(tasks, {today: plan}, today)
    refresh_notifications()
    risks = q("SELECT * FROM notifications WHERE kind IN ('risk','overdue') "
              "AND is_read=0 ORDER BY due LIMIT 10")
    events_today = event_dicts("date(start)=?", (today,))
    projects = rows_to_dicts(q("SELECT * FROM projects ORDER BY id DESC LIMIT 6"))
    for p in projects:
        pt = task_dicts("project_id=?", (p["id"],))
        p["total"] = len(pt)
        p["done"] = sum(1 for t in pt if t["status"] == "done")
        p["progress"] = round(100 * p["done"] / p["total"]) if p["total"] else 0
    credits_used = int(get_setting("ai_credits_used", "0"))
    credits_total = int(get_setting("ai_credits_total", "7500"))
    return render_template("dashboard.html", plan=plan, today=today,
                           tasks=tasks, open_tasks=open_tasks,
                           done_count=done_count, next_task=nxt,
                           risks=risks, events_today=events_today,
                           projects=projects, credits_used=credits_used,
                           credits_total=credits_total)


# ------------------------------------------------------------------ tasks
@app.route("/tasks", methods=["GET", "POST"])
def tasks_page():
    if request.method == "POST":
        action = request.form.get("action", "")
        ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
        db = get_db()
        if action == "bulk_done" and ids:
            db.execute(f"UPDATE tasks SET status='done', completed_at=? "
                       f"WHERE id IN ({','.join('?' * len(ids))})",
                       [now_iso()] + ids)
        elif action == "bulk_delete" and ids:
            db.execute(f"DELETE FROM tasks WHERE id IN ({','.join('?' * len(ids))})", ids)
        elif action == "bulk_snooze" and ids:
            tomorrow = (date.today() + timedelta(days=1)).isoformat()
            db.execute(f"UPDATE tasks SET do_date=? WHERE id IN ({','.join('?' * len(ids))})",
                       [tomorrow] + ids)
        db.commit()
        return redirect(url_for("tasks_page"))
    status = request.args.get("status", "")
    priority = request.args.get("priority", "")
    search = request.args.get("q", "").strip()
    where, args = ["1=1"], []
    if status:
        where.append("status=?"); args.append(status)
    if priority:
        where.append("priority=?"); args.append(priority)
    if search:
        where.append("(title LIKE ? OR description LIKE ? OR labels LIKE ?)")
        args += [f"%{search}%"] * 3
    tasks = task_dicts(" AND ".join(where), args)
    projects = rows_to_dicts(q("SELECT id, name FROM projects ORDER BY name"))
    users = rows_to_dicts(q("SELECT id, name FROM users ORDER BY name"))
    return render_template("tasks.html", tasks=tasks, projects=projects,
                           users=users, priorities=PRIORITIES,
                           statuses=STATUSES, status_label=STATUS_LABEL,
                           f_status=status, f_priority=priority, f_q=search)


@app.route("/tasks/new", methods=["POST"])
def task_create():
    db = get_db()
    deps = ",".join(x for x in request.form.getlist("depends_on") if x.isdigit())
    cur = db.execute(
        "INSERT INTO tasks(title, description, duration_min, deadline, do_date,"
        " priority, status, project_id, assignee_id, labels, recurrence,"
        " depends_on, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (request.form.get("title", "Untitled task").strip() or "Untitled task",
         request.form.get("description", ""),
         int(request.form.get("duration_min") or 60),
         request.form.get("deadline") or None,
         request.form.get("do_date") or None,
         request.form.get("priority", "Medium"),
         request.form.get("status", "todo"),
         int(request.form["project_id"]) if request.form.get("project_id") else None,
         int(request.form["assignee_id"]) if request.form.get("assignee_id") else None,
         request.form.get("labels", ""),
         request.form.get("recurrence", ""),
         deps, now_iso()))
    db.commit()
    return redirect(request.args.get("next") or url_for("tasks_page"))


@app.route("/tasks/<int:task_id>/edit", methods=["GET", "POST"])
def task_edit(task_id):
    task = q("SELECT * FROM tasks WHERE id=?", (task_id,), one=True)
    if not task:
        abort(404)
    if request.method == "POST":
        db = get_db()
        deps = ",".join(x for x in request.form.getlist("depends_on") if x.isdigit())
        completed = now_iso() if request.form.get("status") == "done" else None
        db.execute(
            "UPDATE tasks SET title=?, description=?, duration_min=?, deadline=?,"
            " do_date=?, priority=?, status=?, project_id=?, assignee_id=?,"
            " labels=?, recurrence=?, depends_on=?, completed_at=? WHERE id=?",
            (request.form.get("title", task["title"]),
             request.form.get("description", ""),
             int(request.form.get("duration_min") or 60),
             request.form.get("deadline") or None,
             request.form.get("do_date") or None,
             request.form.get("priority", "Medium"),
             request.form.get("status", "todo"),
             int(request.form["project_id"]) if request.form.get("project_id") else None,
             int(request.form["assignee_id"]) if request.form.get("assignee_id") else None,
             request.form.get("labels", ""), request.form.get("recurrence", ""),
             deps, completed, task_id))
        db.commit()
        return redirect(url_for("tasks_page"))
    subtasks = task_dicts("parent_id=?", (task_id,))
    comments = rows_to_dicts(q(
        "SELECT * FROM comments WHERE kind='task' AND ref_id=? ORDER BY id", (task_id,)))
    projects = rows_to_dicts(q("SELECT id, name FROM projects ORDER BY name"))
    users = rows_to_dicts(q("SELECT id, name FROM users ORDER BY name"))
    all_tasks = task_dicts("id != ?", (task_id,))
    return render_template("task_edit.html", task=dict(task), subtasks=subtasks,
                           comments=comments, projects=projects, users=users,
                           all_tasks=all_tasks, priorities=PRIORITIES,
                           statuses=STATUSES, status_label=STATUS_LABEL)


@app.route("/tasks/<int:task_id>/done", methods=["POST"])
def task_done(task_id):
    db = get_db()
    db.execute("UPDATE tasks SET status='done', completed_at=? WHERE id=?",
               (now_iso(), task_id))
    db.commit()
    return redirect(request.args.get("next") or url_for("tasks_page"))


@app.route("/tasks/<int:task_id>/delete", methods=["POST"])
def task_delete(task_id):
    db = get_db()
    db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    db.commit()
    return redirect(url_for("tasks_page"))


@app.route("/tasks/<int:task_id>/subtask", methods=["POST"])
def subtask_create(task_id):
    db = get_db()
    db.execute("INSERT INTO tasks(title, duration_min, priority, parent_id, created_at)"
               " VALUES(?,?,?,?,?)",
               (request.form.get("title", "Subtask").strip() or "Subtask",
                int(request.form.get("duration_min") or 30),
                request.form.get("priority", "Medium"), task_id, now_iso()))
    db.commit()
    return redirect(url_for("task_edit", task_id=task_id))


@app.route("/tasks/<int:task_id>/comment", methods=["POST"])
def task_comment(task_id):
    db = get_db()
    db.execute("INSERT INTO comments(kind, ref_id, author, body, created_at)"
               " VALUES('task', ?, ?, ?, ?)",
               (task_id, request.form.get("author", "You"),
                request.form.get("body", ""), now_iso()))
    db.commit()
    return redirect(url_for("task_edit", task_id=task_id))


@app.route("/tasks/infer", methods=["GET", "POST"])
def task_infer():
    inferred = None
    if request.method == "POST":
        inferred = ai_local.infer_tasks(request.form.get("text", ""))
    return render_template("task_infer.html", inferred=inferred)


@app.route("/tasks/infer/apply", methods=["POST"])
def task_infer_apply():
    db = get_db()
    for value in request.form.getlist("titles"):
        title, _, priority = value.partition("|")
        db.execute("INSERT INTO tasks(title, priority, duration_min, do_date, created_at)"
                   " VALUES(?,?,?,?,?)",
                   (title, priority or "Medium", 60, today_iso(), now_iso()))
    db.commit()
    return redirect(url_for("tasks_page"))


@app.route("/tasks/templates")
def task_templates():
    templates = [
        {"name": "Daily standup prep", "duration_min": 15, "priority": "Medium"},
        {"name": "Weekly review", "duration_min": 60, "priority": "High"},
        {"name": "Inbox zero", "duration_min": 30, "priority": "Medium"},
        {"name": "Deep work block", "duration_min": 120, "priority": "High"},
        {"name": "Monthly report", "duration_min": 90, "priority": "High"},
    ]
    return render_template("task_templates.html", templates=templates)


@app.route("/tasks/templates/<name>", methods=["POST"])
def task_template_use(name):
    known = {"Daily standup prep": (15, "Medium"), "Weekly review": (60, "High"),
             "Inbox zero": (30, "Medium"), "Deep work block": (120, "High"),
             "Monthly report": (90, "High")}
    if name not in known:
        abort(404)
    dur, pri = known[name]
    db = get_db()
    db.execute("INSERT INTO tasks(title, duration_min, priority, do_date, created_at)"
               " VALUES(?,?,?,?,?)", (name, dur, pri, today_iso(), now_iso()))
    db.commit()
    return redirect(url_for("tasks_page"))


@app.route("/plan")
def plan_page():
    day = request.args.get("day", today_iso())
    plan = plan_for_day(day)
    tasks = task_dicts()
    risks = sched.deadline_risk(tasks, {day: plan}, day)
    nxt = sched.next_task(tasks, {day: plan}, day)
    prev_day = (sched._parse_date(day) - timedelta(days=1)).isoformat()
    next_day = (sched._parse_date(day) + timedelta(days=1)).isoformat()
    return render_template("plan.html", day=day, plan=plan, risks=risks,
                           next_task=nxt, prev_day=prev_day, next_day=next_day)


@app.route("/api/plan")
def api_plan():
    day = request.args.get("day", today_iso())
    return jsonify(plan_for_day(day))

# ------------------------------------------------------------------ projects
def project_stats(p):
    pt = task_dicts("project_id=?", (p["id"],))
    total, done = len(pt), sum(1 for t in pt if t["status"] == "done")
    progress = round(100 * done / total) if total else 0
    overdue = sum(1 for t in pt if t.get("deadline") and t["deadline"] < today_iso()
                  and t["status"] != "done")
    forecast = sched.forecast_finish(pt)
    return {"total": total, "done": done, "progress": progress,
            "overdue": overdue, "forecast": forecast}


@app.route("/projects")
def projects_page():
    projects = rows_to_dicts(q("SELECT * FROM projects ORDER BY id DESC"))
    for p in projects:
        p.update(project_stats(p))
    return render_template("projects.html", projects=projects)


@app.route("/projects/new", methods=["POST"])
def project_create():
    db = get_db()
    cur = db.execute("INSERT INTO projects(name, description, deadline, template, created_at)"
                     " VALUES(?,?,?,?,?)",
                     (request.form.get("name", "Untitled project").strip() or "Untitled project",
                      request.form.get("description", ""),
                      request.form.get("deadline") or None,
                      request.form.get("template", ""), now_iso()))
    db.commit()
    return redirect(url_for("project_detail", project_id=cur.lastrowid))


@app.route("/projects/ai", methods=["GET", "POST"])
def project_ai():
    generated = None
    if request.method == "POST":
        generated = ai_local.generate_project(request.form.get("prompt", ""))
        db = get_db()
        cur = db.execute("INSERT INTO projects(name, description, template, created_at)"
                         " VALUES(?,?,?,?)",
                         (generated["name"], generated["description"],
                          "ai-generated", now_iso()))
        pid = cur.lastrowid
        for t in generated["tasks"]:
            db.execute("INSERT INTO tasks(title, priority, duration_min, project_id,"
                       " do_date, created_at) VALUES(?,?,?,?,?,?)",
                       (t["title"], t["priority"], t["duration_min"], pid,
                        today_iso(), now_iso()))
        db.commit()
        return redirect(url_for("project_detail", project_id=pid))
    return render_template("project_ai.html",
                           templates=list(ai_local.PROJECT_TEMPLATES.values()))


@app.route("/projects/<int:project_id>")
def project_detail(project_id):
    p = q("SELECT * FROM projects WHERE id=?", (project_id,), one=True)
    if not p:
        abort(404)
    p = dict(p)
    stats = project_stats(p)
    p.update(stats)
    tasks = task_dicts("project_id=?", (project_id,))
    comments = rows_to_dicts(q(
        "SELECT * FROM comments WHERE kind='project' AND ref_id=? ORDER BY id",
        (project_id,)))
    users = rows_to_dicts(q("SELECT id, name FROM users ORDER BY name"))
    return render_template("project_detail.html", project=p, tasks=tasks,
                           comments=comments, users=users,
                           statuses=STATUSES, status_label=STATUS_LABEL,
                           priorities=PRIORITIES)


@app.route("/projects/<int:project_id>/comment", methods=["POST"])
def project_comment(project_id):
    db = get_db()
    db.execute("INSERT INTO comments(kind, ref_id, author, body, created_at)"
               " VALUES('project', ?, ?, ?, ?)",
               (project_id, request.form.get("author", "You"),
                request.form.get("body", ""), now_iso()))
    db.commit()
    return redirect(url_for("project_detail", project_id=project_id))


@app.route("/projects/<int:project_id>/gantt")
def project_gantt(project_id):
    p = q("SELECT * FROM projects WHERE id=?", (project_id,), one=True)
    if not p:
        abort(404)
    tasks = [t for t in task_dicts("project_id=?", (project_id,))
             if t.get("do_date") or t.get("deadline")]
    if not tasks:
        tasks = task_dicts("project_id=?", (project_id,))
    # SVG Gantt: one bar per task, start = do_date, length = duration.
    start = min((t.get("do_date") or t.get("deadline") or today_iso()) for t in tasks) \
        if tasks else today_iso()
    start_d = sched._parse_date(start)
    day_w, row_h = 34, 34
    width = day_w * 21 + 220
    height = row_h * (len(tasks) + 1) + 30
    bars = []
    for i, t in enumerate(tasks):
        s = sched._parse_date(t.get("do_date") or t.get("deadline") or today_iso())
        x = 220 + max(0, (s - start_d).days) * day_w
        w = max(day_w // 2, (int(t.get("duration_min") or 60) // 60 + 1) * day_w // 2)
        color = "#2563eb" if t["status"] != "done" else "#16a34a"
        bars.append({"y": 30 + i * row_h, "x": x, "w": min(w, width - x - 10),
                     "title": t["title"], "color": color,
                     "label": f"{t['title']} ({t.get('priority')}, {t.get('duration_min')}m)"})
    return render_template("gantt.html", project=dict(p), bars=bars,
                           width=width, height=height, start=start_d.isoformat(),
                           day_w=day_w, tasks=tasks)


@app.route("/projects/templates")
def project_templates():
    return render_template("project_templates.html",
                           templates=ai_local.PROJECT_TEMPLATES)


@app.route("/projects/templates/<key>", methods=["POST"])
def project_template_use(key):
    tpl = ai_local.PROJECT_TEMPLATES.get(key)
    if not tpl:
        abort(404)
    db = get_db()
    cur = db.execute("INSERT INTO projects(name, description, template, created_at)"
                     " VALUES(?,?,?,?)",
                     (tpl["name"], f"Created from the {tpl['name']} template.",
                      key, now_iso()))
    pid = cur.lastrowid
    for t, pri, dur in tpl["tasks"]:
        db.execute("INSERT INTO tasks(title, priority, duration_min, project_id,"
                   " do_date, created_at) VALUES(?,?,?,?,?,?)",
                   (t, pri, dur, pid, today_iso(), now_iso()))
    db.commit()
    return redirect(url_for("project_detail", project_id=pid))


# ------------------------------------------------------------------ calendar
@app.route("/calendar")
def calendar_page():
    view = request.args.get("view", "week")
    day = request.args.get("day", today_iso())
    base = sched._parse_date(day)
    if view == "day":
        days = [base]
    elif view == "month":
        first = base.replace(day=1)
        days = [first + timedelta(days=i) for i in range(35)
                if (first + timedelta(days=i)).month == base.month or i < 7]
        days = [d for d in days if d.month == base.month]
    else:
        monday = base - timedelta(days=base.weekday())
        days = [monday + timedelta(days=i) for i in range(7)]
    plans = {}
    for d in days:
        plans[d.isoformat()] = plan_for_day(d.isoformat())
    events = event_dicts("date(start) BETWEEN ? AND ?",
                         (days[0].isoformat(), days[-1].isoformat()))
    tz = get_setting("timezone", "Asia/Kolkata")
    return render_template("calendar.html", view=view, days=days, plans=plans,
                           events=events, today=today_iso(), tz=tz,
                           work_start=work_hours()[0], work_end=work_hours()[1])


@app.route("/events/new", methods=["POST"])
def event_create():
    db = get_db()
    db.execute("INSERT INTO events(title, start, end, kind, attendee, location, notes)"
               " VALUES(?,?,?,?,?,?,?)",
               (request.form.get("title", "Event").strip() or "Event",
                request.form.get("start"), request.form.get("end"),
                request.form.get("kind", "meeting"),
                request.form.get("attendee", ""), request.form.get("location", ""),
                request.form.get("notes", "")))
    db.commit()
    return redirect(url_for("calendar_page",
                            day=(request.form.get("start") or today_iso())[:10]))


@app.route("/events/<int:event_id>/delete", methods=["POST"])
def event_delete(event_id):
    db = get_db()
    db.execute("DELETE FROM events WHERE id=?", (event_id,))
    db.commit()
    return redirect(url_for("calendar_page"))


@app.route("/events/<int:event_id>/move", methods=["POST"])
def event_move(event_id):
    """Click-to-move reschedule (drag-and-drop equivalent for the server UI)."""
    ev = q("SELECT * FROM events WHERE id=?", (event_id,), one=True)
    if not ev:
        abort(404)
    new_start = request.form.get("new_start")
    if not new_start:
        abort(400)
    dur = sched._parse_dt(ev["end"]) - sched._parse_dt(ev["start"])
    new_end = (sched._parse_dt(new_start) + dur).strftime("%Y-%m-%d %H:%M")
    db = get_db()
    db.execute("UPDATE events SET start=?, end=? WHERE id=?",
               (new_start, new_end, event_id))
    db.commit()
    return redirect(url_for("calendar_page", day=new_start[:10]))


@app.route("/book/<int:owner_id>")
def booking_page(owner_id):
    owner = q("SELECT * FROM users WHERE id=?", (owner_id,), one=True)
    if not owner:
        abort(404)
    day = request.args.get("day", today_iso())
    plan = plan_for_day(day)
    free = plan["free"]
    slots = []
    for f in free:
        s, e = sched._parse_dt(f["start"]), sched._parse_dt(f["end"])
        while s + timedelta(minutes=30) <= e:
            slots.append(s.strftime("%H:%M"))
            s += timedelta(minutes=30)
    booked = q("SELECT COUNT(*) c FROM bookings WHERE owner_id=? AND date(start)=?",
               (owner_id, day), one=True)["c"]
    return render_template("booking.html", owner=dict(owner), day=day,
                           slots=slots, booked=booked)


@app.route("/book/<int:owner_id>", methods=["POST"])
def booking_create(owner_id):
    owner = q("SELECT * FROM users WHERE id=?", (owner_id,), one=True)
    if not owner:
        abort(404)
    day = request.form.get("day", today_iso())
    start = f"{day} {request.form.get('time', '10:00')}"
    # Only book slots the planner says are free (availability detection).
    plan = plan_for_day(day)
    free = plan["free"]
    slots = []
    for f in free:
        s, e = sched._parse_dt(f["start"]), sched._parse_dt(f["end"])
        while s + timedelta(minutes=30) <= e:
            slots.append(s.strftime("%H:%M"))
            s += timedelta(minutes=30)
    if request.form.get("time") not in slots:
        booked = q("SELECT COUNT(*) c FROM bookings WHERE owner_id=? AND date(start)=?",
                   (owner_id, day), one=True)["c"]
        return render_template("booking.html", owner=dict(owner), day=day,
                               slots=slots, booked=booked,
                               error="That slot is no longer free — pick another one."), 409
    end = (sched._parse_dt(start) + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M")
    db = get_db()
    db.execute("INSERT INTO bookings(owner_id, guest_name, guest_email, start, end, created_at)"
               " VALUES(?,?,?,?,?,?)",
               (owner_id, request.form.get("guest_name", "Guest"),
                request.form.get("guest_email", ""), start, end, now_iso()))
    db.execute("INSERT INTO events(title, start, end, kind, attendee)"
               " VALUES(?,?,?,?,?)",
               (f"Meeting with {request.form.get('guest_name', 'Guest')}",
                start, end, "booking", request.form.get("guest_email", "")))
    db.commit()
    return render_template("booking_done.html", start=start, end=end,
                           guest=request.form.get("guest_name", "Guest"))


# ------------------------------------------------------------------ meetings
@app.route("/meetings", methods=["GET", "POST"])
def meetings_page():
    if request.method == "POST":
        analysis = ai_local.analyse_meeting(request.form.get("transcript", ""))
        followup = ai_local.draft_followup(request.form.get("title", "Meeting"),
                                           analysis["action_items"])
        db = get_db()
        cur = db.execute("INSERT INTO meetings(title, held_on, transcript, summary,"
                         " topics, action_items, followup) VALUES(?,?,?,?,?,?,?)",
                         (request.form.get("title", "Meeting").strip() or "Meeting",
                          request.form.get("held_on") or today_iso(),
                          request.form.get("transcript", ""),
                          analysis["summary"], json.dumps(analysis["topics"]),
                          json.dumps(analysis["action_items"]), followup))
        db.commit()
        return redirect(url_for("meeting_detail", meeting_id=cur.lastrowid))
    meetings = rows_to_dicts(q("SELECT * FROM meetings ORDER BY id DESC"))
    for m in meetings:
        m["topics_list"] = json.loads(m.get("topics") or "[]")
        m["actions_list"] = json.loads(m.get("action_items") or "[]")
    return render_template("meetings.html", meetings=meetings)


@app.route("/meetings/<int:meeting_id>")
def meeting_detail(meeting_id):
    m = q("SELECT * FROM meetings WHERE id=?", (meeting_id,), one=True)
    if not m:
        abort(404)
    m = dict(m)
    m["topics_list"] = json.loads(m.get("topics") or "[]")
    m["actions_list"] = json.loads(m.get("action_items") or "[]")
    return render_template("meeting_detail.html", meeting=m)


@app.route("/meetings/<int:meeting_id>/actions/<int:idx>", methods=["POST"])
def meeting_action_to_task(meeting_id, idx):
    m = q("SELECT * FROM meetings WHERE id=?", (meeting_id,), one=True)
    if not m:
        abort(404)
    actions = json.loads(m["action_items"] or "[]")
    if idx >= len(actions):
        abort(404)
    a = actions[idx]
    db = get_db()
    assignee = None
    if a.get("assignee_name"):
        u = q("SELECT id FROM users WHERE name LIKE ?", (f"%{a['assignee_name']}%",), one=True)
        assignee = u["id"] if u else None
    db.execute("INSERT INTO tasks(title, priority, duration_min, assignee_id, do_date, created_at)"
               " VALUES(?,?,?,?,?,?)",
               (a["title"], a.get("priority", "Medium"), a.get("duration_min", 60),
                assignee, today_iso(), now_iso()))
    db.commit()
    return redirect(url_for("meeting_detail", meeting_id=meeting_id))


# ------------------------------------------------------------------ docs & AI
@app.route("/docs", methods=["GET", "POST"])
def docs_page():
    if request.method == "POST":
        db = get_db()
        cur = db.execute("INSERT INTO docs(title, body, folder, created_at) VALUES(?,?,?,?)",
                         (request.form.get("title", "Untitled doc").strip() or "Untitled doc",
                          request.form.get("body", ""),
                          request.form.get("folder", "General"), now_iso()))
        db.commit()
        return redirect(url_for("doc_detail", doc_id=cur.lastrowid))
    docs = rows_to_dicts(q("SELECT * FROM docs ORDER BY id DESC"))
    return render_template("docs.html", docs=docs)


@app.route("/docs/<int:doc_id>", methods=["GET", "POST"])
def doc_detail(doc_id):
    d = q("SELECT * FROM docs WHERE id=?", (doc_id,), one=True)
    if not d:
        abort(404)
    if request.method == "POST":
        db = get_db()
        db.execute("UPDATE docs SET title=?, body=?, folder=? WHERE id=?",
                   (request.form.get("title", d["title"]),
                    request.form.get("body", ""),
                    request.form.get("folder", "General"), doc_id))
        db.commit()
        return redirect(url_for("doc_detail", doc_id=doc_id))
    return render_template("doc_detail.html", doc=dict(d))


@app.route("/docs/<int:doc_id>/to-tasks", methods=["POST"])
def doc_to_tasks(doc_id):
    d = q("SELECT * FROM docs WHERE id=?", (doc_id,), one=True)
    if not d:
        abort(404)
    inferred = ai_local.infer_tasks(d["body"] or "")
    db = get_db()
    for t in inferred:
        db.execute("INSERT INTO tasks(title, priority, duration_min, do_date, created_at)"
                   " VALUES(?,?,?,?,?)",
                   (t["title"], t["priority"], t["duration_min"], today_iso(), now_iso()))
    db.commit()
    return redirect(url_for("tasks_page"))


@app.route("/docs/<int:doc_id>/delete", methods=["POST"])
def doc_delete(doc_id):
    db = get_db()
    db.execute("DELETE FROM docs WHERE id=?", (doc_id,))
    db.commit()
    return redirect(url_for("docs_page"))


@app.route("/ai", methods=["GET", "POST"])
def ai_page():
    answer = None
    question = ""
    if request.method == "POST":
        question = request.form.get("question", "")
        answer = ai_local.ai_chat_answer(
            question, task_dicts(), rows_to_dicts(q("SELECT * FROM projects")),
            rows_to_dicts(q("SELECT * FROM docs")),
            event_dicts("date(start) >= ?", (today_iso(),)))
    credits_used = int(get_setting("ai_credits_used", "0"))
    credits_total = int(get_setting("ai_credits_total", "7500"))
    return render_template("ai.html", answer=answer, question=question,
                           credits_used=credits_used, credits_total=credits_total,
                           employees=ai_local.AI_EMPLOYEES,
                           employee_result=None)


@app.route("/ai/employees/<kind>", methods=["POST"])
def ai_employee_run(kind):
    if kind not in ai_local.AI_EMPLOYEES:
        abort(404)
    result = ai_local.ai_employee(
        kind, task_dicts(), rows_to_dicts(q("SELECT * FROM projects")),
        rows_to_dicts(q("SELECT * FROM docs")),
        event_dicts("date(start) >= ?", (today_iso(),)))
    credits_used = int(get_setting("ai_credits_used", "0"))
    credits_total = int(get_setting("ai_credits_total", "7500"))
    return render_template("ai.html", answer=None, question="",
                           credits_used=credits_used, credits_total=credits_total,
                           employees=ai_local.AI_EMPLOYEES,
                           employee_result=result)


@app.route("/ai/search")
def ai_search():
    query = request.args.get("q", "")
    results = ai_local.ai_search(
        query, task_dicts(), rows_to_dicts(q("SELECT * FROM projects")),
        rows_to_dicts(q("SELECT * FROM docs")),
        rows_to_dicts(q("SELECT * FROM meetings")))
    return render_template("ai_search.html", query=query, results=results)


@app.route("/ai/writer", methods=["GET", "POST"])
def ai_writer():
    draft, proof = None, None
    if request.method == "POST":
        if request.form.get("mode") == "expand":
            draft = ai_local.expand_outline(request.form.get("text", ""))
        else:
            proof = ai_local.proofread(request.form.get("text", ""))
    return render_template("ai_writer.html", draft=draft, proof=proof)


@app.route("/workflows", methods=["GET", "POST"])
def workflows_page():
    if request.method == "POST":
        steps = ai_local.workflow_from_sop(request.form.get("sop_text", ""))
        db = get_db()
        cur = db.execute("INSERT INTO workflows(name, sop_text, steps, created_at)"
                         " VALUES(?,?,?,?)",
                         (request.form.get("name", "Workflow").strip() or "Workflow",
                          request.form.get("sop_text", ""),
                          json.dumps(steps), now_iso()))
        db.commit()
        return redirect(url_for("workflow_detail", workflow_id=cur.lastrowid))
    workflows = rows_to_dicts(q("SELECT * FROM workflows ORDER BY id DESC"))
    for w in workflows:
        w["steps_list"] = json.loads(w.get("steps") or "[]")
    return render_template("workflows.html", workflows=workflows)


@app.route("/workflows/<int:workflow_id>")
def workflow_detail(workflow_id):
    w = q("SELECT * FROM workflows WHERE id=?", (workflow_id,), one=True)
    if not w:
        abort(404)
    w = dict(w)
    w["steps_list"] = json.loads(w.get("steps") or "[]")
    return render_template("workflow_detail.html", workflow=w)


@app.route("/workflows/<int:workflow_id>/to-project", methods=["POST"])
def workflow_to_project(workflow_id):
    w = q("SELECT * FROM workflows WHERE id=?", (workflow_id,), one=True)
    if not w:
        abort(404)
    steps = json.loads(w["steps"] or "[]")
    db = get_db()
    cur = db.execute("INSERT INTO projects(name, description, template, created_at)"
                     " VALUES(?,?,?,?)",
                     (w["name"], f"Created from workflow '{w['name']}'.",
                      "workflow", now_iso()))
    pid = cur.lastrowid
    for s in steps:
        db.execute("INSERT INTO tasks(title, duration_min, project_id, do_date, created_at)"
                   " VALUES(?,?,?,?,?)",
                   (s["title"], s.get("duration_min", 30), pid, today_iso(), now_iso()))
    db.commit()
    return redirect(url_for("project_detail", project_id=pid))


# ------------------------------------------------------------------ team / business
@app.route("/team")
def team_page():
    users = rows_to_dicts(q("SELECT * FROM users ORDER BY id"))
    for u in users:
        u["tasks"] = task_dicts("assignee_id=? AND status != 'done'", (u["id"],))
        u["load_min"] = sum(int(t.get("duration_min") or 0) for t in u["tasks"])
        u["capacity"] = u["capacity_min_per_day"]
        u["load_pct"] = round(100 * u["load_min"] / u["capacity"]) if u["capacity"] else 0
    return render_template("team.html", users=users)


@app.route("/team/new", methods=["POST"])
def team_add():
    db = get_db()
    db.execute("INSERT INTO users(name, email, role, capacity_min_per_day, timezone)"
               " VALUES(?,?,?,?,?)",
               (request.form.get("name", "Teammate").strip() or "Teammate",
                request.form.get("email", ""),
                request.form.get("role", "member"),
                int(request.form.get("capacity_min_per_day") or 360),
                request.form.get("timezone", "Asia/Kolkata")))
    db.commit()
    return redirect(url_for("team_page"))


@app.route("/reports")
def reports_page():
    tasks = task_dicts()
    total, done = len(tasks), sum(1 for t in tasks if t["status"] == "done")
    on_time = sum(1 for t in tasks
                  if t["status"] == "done" and t.get("deadline")
                  and (t.get("completed_at") or "")[:10] <= t["deadline"])
    due_done = sum(1 for t in tasks if t["status"] == "done" and t.get("deadline"))
    completion = round(100 * done / total) if total else 0
    on_time_pct = round(100 * on_time / due_done) if due_done else 100
    by_priority = {p: {"open": 0, "done": 0} for p in PRIORITIES}
    for t in tasks:
        by_priority[t.get("priority", "Medium")]["done" if t["status"] == "done" else "open"] += 1
    users = rows_to_dicts(q("SELECT * FROM users ORDER BY id"))
    workload = []
    for u in users:
        ut = [t for t in tasks if t.get("assignee_id") == u["id"]]
        workload.append({"name": u["name"],
                         "open": sum(1 for t in ut if t["status"] != "done"),
                         "done": sum(1 for t in ut if t["status"] == "done"),
                         "minutes": sum(int(t.get("duration_min") or 0)
                                        for t in ut if t["status"] != "done")})
    return render_template("reports.html", total=total, done=done,
                           completion=completion, on_time_pct=on_time_pct,
                           by_priority=by_priority, workload=workload)


@app.route("/time", methods=["GET", "POST"])
def time_page():
    db = get_db()
    if request.method == "POST":
        if request.form.get("action") == "stop":
            entry = q("SELECT * FROM time_entries WHERE end IS NULL ORDER BY id DESC",
                      one=True)
            if entry:
                mins = int((datetime.now() - sched._parse_dt(entry["start"])).total_seconds() // 60)
                db.execute("UPDATE time_entries SET end=?, minutes=? WHERE id=?",
                           (now_iso(), max(mins, 1), entry["id"]))
        else:
            task_id = int(request.form.get("task_id") or 0)
            db.execute("INSERT INTO time_entries(task_id, user_id, start, note)"
                       " VALUES(?,?,?,?)",
                       (task_id or None, 1, now_iso(), "Timer started"))
        db.commit()
        return redirect(url_for("time_page"))
    entries = rows_to_dicts(q("SELECT * FROM time_entries ORDER BY id DESC LIMIT 50"))
    tasks = task_dicts()
    running = q("SELECT * FROM time_entries WHERE end IS NULL ORDER BY id DESC", one=True)
    total_min = q("SELECT COALESCE(SUM(minutes),0) s FROM time_entries", one=True)["s"]
    per_task = {}
    for e in entries:
        per_task[e["task_id"]] = per_task.get(e["task_id"], 0) + (e["minutes"] or 0)
    return render_template("time.html", entries=entries, tasks=tasks,
                           running=dict(running) if running else None,
                           total_min=total_min, per_task=per_task)


@app.route("/time/manual", methods=["POST"])
def time_manual():
    db = get_db()
    db.execute("INSERT INTO time_entries(task_id, user_id, start, end, minutes, note)"
               " VALUES(?,?,?,?,?,?)",
               (int(request.form.get("task_id") or 0) or None, 1,
                request.form.get("start") or now_iso(),
                request.form.get("end") or now_iso(),
                int(request.form.get("minutes") or 0),
                request.form.get("note", "Manual entry")))
    db.commit()
    return redirect(url_for("time_page"))


@app.route("/billing")
def billing_page():
    users = rows_to_dicts(q("SELECT * FROM users ORDER BY id"))
    plan = get_setting("plan", "Free (MotionLoop)")
    price = 0 if "Free" in plan else 19
    return render_template("billing.html", users=users, plan=plan,
                           price_per_seat=price,
                           total=len(users) * price)


@app.route("/support")
def support_page():
    return render_template("support.html")


@app.route("/integrations")
def integrations_page():
    slots = [
        ("Gmail", "Email → tasks via inference", "gmail"),
        ("Outlook", "Calendar + email sync", "outlook"),
        ("Google Meet", "Meeting links + notetaker", "meet"),
        ("Zoom", "Meeting links + notetaker", "zoom"),
        ("Slack", "Tasks from chat messages", "slack"),
        ("MS Teams", "Meetings + chat tasks", "teams"),
        ("HubSpot", "CRM tasks from deals", "hubspot"),
        ("Salesforce", "CRM tasks from records", "salesforce"),
        ("Zapier", "Automate with 6,000+ apps", "zapier"),
        ("Siri", "Voice task capture", "siri"),
    ]
    saved = {s["key"]: s["value"] for s in
             rows_to_dicts(q("SELECT key, value FROM settings WHERE key LIKE 'int_%'"))}
    return render_template("integrations.html", slots=slots, saved=saved)


@app.route("/integrations/save", methods=["POST"])
def integrations_save():
    for key in request.form:
        if key.startswith("int_"):
            set_setting(key, request.form.get(key, ""))
    return redirect(url_for("integrations_page"))


@app.route("/settings", methods=["GET", "POST"])
def settings_page():
    if request.method == "POST":
        set_setting("work_start", request.form.get("work_start", "09:00"))
        set_setting("work_end", request.form.get("work_end", "17:00"))
        set_setting("timezone", request.form.get("timezone", "Asia/Kolkata"))
        set_setting("ai_key", request.form.get("ai_key", ""))
        set_setting("ai_credits_total", request.form.get("ai_credits_total", "7500"))
        set_setting("plan", request.form.get("plan", "Free (MotionLoop)"))
        focus = []
        for s, e in zip(request.form.getlist("focus_start"), request.form.getlist("focus_end")):
            if s and e:
                focus.append({"start": s, "end": e})
        set_setting("focus_blocks", json.dumps(focus))
        return redirect(url_for("settings_page"))
    focus = json.loads(get_setting("focus_blocks", "[]"))
    return render_template("settings.html",
                           work_start=work_hours()[0], work_end=work_hours()[1],
                           timezone=get_setting("timezone", "Asia/Kolkata"),
                           ai_key=get_setting("ai_key", ""),
                           ai_credits_total=get_setting("ai_credits_total", "7500"),
                           plan=get_setting("plan", "Free (MotionLoop)"),
                           focus=focus)


@app.route("/notifications")
def notifications_page():
    refresh_notifications()
    notes = rows_to_dicts(q("SELECT * FROM notifications ORDER BY id DESC LIMIT 30"))
    return render_template("notifications.html", notes=notes)


@app.route("/notifications/<int:nid>/read", methods=["POST"])
def notification_read(nid):
    db = get_db()
    db.execute("UPDATE notifications SET is_read=1 WHERE id=?", (nid,))
    db.commit()
    return redirect(url_for("notifications_page"))


# ------------------------------------------------------------------ export / API
@app.route("/export/<kind>")
def export_data(kind):
    tasks = task_dicts()
    if kind == "json":
        return Response(json.dumps({"tasks": tasks,
                                    "projects": rows_to_dicts(q("SELECT * FROM projects")),
                                    "events": event_dicts()}, indent=2),
                        mimetype="application/json",
                        headers={"Content-Disposition": "attachment; filename=motionloop-export.json"})
    if kind == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "title", "status", "priority", "duration_min", "deadline",
                    "do_date", "project_id", "assignee_id"])
        for t in tasks:
            w.writerow([t["id"], t["title"], t["status"], t["priority"],
                        t["duration_min"], t.get("deadline"), t.get("do_date"),
                        t.get("project_id"), t.get("assignee_id")])
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=motionloop-tasks.csv"})
    if kind == "ics":
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//MotionLoop//EN"]
        for e in event_dicts():
            s = sched._parse_dt(e["start"]).strftime("%Y%m%dT%H%M%S")
            en = sched._parse_dt(e["end"]).strftime("%Y%m%dT%H%M%S")
            lines += ["BEGIN:VEVENT", f"UID:{e['id']}@motionloop",
                      f"DTSTART:{s}", f"DTEND:{en}", f"SUMMARY:{e['title']}", "END:VEVENT"]
        lines.append("END:VCALENDAR")
        return Response("\r\n".join(lines), mimetype="text/calendar",
                        headers={"Content-Disposition": "attachment; filename=motionloop.ics"})
    abort(404)


def require_api_key():
    key = request.headers.get("X-API-Key") or request.args.get("api_key")
    if not key:
        abort(401)
    if not q("SELECT id FROM api_keys WHERE key=?", (key,), one=True):
        abort(401)


@app.route("/api/tasks", methods=["GET", "POST"])
def api_tasks():
    require_api_key()
    if request.method == "POST":
        data = request.get_json(force=True)
        db = get_db()
        cur = db.execute("INSERT INTO tasks(title, description, duration_min, deadline,"
                         " do_date, priority, status, created_at) VALUES(?,?,?,?,?,?,?,?)",
                         (data.get("title", "Untitled"), data.get("description", ""),
                          int(data.get("duration_min") or 60), data.get("deadline"),
                          data.get("do_date"), data.get("priority", "Medium"),
                          data.get("status", "todo"), now_iso()))
        db.commit()
        return jsonify({"id": cur.lastrowid}), 201
    return jsonify(task_dicts())


@app.route("/api/tasks/<int:task_id>", methods=["GET", "PATCH", "DELETE"])
def api_task(task_id):
    require_api_key()
    t = q("SELECT * FROM tasks WHERE id=?", (task_id,), one=True)
    if not t:
        abort(404)
    db = get_db()
    if request.method == "GET":
        return jsonify(dict(t))
    if request.method == "DELETE":
        db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        db.commit()
        return jsonify({"deleted": task_id})
    data = request.get_json(force=True)
    for field in ("title", "description", "duration_min", "deadline", "do_date",
                  "priority", "status", "labels", "recurrence"):
        if field in data:
            db.execute(f"UPDATE tasks SET {field}=? WHERE id=?", (data[field], task_id))
    db.commit()
    return jsonify(dict(q("SELECT * FROM tasks WHERE id=?", (task_id,), one=True)))


@app.route("/api/projects", methods=["GET", "POST"])
def api_projects():
    require_api_key()
    if request.method == "POST":
        data = request.get_json(force=True)
        db = get_db()
        cur = db.execute("INSERT INTO projects(name, description, deadline, created_at)"
                         " VALUES(?,?,?,?)",
                         (data.get("name", "Untitled"), data.get("description", ""),
                          data.get("deadline"), now_iso()))
        db.commit()
        return jsonify({"id": cur.lastrowid}), 201
    return jsonify(rows_to_dicts(q("SELECT * FROM projects")))


@app.route("/api/events", methods=["GET", "POST"])
def api_events():
    require_api_key()
    if request.method == "POST":
        data = request.get_json(force=True)
        db = get_db()
        cur = db.execute("INSERT INTO events(title, start, end, kind) VALUES(?,?,?,?)",
                         (data.get("title", "Event"), data.get("start"),
                          data.get("end"), data.get("kind", "meeting")))
        db.commit()
        return jsonify({"id": cur.lastrowid}), 201
    return jsonify(event_dicts())


@app.route("/api/key", methods=["POST"])
def api_key_create():
    key = secrets.token_urlsafe(24)
    db = get_db()
    db.execute("INSERT INTO api_keys(label, key) VALUES(?, ?)",
               (request.form.get("label", "default"), key))
    db.commit()
    return render_template("api_key.html", key=key)


# ------------------------------------------------------------------ demo seed
def seed_demo():
    db = get_db()
    if q("SELECT COUNT(*) c FROM tasks", one=True)["c"] > 0:
        return False
    db.execute("INSERT INTO users(name, email, role, capacity_min_per_day) VALUES"
               "('Aarav Mehta','aarav@example.com','admin',360),"
               "('Priya Nair','priya@example.com','member',360),"
               "('Rohan Shah','rohan@example.com','member',300)")
    db.execute("INSERT INTO projects(name, description, deadline, template, created_at)"
               " VALUES('Website Redesign','New marketing site','2027-01-15','website',?),"
               "('Q1 Product Launch','Launch v2.0 to all users','2027-02-01','product launch',?)",
               (now_iso(), now_iso()))
    today = date.today()
    demo_tasks = [
        ("Draft launch announcement", 90, "High", 1, 1, today.isoformat(),
         (today + timedelta(days=2)).isoformat()),
        ("Design homepage mockup", 240, "High", 1, 2, today.isoformat(),
         (today + timedelta(days=4)).isoformat()),
        ("Review pricing page copy", 45, "Medium", 1, 1, today.isoformat(),
         (today + timedelta(days=1)).isoformat()),
        ("Fix checkout bug", 120, "ASAP", 2, 3, today.isoformat(), today.isoformat()),
        ("Weekly team sync prep", 30, "Medium", None, 1, today.isoformat(),
         (today + timedelta(days=1)).isoformat()),
        ("Write launch blog post", 120, "Medium", 2, 2,
         (today + timedelta(days=1)).isoformat(), (today + timedelta(days=5)).isoformat()),
        ("QA new signup flow", 90, "High", 2, 3,
         (today + timedelta(days=1)).isoformat(), (today + timedelta(days=3)).isoformat()),
        ("Prepare investor update", 60, "Low", None, 1,
         (today + timedelta(days=2)).isoformat(), (today + timedelta(days=6)).isoformat()),
    ]
    for title, dur, pri, proj, assignee, do_date, deadline in demo_tasks:
        db.execute("INSERT INTO tasks(title, duration_min, priority, project_id,"
                   " assignee_id, do_date, deadline, created_at) VALUES(?,?,?,?,?,?,?,?)",
                   (title, dur, pri, proj, assignee, do_date, deadline, now_iso()))
    db.execute("INSERT INTO events(title, start, end, kind, attendee) VALUES"
               "('Team standup', ?, ?, 'meeting', 'Team'),"
               "('Client call — Acme', ?, ?, 'meeting', 'Acme'),"
               "('Focus: deep work', ?, ?, 'focus', '')",
               (f"{today} 10:00", f"{today} 10:30",
                f"{today} 14:00", f"{today} 15:00",
                f"{today} 11:00", f"{today} 12:00"))
    db.execute("INSERT INTO docs(title, body, folder, created_at) VALUES"
               "('Launch checklist','- Draft announcement\n- Prepare demo video\n- Brief support team','Launch',?),"
               "('Meeting notes template','## Agenda\n\n## Decisions\n\n## Action items','General',?)",
               (now_iso(), now_iso()))
    db.execute("INSERT INTO workflows(name, sop_text, steps, created_at) VALUES"
               "('Weekly release','1. Freeze code\n2. Run tests\n3. Deploy to staging\n4. Announce in Slack',"
               " '[{\"order\": 1, \"title\": \"Freeze code\", \"duration_min\": 30},"
               " {\"order\": 2, \"title\": \"Run tests\", \"duration_min\": 30},"
               " {\"order\": 3, \"title\": \"Deploy to staging\", \"duration_min\": 30},"
               " {\"order\": 4, \"title\": \"Announce in Slack\", \"duration_min\": 30}]', ?)",
               (now_iso(),))
    db.commit()
    return True


@app.route("/seed", methods=["POST"])
def seed_route():
    seeded = seed_demo()
    return redirect(url_for("dashboard"))


@app.route("/health")
def health():
    return jsonify({"status": "ok", "app": "MotionLoop"})


if __name__ == "__main__":
    init_db()
    with app.app_context():
        if q("SELECT COUNT(*) c FROM users", one=True)["c"] == 0:
            db = get_db()
            db.execute("INSERT INTO users(name, email, role) VALUES('You','you@example.com','admin')")
            set_setting("work_start", "09:00")
            set_setting("work_end", "17:00")
            set_setting("timezone", "Asia/Kolkata")
            set_setting("plan", "Free (MotionLoop)")
            set_setting("ai_credits_total", "7500")
            set_setting("ai_credits_used", "0")
            db.commit()
        seed_demo()
    app.run(host="127.0.0.1", port=5000, debug=False)
