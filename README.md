# MotionLoop — free Motion clone (AI auto-scheduler)

MotionLoop is a free, clean-room clone of **Motion** (usemotion.com), the
AI-first work platform that time-blocks your tasks onto your calendar and
re-plans the day whenever anything changes. Own code, no Motion branding,
MIT licence, free forever — $0 per seat, no card, no paid keys.

## What it does

- **Auto-scheduling engine** — tasks carry duration, deadline, priority
  (ASAP / High / Medium / Low), a do-date separate from the due date,
  dependencies and recurrence. The planner time-blocks them into open slots
  inside your working hours, around fixed calendar events (events always
  win), splits long tasks across gaps, and re-plans the whole day whenever
  a task or event changes. Deadline-at-risk warnings + "what to work on next".
- **Tasks** — CRUD, statuses, subtasks, comments, assignees, labels,
  search/filter, global task list, templates, bulk actions, and AI Task
  Inference (paste email/meeting text → tasks, rule-based local stand-in).
- **Projects** — CRUD, AI project generation from a prompt (template-based
  local stand-in), auto status/progress from task activity, delay flags,
  list + kanban views, SVG Timeline/Gantt, project templates, finish-date
  forecast from remaining-work velocity.
- **Calendar** — day / week / month views, fixed events, working-hours and
  focus-time settings, click-to-move reschedule, multi-timezone display,
  **booking pages** with automatic availability detection (public link,
  book-a-meeting form creates a real event; double-booking is rejected).
- **Meetings** — notetaker: paste a transcript → topics, summary, action
  items converted into assigned tasks, follow-up email draft.
- **Docs & AI** — docs/notes/wiki, AI Writer & Editor (local draft/proofread
  helpers), docs → tasks extraction, AI Chat (answers from your local data),
  AI Search across tasks/projects/docs/meetings, AI Workflows Builder
  (SOP text → workflow → project), 4 autonomous AI Employees (local
  stand-in routines), AI credit meter (7,500 / 15,000 per seat, configurable).
- **Team / Business** — capacity planning (load vs capacity per person),
  dashboards & reports (completion rate, on-time %, workload), time tracking
  (start/stop timer + manual entries), roles (admin/member/viewer), central
  billing ($0 — always free), priority support page.
- **Integrations & platform** — Gmail / Outlook / Google Meet / Zoom / Slack /
  MS Teams / HubSpot / Salesforce / Zapier / Siri as BYOK connect slots,
  public REST API (`/api/tasks`, `/api/projects`, `/api/events`, API-key auth),
  settings (working hours, timezone, AI key slot), one-click demo data,
  export JSON / CSV / ICS, keyboard shortcuts, PWA manifest.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py        # http://127.0.0.1:5000
```

First run seeds a demo user and settings; click **Load demo data** on the
dashboard for a realistic sample week. Tests: `python -m pytest -q`.

## AI stand-ins vs live AI

Every "AI" feature that needs a closed model in the original is a
deterministic local stand-in here, labelled as such in the UI. Add your own
LLM key in **Settings → Your LLM API key (BYOK)** and the stand-ins are the
upgrade path — no key is ever required and no network call is made at runtime.

## Not yet tested — you can test it yourself

- Live Google / Outlook / iCloud calendar sync (OAuth slots exist on the
  Integrations page; local events and the .ics export are fully tested).
- Live meeting recording + transcription (the notetaker works from a pasted
  transcript; recording needs a real mic and a transcription key).
- Real LLM answers via the BYOK key slot (the local stand-ins are tested).
- Native iOS / Android / desktop apps (the app is a PWA — installable from
  the browser; native apps need a device build).
- Siri voice capture (the integration slot exists; voice input needs a device).
- Any integration against the real third-party service (keys are BYOK).

## Security note

Data lives in a local SQLite file (`motionloop.db`); nothing leaves your
machine. The REST API needs an `X-API-Key` header. This project has no SOC 2
or GDPR certification — it is a free clone, not a hosted service.
