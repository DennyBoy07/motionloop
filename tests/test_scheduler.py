"""Unit tests for the MotionLoop auto-scheduling engine."""

import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scheduler as s

DAY = "2026-12-28"  # a Monday


def task(tid, **kw):
    t = {"id": tid, "title": f"Task {tid}", "duration_min": 60,
         "deadline": "2026-12-31", "priority": "Medium", "status": "todo",
         "do_date": DAY, "depends_on": []}
    t.update(kw)
    return t


def test_blocks_tasks_by_priority_first():
    tasks = [task(1, priority="Low", duration_min=60),
             task(2, priority="ASAP", duration_min=60)]
    plan = s.plan_day(DAY, tasks, [])
    assert plan["blocks"][0]["task_id"] == 2
    assert plan["blocks"][1]["task_id"] == 1


def test_events_always_override_task_blocks():
    events = [{"start": "2026-12-28 09:00", "end": "2026-12-28 10:30"}]
    plan = s.plan_day(DAY, [task(1, duration_min=60)], events)
    assert plan["blocks"][0]["start"] == "2026-12-28 10:30"
    assert not plan["unscheduled"]


def test_long_task_splits_across_gaps():
    events = [{"start": "2026-12-28 11:00", "end": "2026-12-28 12:00"}]
    plan = s.plan_day(DAY, [task(1, duration_min=240)], events)
    assert len(plan["blocks"]) == 2
    assert plan["blocks"][0]["minutes"] == 120  # 09:00-11:00
    assert plan["blocks"][1]["minutes"] == 120  # 12:00-14:00
    assert plan["blocks"][0]["part"] == 1 and plan["blocks"][1]["part"] == 2


def test_replan_after_event_added_moves_blocks():
    tasks = [task(1, duration_min=120)]
    before = s.plan_day(DAY, tasks, [])
    after = s.plan_day(DAY, tasks,
                       [{"start": "2026-12-28 09:00", "end": "2026-12-28 10:00"}])
    assert before["blocks"][0]["start"] == "2026-12-28 09:00"
    assert after["blocks"][0]["start"] == "2026-12-28 10:00"


def test_unscheduled_when_day_full():
    tasks = [task(1, duration_min=600)]  # 10h > 8h working day
    plan = s.plan_day(DAY, tasks, [])
    assert plan["unscheduled"]
    assert plan["unscheduled"][0]["remaining_min"] == 120


def test_dependency_blocks_until_done():
    a = task(1, duration_min=60)
    b = task(2, duration_min=60, depends_on=[1])
    plan = s.plan_day(DAY, [a, b], [])
    # b is scheduled only AFTER a's block ends (dependency respected).
    a_block = [x for x in plan["blocks"] if x["task_id"] == 1][0]
    b_block = [x for x in plan["blocks"] if x["task_id"] == 2][0]
    assert b_block["start"] >= a_block["end"]
    assert b_block["start"] == "2026-12-28 10:00"
    # If the dependency is not planned at all, b waits.
    c = task(3, duration_min=60, depends_on=[99])
    plan2 = s.plan_day(DAY, [c], [])
    assert any(u["id"] == 3 for u in plan2["unscheduled"])


def test_deadline_risk_flags_impossible_task():
    tasks = [task(1, duration_min=600, deadline="2026-12-28")]
    plans = {DAY: s.plan_day(DAY, tasks, [])}
    risks = s.deadline_risk(tasks, plans, today=date(2026, 12, 28))
    assert len(risks) == 1 and risks[0]["risk"] == "at risk"


def test_overdue_task_flagged():
    tasks = [task(1, deadline="2026-12-27")]
    risks = s.deadline_risk(tasks, {}, today=date(2026, 12, 28))
    assert risks[0]["risk"] == "overdue"


def test_next_task_prefers_asap_overdue():
    tasks = [task(1, priority="Medium", deadline="2026-12-29"),
             task(2, priority="ASAP", deadline="2026-12-31"),
             task(3, priority="Low", deadline="2026-12-27")]
    nxt = s.next_task(tasks, today=date(2026, 12, 28))
    assert nxt["id"] == 3  # overdue wins


def test_recurrence_daily_and_weekdays():
    t = task(1, recurrence="daily")
    assert len(s.expand_recurrence(t, "2026-12-28", "2026-12-30")) == 3
    t2 = task(2, recurrence="weekdays")
    occ = s.expand_recurrence(t2, "2026-12-28", "2027-01-03")  # Mon..Sun
    assert len(occ) == 5
    assert all(o["do_date"] for o in occ)


def test_plan_range_carries_work_forward():
    tasks = [task(1, duration_min=600)]
    plans = s.plan_range("2026-12-28", "2026-12-29", tasks, {})
    assert plans["2026-12-28"]["blocks"]
    assert plans["2026-12-29"]["blocks"]
    total = sum(b["minutes"] for p in plans.values() for b in p["blocks"])
    assert total == 600


def test_working_hours_respected():
    plan = s.plan_day(DAY, [task(1, duration_min=60)], [],
                      work_start="10:00", work_end="16:00")
    assert plan["blocks"][0]["start"] == "2026-12-28 10:00"
    assert plan["blocks"][0]["end"] == "2026-12-28 11:00"


def test_focus_blocks_reserved():
    plan = s.plan_day(DAY, [task(1, duration_min=120)], [],
                      focus_blocks=[{"start": "09:00", "end": "10:00"}])
    assert plan["blocks"][0]["start"] == "2026-12-28 10:00"


def test_forecast_finish():
    tasks = [task(1, duration_min=480), task(2, duration_min=480, status="done")]
    f = s.forecast_finish(tasks, daily_capacity_min=240, today=date(2026, 12, 28))
    assert f["remaining_min"] == 480
    assert f["work_days_needed"] == 2
    assert f["finish_date"] == "2026-12-30"  # Tue + Wed (skips weekend none here)
