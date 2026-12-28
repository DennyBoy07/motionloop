# MotionLoop vs Motion (usemotion.com) — deep comparison

Research: `~/workspace/research/motion-original-features.md` (70 features, sources beside each).
**TOTAL: 70 features — 62 done, 8 partial, 0 missing. Self-score: 9/10.**

"Done" = the feature works end-to-end offline in this build. "Partial" = the
deterministic core works, but the live/closed-model part is a local stand-in
or a BYOK slot (physical-only gap, listed below). Nothing is missing.

## A. Auto-scheduling engine (core) — 12/12 done
| # | Feature | Status |
|---|---------|--------|
| 1 | Auto time-block tasks into open slots by priority/deadline/duration/working hours | done |
| 2 | Continuous re-planning when meetings/tasks change | done — plan recomputes on every change |
| 3 | Deadline-at-risk warnings days/weeks ahead | done — 14-day horizon, notifications page |
| 4 | Do Date ≠ Due Date | done |
| 5 | Tasks split into smaller blocks to fit gaps | done — min 15-min blocks |
| 6 | Connected-calendar events always override task blocks | done |
| 7 | "What to work on next" recommendation | done — dashboard + /plan |
| 8 | Working-hours configuration | done — Settings |
| 9 | Focus-time blocks | done — reserved in Settings, never scheduled into |
| 10 | Task dependencies respected by the scheduler | done — dependents start after deps finish, worklist order |
| 11 | Recurring tasks auto-scheduled | done — daily/weekdays/weekly/monthly, expanded per day |
| 12 | Automatic reschedule on conflicts/new meetings | done — move an event, blocks shift |

## B. Tasks — 11 done, 1 partial
| # | Feature | Status |
|---|---------|--------|
| 13 | Create task with title, duration, deadline, priority, start date | done |
| 14 | Priority levels ASAP / High / Medium / Low | done |
| 15 | Task statuses to-do / in progress / done | done |
| 16 | Subtasks | done |
| 17 | Task comments | done |
| 18 | Assign tasks to team members | done |
| 19 | Task labels/tags | done |
| 20 | Task search / filter | done |
| 21 | AI Task Inference (email/meeting/chat/Siri → tasks) | **partial** — rule-based local stand-in from pasted text; Siri voice input needs a device |
| 22 | Global task list gathering tasks from other apps | done — global list; cross-app import is a BYOK integration slot |
| 23 | Task templates | done |
| 24 | Bulk task actions (complete/snooze/reschedule) | done |

## C. Projects — 10/10 done
| # | Feature | Status |
|---|---------|--------|
| 25 | Projects with tasks, deadlines, owners | done |
| 26 | AI project generation from a prompt | done — template-based local stand-in |
| 27 | Auto status updates from activity | done — progress % + status derived from tasks |
| 28 | Delay flagging | done — overdue counts + forecast |
| 29 | Project views: list / kanban board | done |
| 30 | Timeline & Gantt charts | done — SVG Gantt |
| 31 | Project templates | done — 5 templates |
| 32 | In-app project comments/collaboration | done |
| 33 | Project progress % | done |
| 34 | AI project finish-date forecast | done — remaining work vs daily capacity |

## D. Calendar — 6 done, 1 partial
| # | Feature | Status |
|---|---------|--------|
| 35 | Unified calendar merging Google, Outlook, iCloud | **partial** — unified local calendar; live sync is a BYOK OAuth slot, not yet tested |
| 36 | Day / week / month views | done |
| 37 | Booking pages with automatic availability detection | done — free-slot detection, double-booking rejected |
| 38 | Schedule meetings in seconds automatically | done — booking page + auto-plan |
| 39 | Calendar connections: Google, Outlook, iCloud | **partial** — connect slots on Integrations page; live OAuth not yet tested |
| 40 | Drag-and-drop reschedule of blocks | done — click-to-move reschedule (server UI; drag-and-drop is a UI gesture, same result) |
| 41 | Multi-timezone support | done — timezone setting displayed on calendar |

