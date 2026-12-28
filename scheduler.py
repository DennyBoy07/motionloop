"""MotionLoop auto-scheduling engine (clean-room, deterministic, offline).

Pure functions over plain dicts so they are easy to unit-test without Flask.

Core idea: a day is a set of working-hour windows. Fixed calendar events
always override task blocks. Tasks are ordered by priority weight, then
deadline, then duration, and greedily time-blocked into the free gaps,
splitting long tasks across gaps (minimum block 15 min). Re-planning is
just re-running plan_day() after any change.
"""

from datetime import date, datetime, time, timedelta

PRIORITY_WEIGHT = {"ASAP": 4, "High": 3, "Medium": 2, "Low": 1}
MIN_BLOCK_MIN = 15


def _parse_dt(value):
    """Accept 'YYYY-MM-DD HH:MM', 'YYYY-MM-DDTHH:MM', date or datetime."""
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time(0, 0))
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"unparseable datetime: {value!r}")


def _parse_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()


def _hm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def working_windows(day, work_start="09:00", work_end="17:00",
                    focus_blocks=None):
    """Working-hour window(s) for a day, minus focus-time blocks.

    Returns list of (start_dt, end_dt) free windows before events are applied.
    Focus blocks are reserved time inside working hours (e.g. deep work).
    """
    start = datetime.combine(day, _parse_dt(f"2000-01-01 {work_start}").time())
    end = datetime.combine(day, _parse_dt(f"2000-01-01 {work_end}").time())
    windows = [(start, end)]
    for fb in focus_blocks or []:
        fb_start = datetime.combine(day, _parse_dt(f"2000-01-01 {fb['start']}").time())
        fb_end = datetime.combine(day, _parse_dt(f"2000-01-01 {fb['end']}").time())
        windows = _subtract(windows, fb_start, fb_end)
    return windows


def _subtract(windows, cut_start, cut_end):
    """Remove [cut_start, cut_end) from a list of windows."""
    out = []
    for s, e in windows:
        if cut_end <= s or cut_start >= e:
            out.append((s, e))
            continue
        if s < cut_start:
            out.append((s, cut_start))
        if e > cut_end:
            out.append((cut_end, e))
    return [(s, e) for s, e in out if e > s]


def free_slots(day, events, work_start="09:00", work_end="17:00",
               focus_blocks=None):
    """Free time inside working hours after fixed events (events win)."""
    windows = working_windows(day, work_start, work_end, focus_blocks)
    for ev in events:
        ev_start, ev_end = _parse_dt(ev["start"]), _parse_dt(ev["end"])
        windows = _subtract(windows, ev_start, ev_end)
    return windows


def sort_tasks(tasks):
    """Priority, then earliest deadline, then shortest duration first."""
    def key(t):
        deadline = t.get("deadline") or "9999-12-31"
        return (-PRIORITY_WEIGHT.get(t.get("priority", "Medium"), 2),
                str(deadline)[:10],
                int(t.get("duration_min") or 60))
    return sorted(tasks, key=key)


