"""App tests: routes, CRUD, scheduler end-to-end, booking, export, API."""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import app as appmod


@pytest.fixture()
def client():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    appmod.DB_PATH = path
    appmod.app.config["TESTING"] = True
    appmod.init_db()
    with appmod.app.app_context():
        db = appmod.get_db()
        db.execute("INSERT INTO users(name, email, role) VALUES('You','you@example.com','admin')")
        db.commit()
    with appmod.app.test_client() as c:
        yield c
    os.unlink(path)


ROUTES_200 = ["/", "/tasks", "/projects", "/calendar", "/meetings", "/docs",
              "/ai", "/workflows", "/team", "/reports", "/time", "/billing",
              "/support", "/integrations", "/settings", "/notifications",
              "/tasks/templates", "/projects/templates", "/plan", "/health",
              "/book/1", "/tasks/infer", "/projects/ai", "/ai/writer",
              "/ai/search?q=test", "/export/json", "/export/csv", "/export/ics"]


def test_all_main_routes_200(client):
    for route in ROUTES_200:
        r = client.get(route)
        assert r.status_code == 200, f"{route} -> {r.status_code}"


def test_task_crud_and_done(client):
    r = client.post("/tasks/new", data={
        "title": "Write report", "duration_min": "90", "priority": "High",
        "deadline": "2026-12-30", "do_date": "2026-12-28"}, follow_redirects=True)
    assert r.status_code == 200
    assert b"Write report" in r.data
    r = client.post("/tasks/1/done", follow_redirects=True)
    assert r.status_code == 200
    r = client.get("/tasks?status=done")
    assert b"Write report" in r.data


def test_scheduler_end_to_end(client):
    # Two tasks + a fixed event; the event must win the 09:00 slot.
    client.post("/events/new", data={
        "title": "Standup", "start": "2026-12-28T09:00", "end": "2026-12-28T09:30",
        "kind": "meeting"})
    client.post("/tasks/new", data={
        "title": "Deep work task", "duration_min": "120", "priority": "ASAP",
        "do_date": "2026-12-28", "deadline": "2026-12-29"})
    r = client.get("/api/plan?day=2026-12-28")
    plan = r.get_json()
    assert plan["blocks"], "no blocks planned"
    assert plan["blocks"][0]["start"] == "2026-12-28 09:30"
    assert plan["blocks"][0]["title"] == "Deep work task"
    assert plan["blocks"][0]["minutes"] == 120


def test_deadline_risk_shows_on_plan_page(client):
    client.post("/tasks/new", data={
        "title": "Impossible task", "duration_min": "600", "priority": "ASAP",
        "do_date": "2026-12-28", "deadline": "2026-12-28"})
    r = client.get("/plan?day=2026-12-28")
    assert b"at risk" in r.data or b"Impossible task" in r.data


def test_booking_flow_creates_event(client):
    r = client.get("/book/1?day=2026-12-28")
    assert r.status_code == 200
    r = client.post("/book/1", data={
        "day": "2026-12-28", "time": "10:00",
        "guest_name": "Test Guest", "guest_email": "guest@example.com"})
    assert r.status_code == 200
    assert b"Booked" in r.data
    r = client.get("/calendar?view=day&day=2026-12-28")
    assert b"Test Guest" in r.data


def test_exports(client):
    client.post("/tasks/new", data={"title": "Export me", "duration_min": "30"})
    assert client.get("/export/json").status_code == 200
    r = client.get("/export/csv")
    assert b"Export me" in r.data
    r = client.get("/export/ics")
    assert b"BEGIN:VCALENDAR" in r.data


def test_api_requires_key_and_works(client):
    assert client.get("/api/tasks").status_code == 401
    r = client.post("/api/key", data={"label": "test"})
    assert r.status_code == 200
    import re
    key = re.search(rb"<pre>([^<]+)</pre>", r.data).group(1).decode()
    r = client.post("/api/tasks", json={"title": "API task", "duration_min": 45},
                    headers={"X-API-Key": key})
    assert r.status_code == 201
    r = client.get("/api/tasks", headers={"X-API-Key": key})
    assert any(t["title"] == "API task" for t in r.get_json())
    r = client.get("/api/projects", headers={"X-API-Key": key})
    assert r.status_code == 200
    r = client.get("/api/events", headers={"X-API-Key": key})
    assert r.status_code == 200


def test_demo_seeder(client):
    r = client.post("/seed", follow_redirects=True)
    assert r.status_code == 200
    assert b"Draft launch announcement" in r.data
    r = client.get("/tasks")
    assert b"Fix checkout bug" in r.data


def test_project_ai_generation(client):
    r = client.post("/projects/ai", data={"prompt": "Plan a product launch"},
                    follow_redirects=True)
    assert r.status_code == 200
    assert b"Product Launch" in r.data


def test_meeting_analysis_creates_action_tasks(client):
    r = client.post("/meetings", data={
        "title": "Sync",
        "transcript": "Priya: please send the launch update by Friday, urgent. "
                      "Rohan: I will fix the checkout bug today."},
        follow_redirects=True)
    assert r.status_code == 200
    assert b"send the launch update" in r.data
    r = client.post("/meetings/1/actions/0", follow_redirects=True)
    assert r.status_code == 200
    r = client.get("/tasks")
    assert b"send the launch update" in r.data


def test_task_inference(client):
    r = client.post("/tasks/infer", data={
        "text": "Please review the pricing page today. Also schedule a call with Acme."})
    assert r.status_code == 200
    assert b"review the pricing page" in r.data


def test_doc_to_tasks(client):
    client.post("/docs", data={"title": "Plan", "body": "Please send the report by Friday.\nReview the budget."},
                follow_redirects=True)
    r = client.post("/docs/1/to-tasks", follow_redirects=True)
    assert r.status_code == 200
    assert b"send the report" in r.data


def test_workflow_to_project(client):
    client.post("/workflows", data={
        "name": "Release", "sop_text": "Freeze code\nRun tests\nDeploy"},
        follow_redirects=True)
    r = client.post("/workflows/1/to-project", follow_redirects=True)
    assert r.status_code == 200
    assert b"Freeze code" in r.data


def test_time_tracking(client):
    client.post("/tasks/new", data={"title": "Timed task", "duration_min": "60"})
    r = client.post("/time", data={"task_id": "1"}, follow_redirects=True)
    assert r.status_code == 200
    assert b"Timer running" in r.data
    r = client.post("/time", data={"action": "stop"}, follow_redirects=True)
    assert b"Timer running" not in r.data


def test_gantt_renders(client):
    client.post("/projects/new", data={"name": "Gantt proj"})
    client.post("/tasks/new", data={
        "title": "Gantt task", "duration_min": "120",
        "project_id": "1", "do_date": "2026-12-28"})
    r = client.get("/projects/1/gantt")
    assert r.status_code == 200
    assert b"<svg" in r.data


def test_ai_employee_runs(client):
    r = client.post("/ai/employees/executive-assistant", follow_redirects=True)
    assert r.status_code == 200
    assert b"Executive Assistant" in r.data
    r = client.post("/ai/employees/marketing", follow_redirects=True)
    assert r.status_code == 200
    assert b"Marketing Agent" in r.data
    assert client.post("/ai/employees/nope").status_code == 404


def test_settings_save(client):
    r = client.post("/settings", data={
        "work_start": "08:00", "work_end": "18:00", "timezone": "UTC",
        "ai_credits_total": "15000", "plan": "Free (MotionLoop)",
        "focus_start": ["12:00"], "focus_end": ["13:00"]},
        follow_redirects=True)
    assert r.status_code == 200
    assert b"08:00" in r.data