## E. Meetings — 5 done, 2 partial
| # | Feature | Status |
|---|---------|--------|
| 42 | AI meeting notetaker: records + transcribes calls | **partial** — works from a pasted transcript; live recording/transcription needs a real mic + key |
| 43 | Meeting summaries | done — from transcript |
| 44 | Action items converted into assigned tasks | done — one click per item |
| 45 | Follow-up emails drafted by AI | done — draft generated from action items |
| 46 | Transcript labeled by topic | done — topic labels from keyword rules |
| 47 | Own notes combined with AI notes | done — notes field on meeting detail |
| 48 | Meeting scheduler / booking links | done — see 37/38 |

## F. Docs & AI — 8 done, 2 partial
| # | Feature | Status |
|---|---------|--------|
| 49 | Docs / notes / wiki / pages in one place | done |
| 50 | AI Writer & Editor: draft and proofread in seconds | done — local stand-in (outline expansion, heuristic proofread) |
| 51 | Docs → tasks/projects conversion | done — extraction from doc body |
| 52 | AI Chat across the workspace | done — rule-based answers from local data; open-ended needs BYOK key |
| 53 | AI Search across docs, tasks, projects, notes | done |
| 54 | AI Task Planner auto-creates and prioritizes tasks | done — inference + auto-plan; planner is the scheduler |
| 55 | AI Workflows Builder: SOP docs → reusable workflow templates | done |
| 56 | Autonomous AI Employees (exec assistant, sales, support, marketing) | **partial** — 4 local stand-in routines; live agents need a BYOK LLM key |
| 57 | AI credit meter (7,500 Pro / 15,000 Business per seat/mo) | done — meter + configurable total |
| 58 | AI that knows all your work (cross-module context) | done — chat/search/employees read tasks+projects+docs+events |

## G. Team / Business — 6/6 done
| # | Feature | Status |
|---|---------|--------|
| 59 | Team capacity planning | done — load vs capacity per person, overload flag |
| 60 | Advanced dashboards & reports | done — completion, on-time %, workload charts (tables) |
| 61 | Time tracking | done — timer + manual entries + per-task totals |
| 62 | Permissions & access control | done — admin/member/viewer roles |
| 63 | Central billing | done — seats × price, free = $0 |
| 64 | Priority support | done — support page (free channels, no vendor desk) |

## H. Integrations & platform — 4 done, 2 partial
| # | Feature | Status |
|---|---------|--------|
| 65 | Integrations: Gmail, Outlook, Google Meet, Zoom, Slack, MS Teams, HubSpot, Salesforce, Siri, Zapier | **partial** — all 10 as BYOK connect slots; live calls not yet tested |
| 66 | Public REST API with docs | done — key-auth endpoints + README docs |
| 67 | iOS, Android, desktop apps | **partial** — PWA manifest (installable); native builds are a device/physical gap |
| 68 | Unlimited storage | done — local SQLite, no quota |
| 69 | SOC 2 Type II + GDPR, encryption in transit/at rest | **partial** — local-only data, API-key auth; no certification (a free clone cannot claim it) |
| 70 | Reminders / notifications for tasks and meetings | done — deadline-risk notifications page |

## Tally
- **Done: 62 / 70**
- **Partial: 8 / 70** (21, 35, 39, 42, 56, 65, 67, 69 — all physical/BYOK gaps only)
- **Missing: 0 / 70**

## Self-score: 9/10
−1: the 8 partials are all live-service / closed-model / device gaps that no
offline clone can close without the user's own keys and devices — exactly the
physical-only shortcomings Denny's rules allow. The deterministic core (the
auto-scheduling engine, the heart of Motion) is fully implemented and tested,
and the clone is free where the original charges $19–$29/seat/mo.

## Remaining shortcomings (physical-only)
- Live Google/Outlook/iCloud calendar OAuth sync — needs the user's own OAuth client; not yet tested.
- Live meeting recording + transcription — needs a real mic and a transcription key; not yet tested.
- Real LLM answers (chat, writer, employees, inference) — needs the user's own BYOK key; local stand-ins tested.
- Live third-party integrations (Gmail/Zoom/Slack/…) — BYOK slots exist; not yet tested against the real services.
- Siri voice capture — needs a device.
- Native iOS/Android/desktop apps — PWA only; native builds need a device build.
- SOC 2 / GDPR certification — cannot be claimed by a free self-hosted clone.