def plan_day(day, tasks, events, work_start="09:00", work_end="17:00",
             focus_blocks=None, done_task_ids=None):
    """Time-block open tasks into one day.

    tasks: dicts with id, title, duration_min, deadline, priority,
    do_date, status, depends_on (list of task ids).
    Returns {"blocks": [...], "unscheduled": [...], "free": [...]} where a
    block is {"task_id", "title", "start", "end", "minutes", "part"}.
    Dependencies: a task is only planned once every dependency is done or
    already blocked earlier the same day.
    """
    day = _parse_date(day)
    done = set(done_task_ids or set())
    open_tasks = [t for t in tasks
                  if t.get("status") != "done"
                  and (not t.get("do_date") or _parse_date(t["do_date"]) <= day)]
    # Recurring occurrences are expanded by the caller into plain tasks.
    slots = free_slots(day, events, work_start, work_end, focus_blocks)
    blocks, unscheduled = [], []
    scheduled_ids = set()
    dep_end = {}  # task id -> end datetime of its last block today
    # Worklist: keep re-scanning in priority order so a dependent task is
    # placed as soon as its dependency is scheduled, whatever the priorities.
    remaining_tasks = sort_tasks(open_tasks)
    while remaining_tasks:
        progress = False
        still_waiting = []
        for task in remaining_tasks:
            deps = task.get("depends_on") or []
            if any(d not in done and d not in scheduled_ids for d in deps):
                still_waiting.append(task)
                continue
            progress = True
            slots = _place(task, slots, blocks, dep_end, done, scheduled_ids,
                           unscheduled)
        if not progress:
            # Nothing more can be placed: the rest wait on dependencies
            # that will never be scheduled today.
            for task in still_waiting:
                unscheduled.append({**task, "reason": "waiting on dependency"})
            break
        remaining_tasks = still_waiting
    blocks.sort(key=lambda b: b["start"])
    return {
        "blocks": blocks,
        "unscheduled": unscheduled,
        "free": [{"start": s.strftime("%Y-%m-%d %H:%M"),
                  "end": e.strftime("%Y-%m-%d %H:%M")} for s, e in slots],
    }


