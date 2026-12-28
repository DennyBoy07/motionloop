"""MotionLoop local AI stand-ins (rule-based, fully offline).

Every "AI" feature in the original that needs a closed model is mirrored
here with deterministic local heuristics, clearly labelled in the UI as a
local stand-in. A BYOK LLM key slot in Settings is the upgrade path for
real model calls; no network call is ever made by this module.
"""

import re
from datetime import date, timedelta

# ---------------------------------------------------------------- task inference
ACTION_VERBS = ("send", "email", "call", "review", "prepare", "draft",
                "finish", "complete", "schedule", "book", "update", "fix",
                "write", "create", "check", "follow", "ship", "launch",
                "meet", "pay", "file", "submit", "approve", "share", "test")
PRIORITY_WORDS = {"asap": "ASAP", "urgent": "ASAP", "critical": "ASAP",
                  "important": "High", "soon": "High", "whenever": "Low",
                  "someday": "Low"}
DURATION_WORDS = {"quick": 15, "short": 30, "hour": 60, "long": 120,
                  "all day": 240, "afternoon": 180, "morning": 120}


def infer_tasks(text):
    """Extract tasks from pasted email / meeting / chat text.

    Rule-based: split into sentences/lines, keep lines with an action verb
    or a checkbox/bullet, guess priority + duration from cue words.
    Returns a list of task dicts (title, priority, duration_min, notes).
    """
    tasks = []
    lines = re.split(r"[\n\r]+|(?<=[.!?])\s+", text or "")
    for raw in lines:
        line = raw.strip(" \t-•*[]\u2610\u2611")
        if len(line) < 8:
            continue
        low = line.lower()
        if not any(v in low for v in ACTION_VERBS) and not line.startswith(("TODO", "Todo", "Action")):
            continue
        priority = "Medium"
        for word, level in PRIORITY_WORDS.items():
            if word in low:
                priority = level
                break
        duration = 60
        for word, mins in DURATION_WORDS.items():
            if word in low:
                duration = mins
                break
        m = re.search(r"(\d+)\s*(min|mins|minutes|hr|hrs|hour|hours)", low)
        if m:
            duration = int(m.group(1)) * (60 if "h" in m.group(2) else 1)
        # assignee cue: "Name: do X" or "@Name do X"
        assignee = None
        m2 = re.match(r"(?:@)?([A-Z][a-z]+)\s*[:\-]\s+(.+)", line)
        if m2 and m2.group(1).lower() not in ("todo", "action", "note"):
            assignee, line = m2.group(1), m2.group(2)
        title = line[:120].strip().rstrip(".")
        if title and not any(t["title"] == title for t in tasks):
            tasks.append({"title": title, "priority": priority,
                          "duration_min": duration, "assignee_name": assignee,
                          "notes": "Inferred locally from pasted text (stand-in)."})
    return tasks


# ---------------------------------------------------------------- AI writer
def expand_outline(outline):
    """Turn a short outline into a structured draft (local stand-in)."""
    points = [p.strip(" -•\t") for p in (outline or "").splitlines() if p.strip()]
    if not points:
        return ""
    parts = [f"# {points[0]}", "",
             "## Overview",
             "This note was drafted locally by MotionLoop's AI Writer stand-in. "
             "Add your details below each heading, then convert any line into a task.",
             ""]
    for p in points[1:]:
        parts += [f"## {p}", "", f"- Key point about {p.lower()}.", ""]
    parts += ["## Next steps", "", "- [ ] Review this draft", "- [ ] Turn open items into tasks"]
    return "\n".join(parts)