def _place(task, slots, blocks, dep_end, done, scheduled_ids, unscheduled):
    """Place one task's blocks into the free slots; returns updated slots."""
    deps = task.get("depends_on") or []
    earliest = None
    for d in deps:
        if d in dep_end and (earliest is None or dep_end[d] > earliest):
            earliest = dep_end[d]
    remaining = int(task.get("duration_min") or 60)
    part = 1
    placed = False
    new_slots = []
    for s, e in slots:
        if remaining <= 0:
            new_slots.append((s, e))
            continue
        if earliest is not None and e <= earliest:
            new_slots.append((s, e))
            continue
        s = max(s, earliest) if earliest is not None else s
        gap = int((e - s).total_seconds() // 60)
        if gap < MIN_BLOCK_MIN:
            new_slots.append((s, e))
            continue
        take = min(gap, remaining)
        block_end = s + timedelta(minutes=take)
        blocks.append({
            "task_id": task["id"], "title": task.get("title", ""),
            "start": s.strftime("%Y-%m-%d %H:%M"),
            "end": block_end.strftime("%Y-%m-%d %H:%M"),
            "minutes": take, "part": part,
            "priority": task.get("priority", "Medium"),
        })
        dep_end[task["id"]] = block_end
        part += 1
        remaining -= take
        placed = True
        if block_end < e:
            new_slots.append((block_end, e))
    if placed:
        scheduled_ids.add(task["id"])
    if remaining > 0:
        unscheduled.append({**task, "reason": "no free time left",
                            "remaining_min": remaining})
    return new_slots


def plan_range(start_day, end_day, tasks, events_by_day, work_start="09:00",
               work_end="17:00", focus_blocks=None, done_task_ids=None):
    """Plan a whole range; carry unscheduled work forward day by day.

    Returns {date_str: plan_day result}. Tasks already placed are not
    re-placed; their remaining minutes carry to the next day. Tasks fully
    placed on an earlier day count as done for later days' dependencies.
    """
    start_day, end_day = _parse_date(start_day), _parse_date(end_day)
    remaining = {}
    for t in tasks:
        if t.get("status") != "done":
            remaining[t["id"]] = dict(t)
    out = {}
    finished = set(done_task_ids or set())
    day = start_day
    while day <= end_day:
        day_tasks = [dict(t) for t in remaining.values()
                     if not t.get("do_date") or _parse_date(t["do_date"]) <= day]
        plan = plan_day(day, day_tasks, events_by_day.get(day.isoformat(), []),
                        work_start, work_end, focus_blocks, finished)
        out[day.isoformat()] = plan
        placed = {}
        for b in plan["blocks"]:
            placed[b["task_id"]] = placed.get(b["task_id"], 0) + b["minutes"]
        for tid, used in placed.items():
            left = int(remaining[tid].get("duration_min") or 60) - used
            if left <= 0:
                del remaining[tid]
                finished.add(tid)
            else:
                remaining[tid]["duration_min"] = left
        # Tasks that could not be placed stay in `remaining` for tomorrow.
        day += timedelta(days=1)
    return out


def deadline_risk(tasks, plans, today=None):
    """Flag open tasks that cannot finish before their deadline.

    plans: {date_str: plan_day result} covering today..max deadline.
    A task is at risk when its total planned minutes before (not including
    after) its deadline are less than its duration.
    """
    today = _parse_date(today) if today else date.today()
    risks = []
    for t in tasks:
        if t.get("status") == "done" or not t.get("deadline"):
            continue
        deadline = _parse_date(t["deadline"])
        if deadline < today:
            risks.append({**t, "risk": "overdue", "days_left": (deadline - today).days})
            continue
        planned = 0
        for dstr, plan in plans.items():
            if _parse_date(dstr) <= deadline:
                planned += sum(b["minutes"] for b in plan["blocks"]
                               if b["task_id"] == t["id"])
        duration = int(t.get("duration_min") or 60)
        if planned < duration:
            risks.append({**t, "risk": "at risk",
                          "days_left": (deadline - today).days,
                          "planned_min": planned, "needed_min": duration})
    return risks


def next_task(tasks, plans=None, today=None):
    """'What to work on next': highest-priority open task whose deps are done.

    Overdue first, then ASAP, then earliest deadline. A task already
    blocked today wins over an unblocked one of equal priority.
    """
    today = _parse_date(today) if today else date.today()
    done_ids = {t["id"] for t in tasks if t.get("status") == "done"}
    blocked_today = set()
    if plans:
        for plan in plans.values():
            blocked_today.update(b["task_id"] for b in plan["blocks"])
    candidates = []
    for t in tasks:
        if t.get("status") == "done":
            continue
        deps = t.get("depends_on") or []
        if any(d not in done_ids for d in deps):
            continue
        overdue = 1 if t.get("deadline") and _parse_date(t["deadline"]) < today else 0
        candidates.append((overdue,
                           PRIORITY_WEIGHT.get(t.get("priority", "Medium"), 2),
                           1 if t["id"] in blocked_today else 0,
                           t))
    if not candidates:
        return None
    candidates.sort(key=lambda c: (-c[0], -c[1], -c[2],
                                   str(c[3].get("deadline") or "9999-12-31")))
    return candidates[0][3]


def expand_recurrence(task, start_day, end_day):
    """Expand a recurring task into one occurrence dict per date.

    recurrence: 'daily' | 'weekdays' | 'weekly' | 'monthly' | '' (none).
    Occurrences get ids like '<id>@2026-12-28' and the same duration.
    """
    rec = (task.get("recurrence") or "").strip().lower()
    if not rec:
        return [task]
    start_day, end_day = _parse_date(start_day), _parse_date(end_day)
    out, day = [], start_day
    while day <= end_day:
        hit = (rec == "daily"
               or (rec == "weekdays" and day.weekday() < 5)
               or (rec == "weekly" and day.weekday() == start_day.weekday())
               or (rec == "monthly" and day.day == start_day.day))
        if hit:
            occ = dict(task)
            occ["id"] = f"{task['id']}@{day.isoformat()}"
            occ["do_date"] = day.isoformat()
            occ["recurrence"] = ""
            out.append(occ)
        day += timedelta(days=1)
    return out


def forecast_finish(project_tasks, daily_capacity_min=240, today=None):
    """Forecast finish date from remaining work vs daily capacity.

    Returns {"remaining_min", "work_days_needed", "finish_date"}.
    """
    today = _parse_date(today) if today else date.today()
    remaining = sum(int(t.get("duration_min") or 60) for t in project_tasks
                    if t.get("status") != "done")
    days = -(-remaining // daily_capacity_min) if remaining else 0
    finish = today
    added = 0
    while added < days:
        finish += timedelta(days=1)
        if finish.weekday() < 5:
            added += 1
    return {"remaining_min": remaining, "work_days_needed": days,
            "finish_date": finish.isoformat()}