def proofread(text):
    """Heuristic proofread: double spaces, repeated words, missing capitals."""
    issues = []
    if "  " in (text or ""):
        issues.append("Double spaces found — collapsed to single spaces.")
    fixed = re.sub(r"\s+", " ", text or "").strip()
    fixed = re.sub(r"\b(\w+)\s+\1\b", r"\1", fixed, flags=re.I)
    if fixed != (text or "").strip():
        issues.append("Repeated word removed.")
    fixed = re.sub(r"(^|[.!?]\s+)([a-z])",
                   lambda m: m.group(1) + m.group(2).upper(), fixed)
    return {"fixed_text": fixed,
            "issues": issues or ["No obvious issues found."],
            "note": "Local heuristic proofread (stand-in, not a live LLM)."}


def summarise(text, max_sentences=3):
    """Extractive summary: first sentences + sentences with cue words."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]
    if not sentences:
        return ""
    cues = ("decided", "action", "deadline", "next", "important", "agreed", "todo")
    scored = sorted(sentences,
                    key=lambda s: (-sum(c in s.lower() for c in cues), sentences.index(s)))
    picked = sorted(scored[:max_sentences], key=sentences.index)
    return " ".join(picked)


# ---------------------------------------------------------------- meeting notetaker
TOPIC_WORDS = {"budget": "Budget", "deadline": "Timeline", "launch": "Launch",
               "hiring": "Hiring", "product": "Product", "marketing": "Marketing",
               "sales": "Sales", "design": "Design", "risk": "Risks",
               "customer": "Customers", "roadmap": "Roadmap", "pricing": "Pricing"}


def analyse_meeting(transcript):
    """Label a transcript by topic, summarise, pull action items.

    Returns {"topics": [...], "summary": str, "action_items": [...]}.
    """
    text = transcript or ""
    topics = sorted({label for word, label in TOPIC_WORDS.items()
                     if word in text.lower()})
    actions = []
    for t in infer_tasks(text):
        actions.append({"title": t["title"], "priority": t["priority"],
                        "duration_min": t["duration_min"],
                        "assignee_name": t.get("assignee_name")})
    return {"topics": topics or ["General"],
            "summary": summarise(text, 4),
            "action_items": actions,
            "note": "Local stand-in: paste a transcript. Live recording + "
                    "transcription needs a BYOK key / a real mic — not yet tested."}


def draft_followup(meeting_title, action_items, host_name="Team"):
    lines = [f"Hi team,", "",
             f"Thanks for the meeting on {meeting_title}. Here's what we agreed:",
             ""]
    for a in action_items:
        owner = a.get("assignee_name") or "TBD"
        lines.append(f"- {a['title']} — {owner}")
    lines += ["", "Let me know if I missed anything.", "", f"Best,\n{host_name}"]
    return "\n".join(lines)


# ---------------------------------------------------------------- AI chat / search
def ai_chat_answer(question, tasks, projects, docs, events):
    """Rule-based assistant answering from local workspace data."""
    q = (question or "").lower()
    if any(w in q for w in ("next", "what should i", "work on")):
        open_tasks = [t for t in tasks if t.get("status") != "done"]
        if not open_tasks:
            return "Nothing open — you're all caught up. Add a task to get started."
        top = sorted(open_tasks,
                     key=lambda t: (-{"ASAP": 4, "High": 3, "Medium": 2, "Low": 1}.get(t.get("priority", "Medium"), 2),
                                    str(t.get("deadline") or "9999")))[:3]
        return ("Work on these next: " + "; ".join(
            f"{t['title']} ({t.get('priority')}, due {t.get('deadline') or 'no date'})"
            for t in top) + ".")
    if "deadline" in q or "due" in q or "risk" in q:
        risky = [t for t in tasks
                 if t.get("status") != "done" and t.get("deadline")
                 and t["deadline"] <= (date.today() + timedelta(days=7)).isoformat()]
        if not risky:
            return "No deadlines in the next 7 days. Nothing at risk right now."
        return ("Due within 7 days: " + "; ".join(
            f"{t['title']} ({t['deadline']})" for t in risky) + ".")
    if "project" in q:
        if not projects:
            return "No projects yet. Create one from the Projects page."
        return ("Your projects: " + "; ".join(
            f"{p['name']} — {p.get('progress', 0)}% done" for p in projects) + ".")
    if "meeting" in q or "calendar" in q:
        if not events:
            return "No events scheduled. Your calendar is clear."
        return ("Upcoming: " + "; ".join(
            f"{e['title']} ({e['start']})" for e in events[:5]) + ".")
    if "how many" in q and "task" in q:
        done = sum(1 for t in tasks if t.get("status") == "done")
        return f"You have {len(tasks)} tasks, {done} done and {len(tasks) - done} open."
    return ("I can answer from your local workspace: ask about what to work on "
            "next, deadlines at risk, projects, meetings, or task counts. "
            "For open-ended questions, add a BYOK LLM key in Settings.")


def ai_search(query, tasks, projects, docs, meetings):
    """Keyword search across tasks, projects, docs and meetings."""
    q = (query or "").lower().strip()
    if not q:
        return []
    results = []
    for t in tasks:
        if q in (t.get("title", "") + " " + (t.get("description") or "")).lower():
            results.append({"kind": "Task", "title": t["title"],
                            "detail": f"{t.get('priority')} · due {t.get('deadline') or '—'}",
                            "link": "/tasks"})
    for p in projects:
        if q in (p.get("name", "") + " " + (p.get("description") or "")).lower():
            results.append({"kind": "Project", "title": p["name"],
                            "detail": p.get("description", "")[:80], "link": "/projects"})
    for d in docs:
        if q in (d.get("title", "") + " " + (d.get("body") or "")).lower():
            results.append({"kind": "Doc", "title": d["title"],
                            "detail": (d.get("body") or "")[:80], "link": "/docs"})
    for m in meetings:
        if q in (m.get("title", "") + " " + (m.get("transcript") or "")).lower():
            results.append({"kind": "Meeting", "title": m["title"],
                            "detail": (m.get("summary") or "")[:80], "link": "/meetings"})
    return results[:30]


# ---------------------------------------------------------------- project generation
PROJECT_TEMPLATES = {
    "product launch": {
        "name": "Product Launch",
        "tasks": [("Define launch goals & success metrics", "High", 60),
                  ("Draft launch announcement", "Medium", 90),
                  ("Prepare demo video", "High", 120),
                  ("Set up landing page", "High", 180),
                  ("Brief support team", "Medium", 45),
                  ("Launch day checklist", "ASAP", 60),
                  ("Post-launch retro", "Low", 60)],
    },
    "website": {
        "name": "Website Redesign",
        "tasks": [("Audit current site", "High", 120),
                  ("Draft new sitemap", "High", 90),
                  ("Design homepage mockup", "High", 240),
                  ("Build pages", "Medium", 480),
                  ("QA & fix bugs", "High", 180),
                  ("Go live", "ASAP", 60)],
    },
    "marketing": {
        "name": "Marketing Campaign",
        "tasks": [("Define audience & channels", "High", 90),
                  ("Write campaign copy", "Medium", 120),
                  ("Design creatives", "Medium", 180),
                  ("Schedule posts", "Low", 60),
                  ("Measure results", "Medium", 60)],
    },
    "onboarding": {
        "name": "New Hire Onboarding",
        "tasks": [("Prepare laptop & accounts", "ASAP", 60),
                  ("Welcome meeting", "High", 60),
                  ("Assign onboarding buddy", "Medium", 30),
                  ("First-week goals", "High", 90),
                  ("30-day check-in", "Medium", 45)],
    },
    "event": {
        "name": "Event Planning",
        "tasks": [("Book venue", "ASAP", 90),
                  ("Send invitations", "High", 60),
                  ("Confirm speakers", "High", 120),
                  ("Prepare run-of-show", "Medium", 120),
                  ("Day-of coordination", "ASAP", 240)],
    },
}


def generate_project(prompt):
    """Prompt -> project + tasks from built-in templates (local stand-in)."""
    low = (prompt or "").lower()
    for key, tpl in PROJECT_TEMPLATES.items():
        if key in low:
            return {"name": tpl["name"],
                    "description": f"Generated locally from prompt: {prompt!r} "
                                   f"(template: {tpl['name']}).",
                    "tasks": [{"title": t, "priority": p, "duration_min": d}
                              for t, p, d in tpl["tasks"]]}
    words = [w for w in re.split(r"\W+", prompt or "") if len(w) > 3][:4]
    name = " ".join(w.capitalize() for w in words) or "New Project"
    return {"name": name,
            "description": f"Generated locally from prompt: {prompt!r} "
                           "(generic template — pick a named template like "
                           "'product launch' for a fuller plan).",
            "tasks": [{"title": f"Plan {name}", "priority": "High", "duration_min": 60},
                      {"title": f"Execute {name}", "priority": "Medium", "duration_min": 180},
                      {"title": f"Review {name}", "priority": "Low", "duration_min": 60}]}


def workflow_from_sop(sop_text):
    """SOP text -> workflow template steps (local stand-in)."""
    steps = []
    for i, line in enumerate((sop_text or "").splitlines(), 1):
        line = line.strip(" -•\t1234567890. ")
        if len(line) < 4:
            continue
        steps.append({"order": i, "title": line[:100],
                      "duration_min": 30,
                      "notes": "Step extracted from SOP text (local stand-in)."})
    return steps


# ---------------------------------------------------------------- AI employees
AI_EMPLOYEES = {
    "executive-assistant": "Executive Assistant",
    "sales": "Sales Agent",
    "support": "Support Agent",
    "marketing": "Marketing Agent",
}


def ai_employee(kind, tasks, projects, docs, events):
    """Run one autonomous AI employee (local stand-in routine).

    Each employee reads the local workspace and produces a draft the user
    can act on. A live version would call a real model with a BYOK key.
    """
    open_tasks = [t for t in tasks if t.get("status") != "done"]
    if kind == "executive-assistant":
        lines = ["Your day, planned:", ""]
        for t in sorted(open_tasks,
                        key=lambda t: (-{"ASAP": 4, "High": 3, "Medium": 2, "Low": 1}.get(t.get("priority", "Medium"), 2)))[:5]:
            lines.append(f"- {t['title']} ({t.get('priority')}, {t.get('duration_min')} min, due {t.get('deadline') or '—'})")
        overdue = [t for t in open_tasks if t.get("deadline") and t["deadline"] < date.today().isoformat()]
        if overdue:
            lines += ["", "Needs your attention (overdue):"]
            lines += [f"- {t['title']} (due {t['deadline']})" for t in overdue]
        return {"title": "Executive Assistant", "output": "\n".join(lines)}
    if kind == "sales":
        names = ", ".join(p["name"] for p in projects) or "no active projects"
        return {"title": "Sales Agent",
                "output": ("Outreach draft:\n\nHi — we're working on " + names +
                           " and would love to show you how it helps your team. "
                           "Can we book 30 minutes this week? (Booking link: /book/1)\n\n"
                           f"Open follow-ups: {len(open_tasks)} tasks.")}
    if kind == "support":
        doc_titles = ", ".join(d["title"] for d in docs[:5]) or "no docs yet"
        return {"title": "Support Agent",
                "output": ("Reply draft:\n\nThanks for writing in! Based on our docs "
                           f"({doc_titles}), here's what to try first. If that doesn't "
                           "help, I'll turn this into a task for the team.")}
    if kind == "marketing":
        top = projects[0]["name"] if projects else "your project"
        return {"title": "Marketing Agent",
                "output": (f"Launch post draft:\n\nWe're shipping {top}! "
                           f"{len(open_tasks)} things left on the list and the plan is "
                           "already on the calendar. Follow along — updates every week.")}
    return {"title": "Unknown employee", "output": "No such employee."}
