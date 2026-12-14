# Sentinel — Implementation Audit

**Project:** Sentinel — Autonomous Personal Digital Monitoring Agent  
**Repository:** `agentic_ai_sentinal`  
**Audit date:** 10 October 2026  
**Method:** Read-only inspection of source, configuration templates, n8n workflow JSON, tests, and a safe local test run. No application code, database, environment files, cloud resources, or running services were modified. Secret values are not reproduced. A setting is reported only as present or absent.

The sections below are the original audit. **Appendix A** is the later read-only reconciliation. **Appendix B** records the remediation that was implemented and tested after that. Where they disagree, Appendix B is the current code. The earlier sections are kept as historical evidence.

This document distinguishes:

| Label | Meaning |
| --- | --- |
| Implemented | The behavior exists in the current source and is reachable from an application path. |
| Tested | An automated test exercised that behavior in this audit, or the test file asserts it and that test passed in this run. |
| Partially implemented | Code exists, but a required external service, fixture, or caller is missing or incomplete. |
| Planned / documented only | Described in README, comments, or demo scripts, and not confirmed by the execution path. |
| Unverified | Not executed in this audit (live Gmail, Pub/Sub, n8n container, public websites, Groq). |

README claims are not treated as evidence.

---

## Part 1 — Project overview

### Name and purpose

Sentinel is a local web application that lets a user register a public URL or a Gmail goal in natural language, then records observations and creates alerts when a later event is judged to match that goal.

Website checks are scheduled outside the app. Gmail is processed from mailbox history (a local poll, plus an optional Pub/Sub webhook).

### Problem statement

A conventional monitor reports every byte-level or hash-level change. Many of those changes are irrelevant (counters, clocks, unrelated edits). Sentinel’s stated problem is to separate “the page or inbox changed” from “the change is the event the user asked about,” and to alert only for the latter.

### Motivation and target users

The implementation is an academic Agentic AI demonstration for a single local operator. There is no account system, no multi-tenant product surface, and no production hosting configuration that was verified as deployed.

Target user in the code: the browser that holds the `sentinel_user` cookie (`backend/app/identity.py`). That cookie identifies a local user id. It is not a login.

### Main objectives (as implemented)

1. Create, list, pause, and delete website monitors with a URL and a natural-language goal.
2. Fetch a page, hash normalized text, and compare it with the stored snapshot.
3. On a hash change, ask an analysis model whether the change matches the goal, then ask an action model whether to alert.
4. Store observations and alerts in SQLite and show them in the React UI.
5. Connect Gmail with OAuth, store encrypted tokens, and assess new messages against Gmail monitors.
6. Keep deterministic safety checks (blocked pages, timeouts, duplicate alerts) outside the model.

### Functional requirements evidenced in code

| Requirement | Status | Evidence |
| --- | --- | --- |
| Create a website monitor with goal + URL | Implemented, tested | `POST /api/monitors` in `backend/app/main.py`; `MonitorStore.create_monitor` |
| Scheduled website check about every 10 seconds | Implemented in workflow JSON; runtime unverified | `n8n/sentinel-scheduled-checks.json` interval `secondsInterval: 10`; calls `POST /api/monitors/{id}/check` |
| Manual “check now” | Implemented | Same check route used by the UI client `frontend/src/api/monitors.ts` |
| Hash-based change detection | Implemented, tested | `hash_content` in `backend/app/tools/page_extract.py`; `run_monitor_check` in `backend/app/services/monitoring.py` |
| Goal judgment only after a real text change | Implemented, tested | Analysis is skipped when hashes match or `observation_texts_equivalent` is true |
| Alert only when analysis and action both say so | Implemented, tested | `_should_create_alert` |
| Gmail OAuth connect / status / disconnect | Implemented; live Google consent unverified | `backend/app/routers/gmail.py`, `backend/app/services/gmail.py` |
| Gmail message assessment and matched-email storage | Implemented, unit-tested; live inbox unverified | `process_email`, table `gmail_matches` |
| Dashboard, monitors, Gmail, alerts, integrations screens | Implemented; browser walkthrough not run in this audit | `frontend/src/App.tsx`, `frontend/src/utils/views.ts` |
| WhatsApp notification | Partially implemented | `backend/app/services/notifications.py` sends WhatsApp only if tokens are set; this environment has those tokens unset, so the mock path is what would run |

### Non-functional requirements evidenced in code

| Requirement | What the code actually does |
| --- | --- |
| Local single-process API | FastAPI via `uvicorn app.main:app` (`backend/app/main.py`) |
| Persistence | SQLite file from `DATABASE_PATH` (default `sentinel.db`) |
| User separation | Cookie user id is stored on new monitors. `GET /api/monitors` returns **all** rows (`list_monitors`), not `list_monitors_for_user`. Isolation is incomplete. |
| Timeouts | HTTP timeout `REQUEST_TIMEOUT_SECONDS` (example default 15). Browser timeout `BROWSER_TIMEOUT_SECONDS` (example default 20). n8n check timeout 180 seconds. |
| Idempotent alerts | Unique index on `(monitor_id, content_hash)` for alerts |
| Secret handling | Gmail tokens encrypted with Fernet before `token_blob` is stored (`backend/app/integrations/tokens.py`) |
| Prompt-injection stance | Email body is labeled untrusted in the Gmail assessment prompt. There is no separate sanitizer that strips instructions from page text before it is sent to the model. |

### Scope and limitations (current tree)

In scope: one public URL per website monitor, readable HTML text, optional headless Chromium when the HTTP extract is too short, Gmail readonly access, SQLite, a four-specialist Strands design.

Out of scope in this tree: a dedicated YouTube, X, Instagram, or Twitch adapter; clicking, scrolling, or logging in; a real user accounts system; automatic WhatsApp on every alert (notify is a separate `POST /api/alerts/{id}/notify`).

### What makes it agentic, and what does not

Agentic pieces that the code actually calls on the live website path:

- **Monitoring Agent** (`monitoring_agent`): a Strands `Agent` with tools `check_webpage` and `render_page`. Used when a monitor has no stored `fetch_method`.
- **Analysis Agent** (`analysis_agent`): a Strands `Agent` with no tools. Called only after a hash change.
- **Action Agent** (`action_agent`): a Strands `Agent` with no tools. Called after analysis when the service asks for an action.
- **Gmail reasoner** (`sentinel_reasoner`): a separate Strands `Agent` with `search_emails` and `read_email`. This is not the website Analysis Agent.

Not the live website path:

- **Supervisor Agent** (`supervisor_agent`) is constructed in `create_supervisor_agent` with the three specialists exposed via `as_tool`. `run_supervisor` is **not called** anywhere else in the repository. `coordinate_changed_check` calls `assess_page_change` then `decide_action` directly and is used from `backend/tests/test_multi_agent.py`, not from `run_monitor_check`.
- `build_agent_trace` in `monitoring.py` still **inserts a trace row named `supervisor`**. That row is a summary string written by Python. It is not evidence that the supervisor model ran.

Deterministic pieces: HTTP fetch, HTML extraction, SHA-256, hash compare, cooldown, alert gate, human-in-the-loop blocks, SQLite, n8n schedule, Gmail history paging.

### Completion status

| Objective | Status |
| --- | --- |
| Website monitor CRUD and UI | Completed in code; UI not clicked in this audit |
| Hash change detection before the LLM | Completed and covered by unit tests that passed |
| Analysis and action on a hash change | Completed in code; live Groq call not run in this audit |
| Supervisor as the orchestrator of every check | **Not completed as a runtime path.** The agent exists; the scheduler bypasses it |
| 10-second n8n checks | Workflow file completed; container execution not verified |
| Gmail connect, store, assess, alert | Code and unit tests completed; OAuth, Pub/Sub delivery, and a live mailbox were not exercised |
| Gmail `users.watch` renewal | Function exists; it returns immediately when `GOOGLE_PUBSUB_TOPIC` is empty. That variable is unset in the current environment |
| Production deployment | Not completed |

---

## Part 2 — Repository and technology audit

### Layout (source, not generated trees)

- `backend/app/` — FastAPI application, agents, tools, services, SQLite store
- `backend/tests/` — pytest suite
- `frontend/src/` — React UI
- `n8n/` — workflow JSON and Docker Compose for n8n
- `demo/` — local HTML fixture and a small HTTP server
- `docs/GMAIL.md` — Gmail setup notes (documentation, not runtime evidence)
- `backend/requirements.txt`, `backend/.env.example`, `frontend/package.json`

Generated or local-only trees (`backend/.venv`, `backend/.pytest_cache`, `node_modules`) are not part of the design.

### Frontend

| Technology | Where | Why |
| --- | --- | --- |
| React 19 | `frontend/package.json`, `frontend/src/App.tsx` | UI |
| TypeScript 5.9 | `frontend/tsconfig.json`, `package.json` | Typed UI |
| Vite 7 | `frontend/vite.config.ts` | Dev server and production bundle script `tsc --noEmit && vite build` |
| Tailwind CSS 4 | `@tailwindcss/vite` | Styling |
| Framer Motion, lucide-react | `package.json` | Motion and icons |
| No React Router | `frontend/src/utils/views.ts` | Pathname is mapped to a view in `App.tsx` |

The UI talks to FastAPI with `fetch` in `frontend/src/api/client.ts`. Base URL is `VITE_API_BASE_URL` or `http://localhost:8000`. Cookies are sent (`credentials: "include"`).

### Backend

| Technology | Where | Why |
| --- | --- | --- |
| Python | `backend/app` | API and agents |
| FastAPI | `backend/app/main.py` | HTTP API and lifespan |
| Uvicorn | `requirements.txt` | ASGI server |
| Pydantic | `backend/app/models/schemas.py`, `backend/app/config.py` | Request/response models and settings |
| SQLite | `backend/app/storage/database.py` | Monitors, observations, alerts, Gmail state |

Entry point: `app.main:app`. Lifespan starts the Gmail mailbox sync thread (`start_mailbox_sync`).

### AI / agent stack

| Piece | Where | Why |
| --- | --- | --- |
| `strands-agents` | `requirements.txt`; `from strands import Agent, tool` | Agent runtime and tool wrapping |
| Groq via OpenAI-compatible client | `create_groq_model` in `backend/app/agent/sentinel_agent.py` | Hosted model |
| Model id | `Settings.groq_model`, default `openai/gpt-oss-20b` in `backend/app/config.py` and `backend/.env.example` | Passed into `OpenAIModel`. This audit does not print the live value. The setting is present. |
| Base URL | `GROQ_BASE_URL`, example `https://api.groq.com/openai/v1` | Groq’s OpenAI-compatible endpoint |
| Optional Ollama | `create_ollama_model` when `MODEL_PROVIDER=ollama` | Local fallback. `ollama_model` is unset in this environment, and the provider setting is present (the example default is `groq`). |

`create_model` chooses Groq unless `MODEL_PROVIDER` is `ollama`.

### Website fetch and hashing

| Library | Where | Why |
| --- | --- | --- |
| HTTPX | `backend/app/tools/web_monitor.py` | First fetch (`check_webpage`) |
| BeautifulSoup | `backend/app/tools/page_extract.py` | Readable text from HTML |
| Playwright | `backend/app/tools/browser_fetch.py`, tool `render_page` | Headless Chromium when the monitoring agent chooses it, or when HTTP text is below `MIN_READABLE_CHARS` (example default 80) inside `check_webpage` |
| `hashlib.sha256` | `hash_content` | Change detection on normalized text |

Normalization (`normalize_readable_text`) strips relative times, clocks, ISO datetimes, UUIDs, long hex strings, and tracking-query noise. It then hashes the remaining text. Equal normalized text is treated as unchanged even if a raw hash differed (`observation_texts_equivalent` in `backend/app/tools/content_diff.py`).

### Gmail, OAuth, Pub/Sub

| Piece | Where | Why |
| --- | --- | --- |
| Google OAuth | `backend/app/integrations/gmail_client.py` | Connect a mailbox |
| Scopes | `gmail.readonly` and `userinfo.email` (`READONLY_SCOPES`) | Read mail and show the connected address. The code does not request send scope. |
| Token encryption | Fernet in `backend/app/integrations/tokens.py` | `token_blob` in `gmail_connections` |
| History API | `gmail_client` + `process_history` in `gmail.py` | New messages since `last_history_id` |
| Pub/Sub push | `POST /api/webhooks/gmail` | Intended event entry. Verification token is checked when `GOOGLE_PUBSUB_VERIFICATION_TOKEN` is set. |
| Watch | `renew_watch` | Calls `users.watch` only if `GOOGLE_PUBSUB_TOPIC` is non-empty |
| Local poll | `start_mailbox_sync`, `SYNC_INTERVAL_SECONDS = 20` | Pulls history on localhost, where Google cannot push |

Spam and trash are skipped (`SKIP_LABELS` / `should_skip_message`).

### n8n

`n8n/docker-compose.yml` runs `n8nio/n8n` on port 5678 with `host.docker.internal`.  
`n8n/sentinel-scheduled-checks.json` is the workflow “Sentinel scheduled checks”:

1. Schedule Trigger every 10 seconds.
2. `GET http://host.docker.internal:8000/api/monitors`
3. Code node keeps `enabled === true` and `kind !== 'gmail'`
4. `POST http://host.docker.internal:8000/api/monitors/{{id}}/check` with timeout 180000 ms and `continueOnFail`

Whether that container is running was **not** checked in this audit.

### Other services

| Service | Status in this environment |
| --- | --- |
| WhatsApp Cloud API | Code present. Access token and phone number id are **unset**. `notify_alert` falls back to a mock notification. |
| ngrok / public tunnel | Not an application dependency in code. `GMAIL_WEBHOOK_URL` is unset, so no tunnel URL is configured. |

### Testing

pytest (`backend/pytest.ini`). Markers:

- `integration` — live Groq
- `browser` — Playwright
- `network` — live public HTTP

This audit ran only tests that are not marked `network`, `browser`, or `integration`.

### Environment variable names

Names and purposes only. Presence is for the backend settings object loaded in this workspace. Values are omitted.

| Name | Purpose | Present |
| --- | --- | --- |
| `GROQ_API_KEY` | Groq authentication | yes |
| `GROQ_MODEL` | Model id passed to Strands `OpenAIModel` | yes |
| `GROQ_BASE_URL` | OpenAI-compatible Groq base URL | yes |
| `MODEL_PROVIDER` | `groq` or `ollama` | yes |
| `OLLAMA_MODEL` | Local model id if provider is ollama | no |
| `OLLAMA_BASE_URL` | Ollama OpenAI-compatible URL | example default exists; not separately reported |
| `DATABASE_PATH` | SQLite file | yes |
| `REQUEST_TIMEOUT_SECONDS` | HTTP fetch timeout | configured via settings |
| `ENABLE_BROWSER_FALLBACK` | Allow Playwright fallback | yes (`true`) |
| `BROWSER_TIMEOUT_SECONDS` | Playwright timeout | settings |
| `MIN_READABLE_CHARS` | Threshold before HTTP is treated as an empty JS shell | settings |
| `MAX_READABLE_CHARS` | Clip length for stored/read text | settings |
| `WHATSAPP_ACCESS_TOKEN` | WhatsApp send | no |
| `WHATSAPP_PHONE_NUMBER_ID` | WhatsApp sender id | no |
| `WHATSAPP_RECIPIENT_PHONE` | Destination number | not confirmed set |
| `WHATSAPP_API_BASE_URL` | Graph API base | example default |
| `NOTIFICATION_CHANNEL` | Channel name; code still mocks if WhatsApp is incomplete | value `whatsapp` |
| `FRONTEND_URL` | OAuth return / links | yes |
| `PUBLIC_BASE_URL` | Public API base | yes |
| `CORS_ORIGINS` | Browser origins | yes |
| `SESSION_SECRET` | HMAC for the user cookie | yes |
| `GOOGLE_CLIENT_ID` | OAuth client | yes |
| `GOOGLE_CLIENT_SECRET` | OAuth secret | yes |
| `GOOGLE_REDIRECT_URI` | OAuth callback | yes |
| `GOOGLE_PUBSUB_TOPIC` | `users.watch` topic | **no** |
| `GOOGLE_PUBSUB_VERIFICATION_TOKEN` | Webhook query token | yes |
| `GOOGLE_TOKEN_ENCRYPTION_KEY` | Fernet key material (code hashes it) | yes, and it is not the source-code placeholder `sentinel-local-dev-key` |
| `GMAIL_WEBHOOK_URL` | Public push URL | **no** |
| `GMAIL_DEV_INGEST` | Enables `POST /api/integrations/gmail/dev/ingest` | `false` |

`backend/.env.example` documents these names. The live `.env` was not copied into this report.

### Dependency files

| File | Role |
| --- | --- |
| `backend/requirements.txt` | fastapi, uvicorn, pydantic, pydantic-settings, httpx, beautifulsoup4, playwright, strands-agents, cryptography, google API client libraries, pytest |
| `frontend/package.json` | React, Vite, Tailwind |
| `backend/pytest.ini` | Test paths and markers |
| `n8n/docker-compose.yml` | n8n container |
| `frontend/vite.config.ts` | Vite alias `@` → `src` |
| `frontend/tsconfig.json` | TypeScript project |

---

## Part 3 — Frontend audit

Routing is client-side. `viewFromPath` in `frontend/src/utils/views.ts` maps the pathname. `App.tsx` polls the API about every 4 seconds. Data is loaded from FastAPI. Dashboard metrics are derived from monitor and alert payloads, not from a hardcoded demo dataset in the page components.

### Route table

| Route | Purpose | Main UI | API | Status |
| --- | --- | --- | --- | --- |
| `/` | Dashboard counts and recent activity | `frontend/src/pages/Dashboard.tsx` | `GET /api/monitors`, `GET /api/alerts`, health | Implemented. Not clicked in this audit. |
| `/monitors` | Website monitor list, create, detail, pause, delete, check | `frontend/src/pages/Monitors.tsx`, create form, `MonitorLogs.tsx` | `GET/POST /api/monitors`, `PATCH`, `DELETE`, `POST .../check` | Implemented |
| `/gmail` | Connect Gmail, create Gmail monitors, list matches | `frontend/src/pages/GmailMonitors.tsx` | Gmail status/connect/disconnect and monitor CRUD with `kind=gmail` | Implemented |
| `/alerts` | Alert list, dismiss/read, notify | `frontend/src/pages/Alerts.tsx` | `GET /api/alerts`, `PATCH /api/alerts/{id}`, `POST .../notify` | Implemented |
| `/integrations` | Gmail connection card and notification channel status | `frontend/src/pages/Integrations.tsx` | `GET /api/integrations/gmail/status` | Implemented |

### Behavior notes

- **Loading / empty / error:** API client throws `ApiError` with the FastAPI `detail` string when the body has `message` or Pydantic `msg` entries (`frontend/src/api/client.ts`). Pages surface that error. Empty lists are rendered by the page components when the arrays are empty.
- **Validation:** URL and goal validation is enforced by the backend Pydantic models. The forms disable submit while a request is in flight.
- **Gmail matched mail:** Shown from monitor detail / Gmail page data returned by the API (`gmail_matches`), not from a static fixture.
- **Pending changes:** `last_change === "pending"` is labeled “Change found” in `frontend/src/utils/format.ts` and `MonitorLogs.tsx`. That label means “hash changed, judgment not finished,” not “alert created.”
- **Responsive / accessibility:** Tailwind layout classes exist. This audit did not run a browser viewport or screen-reader pass, so accessibility is **unverified**.
- **Typecheck:** `npx tsc --noEmit` in `frontend/` exited 0 on 10 October 2026. `vite build` was not run, so the production bundle was not emitted.

The UI reflects backend state returned by the API. It does not embed a fake monitor list.

---

## Part 4 — Backend and database audit

### Startup

`backend/app/main.py` builds the FastAPI app, CORS origins (including the local Vite origins), a JSON handler for unhandled exceptions (so browser CORS headers still appear on 500s), and a lifespan hook that starts Gmail mailbox sync.

### API table

| Method | Route | Purpose | Input | Output | File |
| --- | --- | --- | --- | --- | --- |
| GET | `/api/health` | Liveness | none | status JSON | `main.py` |
| GET | `/api/status` | Config flags without secrets | none | provider/feature flags | `main.py` |
| POST | `/api/monitors` | Create monitor | goal, url, optional name/kind | `MonitorRecord` | `main.py` |
| GET | `/api/monitors` | List every monitor | none | `MonitorListResponse` | `main.py` uses `list_monitors()` (all rows) |
| GET | `/api/monitors/{id}` | Detail, observations | path id | `MonitorDetailResponse` | `main.py` |
| PATCH | `/api/monitors/{id}` | Enable/disable or edit | partial body | `MonitorRecord` | `main.py` |
| DELETE | `/api/monitors/{id}` | Delete | path id | 204 | `main.py` |
| POST | `/api/monitors/{id}/check` | Run one check | path id | `MonitorCheckResponse` | `main.py` → `run_monitor_check` |
| GET | `/api/alerts` | List alerts | optional status | `AlertListResponse` | `main.py` |
| GET | `/api/alerts/{id}` | One alert | path id | `AlertRecord` | `main.py` |
| PATCH | `/api/alerts/{id}` | Update status (dismiss / read) | status | `AlertRecord` | `main.py` |
| POST | `/api/alerts/{id}/notify` | Send notification | path id | notification result | `notifications.py` |
| GET | `/api/integrations/gmail/connect` | Start OAuth | cookie user | redirect to Google | `routers/gmail.py` |
| GET | `/api/integrations/gmail/callback` | OAuth callback | code, state | redirect to frontend | `routers/gmail.py` |
| GET | `/api/integrations/gmail/status` | Connection status | cookie | status, email if connected | `gmail.py` |
| POST | `/api/integrations/gmail/disconnect` | Stop watch if possible, delete tokens | cookie | not connected | `disconnect_gmail` |
| POST | `/api/webhooks/gmail` | Pub/Sub push | Google body, optional token | processed count | `gmail.py` |
| POST | `/api/integrations/gmail/dev/ingest` | Manual ingest | disabled unless `GMAIL_DEV_INGEST` | — | `routers/gmail.py` |

Validation errors are FastAPI/Pydantic 422 responses. Missing monitors are 404. Tool failures (`WebpageToolError`) on create or check become HTTP errors with a structured `detail`. Analysis failures that are not rate limits raise `MonitoringCheckError` with code `analysis_error`.

### Tables

Defined in `MonitorStore.initialize` and `_ensure_*` in `backend/app/storage/database.py`. There is no Alembic migration chain. New columns are added with `ALTER TABLE` when missing.

| Table | Role | Important fields |
| --- | --- | --- |
| `monitors` | Website and Gmail goals | `task_id` (API `id`), `user_id`, `kind` (`website` or `gmail`), `name`, `goal`, `url`, `enabled`, `fetch_method`, `last_change`, `last_changed_at`, snapshot text/hash |
| `observations` | One row per check that was recorded | monitor id, content hash, change status, meaningful flag, summary |
| `alerts` | User-visible alerts | monitor id, content hash, status, source, notification fields. Unique `(monitor_id, content_hash)` |
| `action_history` | Action-agent decision log | action type, human-loop state, alert id |
| `gmail_connections` | One row per cookie user | `google_email`, `token_blob`, `last_history_id`, `watch_expiration`, `status` |
| `gmail_oauth_states` | CSRF `state` for OAuth | state, user id |
| `gmail_processed_messages` | Duplicate protection | `(user_id, message_id)` |
| `gmail_matches` | Emails judged relevant | monitor id, message id, subject, snippet |

### Identity, auth, tokens

- `identity.py` issues an HMAC-signed `sentinel_user` cookie. If the cookie is missing, a new UUID is created. There is no password and no Google login for the Sentinel UI itself.
- `GET /api/monitors` and `GET /api/alerts` do not filter by that cookie. Any caller who can reach the API can list every monitor and alert.
- `list_monitors_for_user` exists and is used when selecting Gmail goals. It also returns rows with an empty `user_id` when the caller owns none.
- Gmail tokens: JSON encrypted with Fernet. The key is SHA-256 of `GOOGLE_TOKEN_ENCRYPTION_KEY`. Disconnect deletes the connection row and processed-message rows for that user (`delete_gmail_connection`).

### Duplicate protection

- Alerts: unique `(monitor_id, content_hash)`.
- Gmail: `gmail_processed_messages`. `process_email` returns `no_monitor` and does **not** mark the message processed when the user has no enabled Gmail monitor.
- Website rate limit: `_analysis_waiting` suppresses another pending log only when the cooldown is active **and** the waited hash equals the current hash (`monitoring.py`). A new hash is judged immediately.

### Logging and failures

Loggers `sentinel.website_monitor` and the Gmail service log check start, hash comparison, and rate-limit warnings. Unhandled exceptions become JSON via the handler in `main.py`.

### Backup

SQLite is a single file. There is no backup job in the repository. A full disk previously surfaced as `sqlite3.OperationalError: database or disk is full` in an earlier run; this audit did not re-check free space or write to the database.

---

## Part 5 — Agentic AI architecture

### Model configuration

`create_groq_model` builds a Strands `OpenAIModel` with:

- `model_id` = `settings.groq_model` (default in code and `.env.example`: `openai/gpt-oss-20b`)
- `base_url` = `settings.groq_base_url`
- API key from `GROQ_API_KEY`

The live model id was not printed. Do not write a different model name into the report unless you read it from your own configuration screen.

### Agent inventory

| Code name | Kind | Tools | Invoked on the scheduled website check? | Output |
| --- | --- | --- | --- | --- |
| `supervisor_agent` | Strands `Agent` | `monitoring_agent`, `analysis_agent`, `action_agent` as tools | **No.** `run_supervisor` has no production caller | `SupervisorResult` when `run_supervisor` or `coordinate_changed_check` is used |
| `monitoring_agent` | Strands `Agent` | `check_webpage`, `render_page` | Only when `fetch_method` is not already `http` or `browser` | Tool payload parsed into a page observation |
| `analysis_agent` | Strands `Agent` | none | Yes, after a non-equivalent hash change | `MeaningfulChangeAssessment` (`meaningful_change`, `action_required`, reason) |
| `action_agent` | Strands `Agent` | none | Yes, after analysis | `ActionDecision` (`ignore`, `create_alert`, `notify_user`, `request_approval`) |
| `sentinel_reasoner` | Strands `Agent` in `gmail.py` | `search_emails`, `read_email` | Gmail path only | `GmailRelevanceAssessment` |

`create_sentinel_agent` is an alias of `create_monitoring_agent`.

### How each website role behaves

**Supervisor.** Defined in `create_supervisor_agent` (`backend/app/agent/supervisor.py`) with `SUPERVISOR_PROMPT`. `coordinate_changed_check` does not call the supervisor model. It calls analysis, then action, and returns a `SupervisorResult`. The check service does not call `coordinate_changed_check`. The UI “supervisor” line in the trace is written by `build_agent_trace`.

**Monitoring.** `SYSTEM_PROMPT` tells the agent to call `check_webpage` first and `render_page` if HTTP text does not contain the information the goal needs. It must not decide the goal. After one successful observation, `run_monitor_check` stores `fetch_method` and later checks call that tool directly, with no model. If tool choice hits a Groq rate limit, the service falls back to `check_webpage`.

**Analysis.** `assess_page_change` sends the goal, both hashes, a factual diff from `describe_observation_change`, and excerpts. The prompt (`ANALYSIS_PROMPT`) says `meaningful_change` is true only when the change is the event the user asked for. A hash change alone is not the goal. No tools. On a rate-limit exception, the snapshot is kept and `last_change` becomes `pending` for 180 seconds for that hash. Other analysis exceptions become `analysis_error` and do not invent a boolean.

**Action.** `decide_action` (`backend/app/agent/action_agent.py`) is instructed to `ignore` when the booleans are false or the written reason says the event is not the requested one. `apply_human_loop_safety` in `backend/app/agent/human_loop.py` blocks CAPTCHA, OTP, login, and paywall flows deterministically. The alert gate then requires `change_status == changed`, both booleans true, action type not `ignore`, and action type in `create_alert` / `notify_user` / `request_approval`. If the model returns an alerting action with `human_loop_state=no_action`, the gate rewrites that state to `notification` (or `approval_required` for `request_approval`) instead of dropping the alert.

### Gmail reasoner

`assess_email` builds a prompt that includes the user’s Gmail goals and the message subject/body, and it labels the body as untrusted data. The agent may call `search_emails` and `read_email`. The result picks a monitor id only if that id is in the user’s enabled Gmail goals (`_monitor_id_for_assessment`). This is a separate agent from `analysis_agent`.

### Natural-language goals

The goal is stored as text on the monitor and is sent to the analysis prompt (website) or the Gmail reasoner (mail). `extract_goal_match` in `content_diff.py` pulls quoted or named literals into the log as evidence. Those literals are not a verdict. Tests such as `test_keyword_wording_does_not_override_a_negative_analysis` passed: a negative assessment is not flipped because the goal contains a word like “Sanjana.”

### Prompt injection

Verified protections:

- Gmail prompt tells the model the message content is untrusted.
- Human-in-the-loop rules refuse to solve CAPTCHA/OTP or pass a login wall, in Python, not only in a prompt.
- Page and email text are data arguments to the model. They are not executed.

Not verified as a control:

- There is no allow-list or instruction-stripping filter on webpage text before `assess_page_change`. A page can still contain text that tries to influence the model. The alert still has to pass the boolean gate, but the booleans themselves come from the model.

### Distinction

| Layer | Examples |
| --- | --- |
| AI agent | `monitoring_agent`, `analysis_agent`, `action_agent`, `sentinel_reasoner`, and the unused-at-runtime `supervisor_agent` |
| Deterministic logic | hash, normalize, alert gate, duplicate index, rate-limit cooldown, HITL block, spam/trash skip |
| External integration | Groq HTTP API, Google OAuth, Gmail API, optional Pub/Sub, optional WhatsApp, n8n |
| Tool | `check_webpage`, `render_page`, `search_emails`, `read_email` |
| Scheduler | n8n workflow (websites); daemon thread every 20 seconds (Gmail history) |

---

## Part 6 — Web monitoring execution flow

### Sequence

1. User submits a goal and URL in `/monitors`. `POST /api/monitors` validates the body and `MonitorStore.create_monitor` stores `kind=website`, the goal, and the URL. The response sets the user cookie.
2. n8n, if the imported workflow is active, every 10 seconds `GET /api/monitors`, drops disabled rows and `kind === 'gmail'`, then `POST /api/monitors/{id}/check`.
3. `run_monitor_check` (`monitoring.py`) loads the monitor.
4. If `fetch_method` is `http` or `browser`, that tool is called with no model. Otherwise `run_sentinel` invokes `monitoring_agent`, which should call `check_webpage` or `render_page`.
5. `check_webpage` uses HTTPX. BeautifulSoup extracts text (`extract_readable_text`). If the text is shorter than `MIN_READABLE_CHARS` and browser fallback is enabled, Playwright renders the page (`render_page_with_playwright`). `render_page` is Playwright only. The browser does not click or scroll.
6. Text is normalized and hashed with SHA-256 (`hash_content`).
7. The first successful observation is the baseline. `change_status` is not `changed`. No analysis call.
8. Later, the stored hash is compared with the new hash. If normalized texts are equivalent, the check is unchanged.
9. If they differ, `describe_observation_change` builds a factual diff (not a goal verdict) and `assess_page_change` calls `analysis_agent`.
10. `decide_action` calls `action_agent`.
11. `_should_create_alert` either inserts an alert (and action history) or records the observation without an alert.
12. Failures: timeouts and HTTP errors become tool errors on the check response. A Groq 429 during analysis sets `last_change=pending`, does not replace the snapshot, and waits 180 seconds for the same hash. A non-rate-limit analysis exception is `analysis_error`.

### Why the hash is not semantic

`hash_content` is SHA-256 of normalized UTF-8 text. The same normalized string always yields the same digest. A different string yields a different digest. The function does not know what the user cares about. Relevance starts only at `assess_page_change`.

### Examples (behavior the code is written to produce)

Irrelevant change: the visible text changes from “12 likes” to “13 likes” on the same item. The hash changes, so analysis runs. If the assessment returns `meaningful_change=false`, `_should_create_alert` does not create an alert. Unit test `test_unrelated_counter_does_not_alert` passed.

Relevant change: the text changes to the event named in the goal (for example an interview notice that includes the name in the goal) and the assessment returns both booleans true with an action of `create_alert`. The gate inserts one alert for that hash. A second check with the same hash does not insert another alert.

These examples are code-path behavior. This audit did not fetch a live page.

### Files and functions

- `frontend/src/pages/Monitors.tsx`, `frontend/src/api/monitors.ts`
- `backend/app/main.py` `create_monitor`, `check_monitor`
- `backend/app/services/monitoring.py` `run_monitor_check`, `_should_create_alert`, `_analysis_waiting`
- `backend/app/tools/web_monitor.py` `check_webpage`, `render_webpage`
- `backend/app/tools/page_extract.py` `extract_readable_text`, `normalize_readable_text`, `hash_content`
- `backend/app/tools/browser_fetch.py` `render_page_with_playwright`
- `backend/app/agent/sentinel_agent.py` `assess_page_change`, `create_monitoring_agent`
- `backend/app/agent/action_agent.py` `decide_action`
- `n8n/sentinel-scheduled-checks.json`

JavaScript-rendered sites are supported only when Playwright actually returns readable text. This audit did not prove that for YouTube, Instagram, X, or Twitch. There is no platform-specific parser in `backend/app`.

### Sequence diagram

```mermaid
sequenceDiagram
    participant UI as React /monitors
    participant API as FastAPI
    participant DB as SQLite
    participant N8N as n8n every 10s
    participant Mon as monitoring_agent
    participant HTTP as HTTPX plus BeautifulSoup
    participant BR as Playwright
    participant An as analysis_agent
    participant Act as action_agent

    UI->>API: POST /api/monitors
    API->>DB: insert monitor
    N8N->>API: GET /api/monitors
    N8N->>API: POST /api/monitors/{id}/check
    alt fetch_method already stored
        API->>HTTP: check_webpage or render_page
    else first check
        API->>Mon: run_sentinel
        Mon->>HTTP: check_webpage
        opt HTTP text too short or agent chooses render
            Mon->>BR: render_page
        end
    end
    API->>API: SHA-256 of normalized text
    alt hash unchanged
        API->>DB: observation unchanged
    else hash changed
        API->>An: assess_page_change
        API->>Act: decide_action
        alt gate passes
            API->>DB: alert plus observation
        else
            API->>DB: observation only
        end
    end
    UI->>API: poll every 4s
```

### Flow diagram

```mermaid
flowchart TD
    A[Create website monitor] --> B[n8n or Check now]
    B --> C{Stored fetch method?}
    C -->|http or browser| D[Call that tool]
    C -->|none| E[monitoring_agent]
    E --> D
    D --> F[Normalize and SHA-256]
    F --> G{Hash changed and text not equivalent?}
    G -->|no| H[Baseline or unchanged]
    G -->|yes| I[analysis_agent]
    I --> J[action_agent]
    J --> K{meaningful and action_required and alerting action?}
    K -->|yes| L[Insert alert]
    K -->|no| M[Log observation without alert]
```

---

## Part 7 — Gmail monitoring execution flow

### Why it is not polled every 10 seconds

n8n explicitly skips `kind === 'gmail'`. Gmail is meant to react to mailbox history, not to re-download the inbox on the website timer.

On a machine Google cannot call, the process also runs `start_mailbox_sync`, which wakes every 20 seconds and calls the History API. That is a local pull. It is not the 10-second website scheduler. Push via Pub/Sub is implemented as `POST /api/webhooks/gmail`, but this environment has `GOOGLE_PUBSUB_TOPIC` and `GMAIL_WEBHOOK_URL` unset, so watch registration is a no-op and push delivery was not verified.

### Sequence

1. User opens Integrations or Gmail and hits connect. `GET /api/integrations/gmail/connect` stores an OAuth `state` and redirects to Google. Scopes are `gmail.readonly` and `userinfo.email`.
2. Callback exchanges the code, encrypts the token JSON, and upserts `gmail_connections` for the cookie user.
3. `renew_watch` runs only when `GOOGLE_PUBSUB_TOPIC` is set. In this environment it returns immediately. Status can still be “connected” without an active watch.
4. The mailbox thread every 20 seconds loads the connection, refreshes the access token if needed, and calls `process_history`.
5. If a push ever arrives, the webhook checks the verification token when one is configured, decodes the Pub/Sub body, and calls the same history processor.
6. History lists added messages. Spam and trash are skipped. Message bodies are parsed (HTML via BeautifulSoup).
7. If the user has no enabled Gmail monitor, `process_email` returns `no_monitor` and does not mark the message processed or advance history past that failure mode.
8. Otherwise `assess_email` runs `sentinel_reasoner`. If the assessment names one of the user’s Gmail monitors and says the message matches, a `gmail_matches` row and an alert are stored. The message id is recorded in `gmail_processed_messages`.
9. The Gmail page reads those rows from the API.
10. Disconnect calls `stop_watch` inside a try block (failure is logged, not fatal) and deletes the connection and processed-message rows.

Watch expiration renewal is the same `renew_watch` function. It does nothing without a topic. This audit did not observe a live watch expiration or a successful re-registration.

### Verified vs unverified

| Item | Evidence |
| --- | --- |
| OAuth URL, scopes, callback, encrypted storage | Code in `gmail_client.py`, `tokens.py`, `gmail.py` |
| History processing, spam/trash skip, duplicate table, `no_monitor` | Code and unit tests that passed |
| 20-second local sync thread | `SYNC_INTERVAL_SECONDS` and lifespan startup |
| Webhook route and token check | Code. No live push was sent |
| `users.watch` / renewal | Code path exists and is disabled when the topic is empty. Topic is empty here |
| Production OAuth verification, test users, ngrok | Not verified |
| A real inbox message creating an alert during this audit | Not run |

### Files

- `backend/app/routers/gmail.py`
- `backend/app/services/gmail.py` — `assess_email`, `process_email`, `process_history`, `renew_watch`, `start_mailbox_sync`, `disconnect_gmail`
- `backend/app/integrations/gmail_client.py`
- `backend/app/integrations/tokens.py`
- `frontend/src/pages/GmailMonitors.tsx`, `frontend/src/api/gmail.ts`
- `docs/GMAIL.md` (setup notes only)

### Sequence diagram

```mermaid
sequenceDiagram
    participant UI as React /gmail
    participant API as FastAPI
    participant G as Google OAuth and Gmail API
    participant DB as SQLite
    participant R as sentinel_reasoner
    participant PS as Pub/Sub push

    UI->>API: GET /api/integrations/gmail/connect
    API->>G: OAuth consent
    G->>API: callback with code
    API->>DB: encrypted token_blob
    Note over API,G: renew_watch returns immediately if GOOGLE_PUBSUB_TOPIC is empty
    loop every 20 seconds
        API->>G: history.list and messages.get
        G-->>API: new messages
    end
    PS-->>API: POST /api/webhooks/gmail
    Note over PS,API: push is implemented but not configured in this environment
    API->>API: skip spam and trash
    alt no enabled Gmail monitor
        API-->>API: no_monitor, message stays unprocessed
    else goals exist
        API->>R: assess_email
        alt match
            API->>DB: gmail_matches and alert
        end
        API->>DB: gmail_processed_messages
    end
```

### Architecture diagram

```mermaid
flowchart LR
    subgraph local [Local process]
        UI[React Gmail page]
        API[FastAPI gmail router]
        SYNC[Mailbox thread 20s]
        REASON[sentinel_reasoner]
        DB[(SQLite)]
    end
    UI --> API
    API --> DB
    SYNC --> API
    API --> REASON
    API --> GmailAPI[Gmail API]
    Webhook[POST /api/webhooks/gmail] --> API
    Topic[GOOGLE_PUBSUB_TOPIC] -.-> API
```

---

## Part 8 — Reasoning and design justification

The following “why” points are split into rationale (why the design is shaped this way) and verified behavior (what the code does).

**Natural-language goals.** Rationale: users describe an event (“interview for this name”) instead of a CSS selector. Verified: the goal string is stored and passed into `assess_page_change` / `assess_email`. Keyword code does not override a negative assessment (unit test passed).

**Hash before the LLM.** Rationale: most 10-second checks are identical, and a model call on every tick spends quota and can rate-limit the judgment that matters. Verified: `run_monitor_check` calls analysis only when the hash changes and the normalized texts are not equivalent. Unchanged checks do not call `analysis_agent`.

**LLM not required for every unchanged check.** Verified for analysis and action. The monitoring model is also skipped once `fetch_method` is stored. The first check, or a check with no stored method, still calls `monitoring_agent` unless a rate limit forces the HTTP tool.

**Event-driven Gmail.** Rationale: mail arrives as discrete messages; polling the website workflow would re-read the mailbox on a 10-second timer. Verified: n8n filters Gmail out. Verified local substitute: a 20-second history pull, because push is not configured.

**n8n for website scheduling.** Rationale: keep the timer outside the API process so the demo can show a workflow tool. Verified: the workflow JSON is the only 10-second scheduler in the repo. The API does not start its own 10-second website loop. If n8n is stopped, only “Check now” runs website checks.

**Separate responsibilities.** Rationale: observation, relevance, and alerting fail differently. Verified split: tools and hash in Python; relevance in `analysis_agent`; alert type in `action_agent`; the final insert in `_should_create_alert`. The supervisor model is not in that chain.

**Benefits.** Unchanged pages do not consume an analysis call. Duplicate alerts for the same hash are rejected by the database. Gmail messages are not marked processed when no goal exists, so a later monitor can still see them. HITL blocks do not depend on the model obeying a prompt.

**Limitations.** The analysis booleans can still be wrong; the action prompt can ignore a contradictory reason, but that is still model text. Playwright is best-effort and was not live-tested here. `GET /api/monitors` is global. Groq free-tier throttling turns a real change into `pending` (“Change found”) until the cooldown ends. Readable text includes surrounding page chrome, not only the “main” article (Pastebin comment chrome is a known example of that extractor behavior).

**Deterministic vs model.**

| Decision | Owner |
| --- | --- |
| Page fetched, hash, equivalent text, duplicate alert, cooldown, HITL block, spam/trash | Python |
| Whether a hash change matches the goal | `analysis_agent` |
| Action type | `action_agent` |
| Whether an email matches a Gmail goal | `sentinel_reasoner` |
| Which tool on the first website check | `monitoring_agent`, unless rate-limited |

**Failures.**

| Failure | Behavior in code |
| --- | --- |
| Groq rate limit during tool choice | HTTP fetch fallback, check continues |
| Groq rate limit during analysis | Snapshot kept, `pending`, retry after 180 seconds for that hash |
| Other analysis exception | `analysis_error`, no invented alert |
| Action exception | `_fallback_alert_action` only if both assessment booleans are already true |
| Page timeout / HTTP error | Tool error on that check, previous snapshot kept |
| Gmail API error | Logged; history id is not advanced when assessment fails |
| SQLite full / locked | The check or write fails; no special retry queue |
| n8n down | No automatic website checks |
| WhatsApp unset | Mock notification on the notify endpoint |

---

## Part 9 — Testing and validation

### Command

```text
cd backend
.\.venv\Scripts\python.exe -m pytest -q --tb=line -m "not network and not browser and not integration"
```

**Result:** 237 passed, 3 failed, 4 deselected, about 26.7 seconds. Pytest process status: failed (because of the 3 failures).

Frontend:

```text
cd frontend
npx tsc --noEmit --pretty false
```

**Result:** exit 0. `vite build` was not run.

Not run, and therefore not marked PASS:

- `@pytest.mark.network` live site fetches
- `@pytest.mark.browser` Playwright
- `@pytest.mark.integration` live Groq (`test_sentinel_agent_integration.py` and any sibling marked integration)
- n8n container, OAuth consent, Pub/Sub push, sending mail

### Failures (actual)

| Test | Actual result |
| --- | --- |
| `tests/test_demo_source.py::test_demo_pages_are_distinct_and_not_empty` | Failed. The test expects `September 30, 2026` in `page_html("changed")`. Both `demo/pages/initial.html` and `demo/pages/changed.html` contain `Application deadline: September 20, 2026`. `demo/README.md` still says `/change` is 30 September. |
| `tests/test_demo_source.py::test_demo_http_server_serves_and_switches` | Failed for the same date mismatch when the local demo server served the changed page. |
| `tests/test_goal_grounding.py::test_model_failure_does_not_invent_a_goal_decision` | Failed. The test raises `RuntimeError("rate limit")` and expects `analysis_error`. `_is_model_rate_limit` treats the text `rate limit` as throttling, so the service records a pending judgment instead of raising. No alert was the intended safety property; the exception type no longer matches the test. |

### Test-case table

Automated rows use this pytest run. Manual and external rows were not executed.

| ID | Component | Scenario | Expected | Actual | Status | Method |
| --- | --- | --- | --- | --- | --- | --- |
| T-FE-01 | Frontend types | `tsc --noEmit` | No type errors | Exit 0 | PASS | `npx tsc --noEmit` |
| T-FE-02 | Frontend bundle | `vite build` | Production bundle | Not run | NOT TESTED | Audit avoided writing `dist` |
| T-FE-03 | Routes in a browser | Click dashboard, monitors, Gmail, alerts | Pages load and call the API | Not run | NOT TESTED | No browser pass |
| T-BE-01 | Backend unit suite | All tests except network, browser, integration | Pass | 237 passed, 3 failed, 4 deselected | FAIL | pytest |
| T-HASH-01 | Hash and normalize | Equivalent text, counter-only change | Hash detects text change; negative analysis does not alert | Covered by passing tests in `test_content_diff.py`, `test_goal_grounding.py`, `test_alerts.py` | PASS | pytest |
| T-ALERT-01 | Alert gate | `action_required` false | No alert | Passing test `test_action_required_false_does_not_create_an_alert` | PASS | pytest |
| T-ALERT-02 | Alert gate | `create_alert` with `no_action` state | Alert stored; state coerced | Passing test `test_create_alert_with_no_action_state_still_alerts` | PASS | pytest |
| T-RATE-01 | Rate limit | Same hash during cooldown | Does not call analysis again or add a second pending row | Passing tests in `test_monitoring.py` | PASS | pytest |
| T-RATE-02 | Model failure wording | `RuntimeError("rate limit")` | Test expects `analysis_error` | Pending path taken | FAIL | `test_model_failure_does_not_invent_a_goal_decision` |
| T-GMAIL-01 | Gmail unit | No Gmail monitor | `no_monitor`, message not marked processed | Passing `test_gmail_monitors.py` | PASS | pytest |
| T-GMAIL-02 | OAuth live | Consent screen and token exchange | Connected status | Not run | NOT TESTED | Would use real Google credentials |
| T-GMAIL-03 | Pub/Sub | Push to webhook | History processed | Not configured (`GOOGLE_PUBSUB_TOPIC` empty) | BLOCKED | Environment |
| T-DEMO-01 | Demo HTML | Changed page contains 30 September 2026 | Distinct from initial | Both pages say 20 September 2026 | FAIL | `test_demo_source.py` |
| T-N8N-01 | Workflow file | 10s schedule, skip Gmail, POST check | JSON matches that design | Inspected | PASS as static review | File read, container not executed |
| T-N8N-02 | Workflow runtime | Checks fire every 10 seconds | Monitors update | Not run | NOT TESTED | Docker not queried |
| T-NET-01 | Live websites | Public URL fetch | Page text and hash | Deselected | NOT TESTED | `-m "not network"` |
| T-BR-01 | Playwright | Chromium render | Readable text | Deselected | NOT TESTED | `-m "not browser"` |
| T-LLM-01 | Live Groq | Real analysis JSON | Structured assessment | Deselected | NOT TESTED | `-m "not integration"` |
| T-CRUD-01 | Monitor CRUD | Create, list, patch, delete | Persistence rules | Passing API tests under `backend/tests` (suite included these; they are part of the 237) | PASS | pytest, temporary databases |
| T-REG-01 | Website after Gmail | Website checks still hash and alert | No Gmail-only regression in unit tests | Website tests passed inside the same pytest run | PASS | pytest |

Cross-component live flow (browser → API → n8n → Groq → Gmail) was not executed. Do not describe it as a passed integration test.

---

## Part 10 — System design diagrams

### 1. Overall architecture

```mermaid
flowchart TB
    User[Browser]
    UI[React Vite :5173]
    API[FastAPI :8000]
    Agents[Strands agents]
    Groq[Groq OpenAI-compatible API]
    DB[(SQLite sentinel.db)]
    N8N[n8n :5678]
    Gmail[Gmail API]
    PS[Pub/Sub optional]

    User --> UI
    UI -->|fetch credentials include| API
    N8N -->|GET /api/monitors and POST check every 10s| API
    API --> Agents
    Agents --> Groq
    API --> DB
    API --> Gmail
    PS -.->|webhook not configured here| API
```

### 2. Frontend / backend

```mermaid
flowchart LR
    subgraph fe [frontend/src]
        App[App.tsx viewFromPath]
        Pages[Dashboard Monitors GmailMonitors Alerts Integrations]
        Client[api/client.ts]
    end
    subgraph be [backend/app]
        Main[main.py]
        Svc[services/monitoring.py and gmail.py]
        Store[storage/database.py]
    end
    App --> Pages
    Pages --> Client
    Client --> Main
    Main --> Svc
    Svc --> Store
```

### 3. Web monitoring sequence

See the sequence diagram in Part 6. It is the diagram to reuse. Components are the React page, FastAPI, SQLite, n8n, `monitoring_agent`, HTTPX/BeautifulSoup, Playwright, `analysis_agent`, and `action_agent`.

### 4. Gmail sequence

See the sequence diagram in Part 7. The local 20-second history pull is part of the running design. Pub/Sub is optional and currently unwired.

### 5. Multi-agent decision flow (actual website check)

```mermaid
flowchart TD
    Start[POST /api/monitors/id/check] --> Fetch{fetch_method stored?}
    Fetch -->|yes| Tool[check_webpage or render_page]
    Fetch -->|no| MA[monitoring_agent]
    MA --> Tool
    Tool --> Hash{SHA-256 changed?}
    Hash -->|no| Unchanged[Save unchanged observation]
    Hash -->|yes| AN[analysis_agent]
    AN --> AC[action_agent]
    AC --> Gate[_should_create_alert]
    Gate -->|pass| Alert[alerts row]
    Gate -->|fail| Obs[observation only]
    Sup[supervisor_agent / run_supervisor] -.->|defined, not called| Start
```

### 6. Storage

```mermaid
erDiagram
    MONITORS ||--o{ OBSERVATIONS : has
    MONITORS ||--o{ ALERTS : has
    MONITORS ||--o{ ACTION_HISTORY : has
    MONITORS ||--o{ GMAIL_MATCHES : has
    GMAIL_CONNECTIONS ||--o{ GMAIL_PROCESSED_MESSAGES : user
    MONITORS {
        string task_id PK
        string user_id
        string kind
        string goal
        string url
        string fetch_method
        string content_hash
    }
    ALERTS {
        string id PK
        string monitor_id
        string content_hash
        string status
        string source
    }
    GMAIL_CONNECTIONS {
        string user_id PK
        string google_email
        string token_blob
        string last_history_id
        string watch_expiration
    }
```

---

## Part 11 — Limitations, risks, and deployment readiness

### Runtime assumptions

- Backend on port 8000 and frontend on port 5173, with CORS allowing those origins.
- SQLite file on local disk. No replica.
- Groq quota available whenever a hash changes or a new email is assessed.
- n8n in Docker, reaching the API as `host.docker.internal:8000`.
- Playwright Chromium installed if a page needs `render_page`. This audit did not launch Chromium.

### Localhost and tunnels

Website scheduling does not need a public URL. Gmail push does. `GMAIL_WEBHOOK_URL` is unset, so a tunnel is not part of the current configuration. The 20-second history pull is what can run locally without one.

### External services required for a full demo

| Service | Required for |
| --- | --- |
| Groq | Analysis, action, first-check tool choice, Gmail reasoner |
| Google OAuth client | Gmail connect. Client id, secret, and redirect URI are set |
| Gmail API | Reading mail |
| Pub/Sub topic and push subscription | Watch-based push. Topic is **not** set |
| n8n | Automatic 10-second website checks |
| WhatsApp | Real mobile notifications. Tokens are **not** set |

### OAuth and production

The code requests readonly Gmail scopes. Google’s production verification, branded consent, and test-user restrictions are Google Cloud settings. They are not implemented in this repository and were not verified. A local demo can work with a test user; that is not production approval.

### Security and privacy

- Cookie identity is not authentication. The list endpoints are not scoped to the cookie.
- Gmail tokens are encrypted at rest. The encryption key must stay out of the report and out of git. The code default `sentinel-local-dev-key` is not production-safe; this environment is not using that default.
- Page text and email bodies are sent to Groq when a judgment runs. That is a data-sharing consequence of the design.
- `GMAIL_DEV_INGEST` is false, so the local ingest route is off.
- Webhook verification runs only when the verification token setting is non-empty. It is set here. Push is still unused because the topic and webhook URL are empty.

### Database and deployment

SQLite plus in-memory cooldown dictionaries (`_analysis_wait_until`) do not survive multiple API processes. A second Uvicorn worker would not share the cooldown. There is no migration tool beyond `CREATE TABLE IF NOT EXISTS` and `ALTER TABLE`. There is no backup script.

### Incomplete functionality

- Supervisor model is not on the check path.
- Demo changed page is not distinct from the initial page (both deadlines are 20 September 2026), so the local “before/after” fixture is currently broken. Tests fail.
- `test_model_failure_does_not_invent_a_goal_decision` does not match the rate-limit deferral behavior.
- No YouTube/X/Instagram/Twitch connector. Generic fetch only.
- WhatsApp is a stub unless credentials are added.
- Watch renewal cannot succeed until a Pub/Sub topic is configured and a public HTTPS endpoint is registered.

### Production readiness

A successful local demonstration is not production readiness. Before a reliable deployment the project would need authenticated users, per-user queries on every list route, a real database and backups, a process supervisor, a configured public Gmail webhook and topic, OAuth verification, secret management, Groq quota planning, and a fixed demo fixture if that fixture is part of the presentation. None of that was changed in this audit.

---

## Part 12 — Demonstration plan (5–8 minutes)

Use the running app as it is. Do not insert fake rows.

1. **Dashboard (`/`)** — Show counts coming from the API. Say the UI polls about every 4 seconds.
2. **Integrations (`/integrations`)** — Show Gmail status. If status is not connected, say OAuth is implemented and a live consent click is optional. Do not paste client secrets.
3. **Web monitors (`/monitors`)** — Open an existing website monitor or create one against a page you control (the demo server only if `changed.html` has been given a different deadline; today both HTML files show 20 September 2026, so a hash change will not appear).
   - Explain goal text versus URL.
   - Point at `fetch_method` after the first check: later checks reuse that tool.
4. **Irrelevant event** — Change something the goal does not ask for (a counter or an unrelated sentence). Show the log line for a hash change and the absence of a new alert when analysis says the goal was not met. If Groq is rate-limited, the status stays “Change found” / pending and you should say judgment did not finish.
5. **Relevant event** — Change the page to the event in the goal. Show the observation and the new alert on `/alerts`.
6. **Gmail (`/gmail`)** — Show the connected address if one exists, the Gmail monitor goal, and a matched email row if `gmail_matches` already has one. If no new mail arrives, do not send a test message unless you intend to. Explain the 20-second history pull and that Pub/Sub is not configured.
7. **Agent responsibilities** — Say monitoring observes, analysis decides relevance, action chooses alert vs ignore, and the Python gate plus the hash are not the model. Say the supervisor agent exists in `supervisor.py` but `run_monitor_check` does not call it.
8. **If asked for code** — `monitoring.py` `run_monitor_check` and `_should_create_alert`; `page_extract.py` `hash_content`; `sentinel_agent.py` agent factories; `gmail.py` `process_email`; `n8n/sentinel-scheduled-checks.json`.
9. **If Groq, n8n, or Gmail is down** — Show the last stored observation and alert already in SQLite, then show the unit-test command and the three known failures. Do not invent a live alert.

Safe recovery: leave monitors in place. Do not delete the Gmail connection during the talk. If a check spins, wait for the 20-second browser timeout or the 180-second analysis cooldown rather than killing the database.

---

## Part 13 — Academic project fact sheet

### Title

Sentinel — Autonomous Personal Digital Monitoring Agent

### Abstract

Sentinel is a local FastAPI and React application that monitors a public webpage on a timer and a Gmail mailbox from history. Webpage checks hash normalized text with SHA-256. An analysis model is called only when that hash changes, and an action model decides whether to create an alert. Gmail uses a separate model with mail tools. Scheduling for websites is an n8n workflow every 10 seconds. The supervisor agent is implemented as a Strands agent but is not invoked by the scheduled check path.

### Problem statement

Hash-only monitors alert on irrelevant edits. Sentinel records the change, then asks a model whether it is the event described in a natural-language goal, and suppresses the alert when it is not.

### Objectives and completion

| Objective | Status |
| --- | --- |
| Website monitors and hash detection | Done |
| LLM relevance and alert gate | Done in code and unit tests; live model not re-run in this audit |
| Four named agents as the runtime pipeline | Partial. Three specialists run. The supervisor does not run on the check path |
| Gmail OAuth, storage, assessment | Done in code and unit tests; live push unverified |
| 10-second automation | Workflow file done; process not verified |
| Academic demo fixture with two different deadlines | Not done. Both demo HTML files use 20 September 2026 |

### Functional requirements

Create and manage website and Gmail monitors; fetch and hash pages; baseline the first snapshot; analyze real text changes; create or suppress alerts; list alerts; connect Gmail readonly; skip spam and trash; avoid processing mail when no Gmail goal exists; show state in the UI.

### Non-functional requirements

Local SQLite; cookie identity without login; encrypted Gmail tokens; timeouts; duplicate alert suppression; CORS; structured JSON errors. Per-user isolation on list APIs is **not** met.

### Proposed solution (what exists)

n8n triggers `POST /api/monitors/{id}/check`. The service fetches with HTTPX and BeautifulSoup, or Playwright when needed, hashes normalized text, and on change calls `analysis_agent` then `action_agent`. Gmail history is pulled every 20 seconds and assessed by `sentinel_reasoner`.

### Technology stack

React 19, TypeScript, Vite 7, Tailwind 4, FastAPI, Uvicorn, Pydantic, SQLite, HTTPX, BeautifulSoup, Playwright, Strands Agents, Groq (`openai/gpt-oss-20b` default), Google OAuth and Gmail API, optional Pub/Sub, n8n, optional WhatsApp.

### Agents

| Agent | Responsibility |
| --- | --- |
| `monitoring_agent` | Choose `check_webpage` or `render_page` on the first check |
| `analysis_agent` | `meaningful_change` and `action_required` |
| `action_agent` | `ignore` or an alerting action |
| `supervisor_agent` | Defined coordinator; not called by `run_monitor_check` |
| `sentinel_reasoner` | Gmail goal match |

### Tools and integrations

`check_webpage`, `render_page`, `search_emails`, `read_email`, n8n, Gmail API, Groq. WhatsApp and Pub/Sub are optional and not active in this environment.

### Database

SQLite tables `monitors`, `observations`, `alerts`, `action_history`, `gmail_connections`, `gmail_oauth_states`, `gmail_processed_messages`, `gmail_matches`.

### Workflow

Create monitor → n8n or manual check → fetch → normalize → SHA-256 → if changed, analysis → action → gate → alert or observation. Gmail: OAuth → history → reasoner → match and alert, or `no_monitor`.

### Key implementation details

- Model default `openai/gpt-oss-20b` via `GROQ_MODEL`.
- Alert requires both booleans, a non-ignore alerting action, and a real text change.
- `no_action` combined with `create_alert` is coerced to `notification` so the alert is kept.
- Rate limits defer judgment and keep the previous snapshot.
- Goal keywords do not override the model.

### Verified test results

237 unit tests passed. 3 failed (`test_demo_source.py` twice, `test_model_failure_does_not_invent_a_goal_decision`). 4 tests deselected (network, browser, integration). Frontend `tsc --noEmit` passed.

### Known limitations

No login; list APIs are global; supervisor is not on the hot path; Pub/Sub topic unset; webhook URL unset; WhatsApp unset; demo pages are not distinct; Playwright and live Groq were not run in this audit; JS-only sites depend on a successful browser render.

### Future scope (not implemented)

Do not present these as current features: per-user authentication, production OAuth verification, a working Pub/Sub watch, multi-worker rate-limit storage, platform-specific extractors, automatic WhatsApp, or a supervisor-led check loop.

### Conclusion

The repository implements a working local monitoring pipeline: deterministic change detection, specialist Strands agents for relevance and action, SQLite history, a React UI, an n8n website schedule, and a Gmail history pipeline with encrypted tokens. The supervisor is a real agent definition that the scheduler does not call. Gmail push and the 10-second timer were not observed running during this audit. The demo HTML fixture and one rate-limit unit test are currently failing.

### Claims that are fully verified

- FastAPI routes listed in Part 4 exist.
- SHA-256 hashing and normalization exist and are covered by passing tests.
- Analysis runs only after a hash change; a negative assessment does not create an alert.
- The alert gate’s `no_action` coercion is covered by a passing test.
- Four Strands agent factories exist with the names above.
- `run_supervisor` is not referenced outside its definition.
- n8n JSON schedules 10 seconds, skips Gmail, and POSTs the check route.
- Gmail scopes are readonly plus email; spam/trash are skipped; tokens are Fernet-encrypted.
- `renew_watch` returns immediately when the topic is empty, and the topic is empty in this environment.
- Mailbox sync interval is 20 seconds.
- Frontend typecheck passed.
- 237 unit tests passed and 3 named tests failed.

### Claims that need a manual check

- n8n container is active and checks complete within 10–180 seconds.
- A live Groq response parses into the assessment schema.
- Playwright renders a specific site the user cares about.
- Google consent completes for the configured redirect URI.
- An unread mail message produces a `gmail_matches` row after the 20-second sync.
- The UI layout at phone width.

### Claims that must not be stated as completed

- The supervisor model orchestrates every check.
- Pub/Sub delivery and watch renewal are operating.
- Production Google OAuth verification is done.
- WhatsApp notifications are sent.
- Every JavaScript site, or YouTube, Instagram, X, and Twitch specifically, is supported.
- The demo page currently changes from 20 September 2026 to 30 September 2026.
- The full pytest file, including network, browser, and integration tests, passed.
- Users are authenticated or monitors are isolated per browser.
- This audit re-ran a live end-to-end alert.

---

## Appendix A — Pre-submission reconciliation (10 October 2026, later the same day)

Read-only. No application code, `.env` values, Google Cloud resources, or running services were changed. `frontend/dist` was produced by the requested production build.

### What was running

No Python process was running. Nothing was listening on ports 8000, 5173, 5678, or 4040. Docker Desktop’s engine pipe was not available, so `docker ps` could not see an n8n container. `gcloud` is not installed on this machine, so the topic and `sentinel-gmail-push` subscription could not be listed. They were not recreated.

`Settings` loads `backend/.env` (`BACKEND_ENV_FILE` in `backend/app/config.py`). There is no repository-root `.env`. `frontend/.env` exists and does not contain the Gmail keys. With no backend process running, there is no second in-memory configuration.

### Gmail settings (presence only)

| Setting | `backend/.env` and loaded `Settings` |
| --- | --- |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` | set |
| `GOOGLE_PUBSUB_VERIFICATION_TOKEN` | set |
| `GOOGLE_TOKEN_ENCRYPTION_KEY` | set |
| `GOOGLE_PUBSUB_TOPIC` | **empty** |
| `GMAIL_WEBHOOK_URL` | **empty** |
| `GMAIL_DEV_INGEST` | false |
| `PUBLIC_BASE_URL` | set, `http`, localhost |
| Redirect URI | set, `http`, localhost, path `/api/integrations/gmail/callback` |

This confirms the original audit. It does not match a memory that the topic and webhook URL are currently configured. The keys exist and their values are blank.

SQLite `backend/sentinel.db` (read-only), not email addresses or tokens:

| Fact | Value |
| --- | --- |
| Gmail connection rows | 1 |
| Status | `CONNECTED` |
| Token blob | present |
| `watch_expiration` | absent |
| History id | present |
| Last email timestamp | present |
| Processed messages | 14 |
| `gmail_matches` | 1, and its `alert_id` is **not** in `alerts` |
| Alerts | 1 row, `source=website` |
| Observations | 103; latest `checked_at` `2026-10-01T06:26:51Z` |
| Enabled monitors | 1 website, 1 gmail |

Separate claims:

| Claim | Status |
| --- | --- |
| 1. OAuth connection exists | A `CONNECTED` row with a token blob exists. A live token refresh was not attempted. |
| 2. Messages were processed | Historically yes (14 processed, 1 match, last-email timestamp). Nothing is processing now; the backend is stopped. |
| 3. Pub/Sub push delivery | **NOT VERIFIED.** Webhook URL is empty, no server is listening, no webhook log was found, and the subscription could not be described. |
| 4. Watch registration and renewal | **Not active in stored state.** `renew_watch` returns immediately when the topic is empty (`gmail.py`). `complete_oauth` only calls `start_watch` when the topic is set, and then stores `WATCH_ACTIVE`. This row is `CONNECTED` with no expiration. `renew_watch` was not called. |

The code still starts a 20-second history pull (`start_mailbox_sync`) and still accepts `POST /api/webhooks/gmail`. With the current file, only the pull can do anything, and only after the backend is started. Push cannot succeed until the topic and a public webhook URL are set. No Pub/Sub push was observed in this check.

### Supervisor path (reconfirmed)

`run_monitor_check` still does not call `run_supervisor` or `coordinate_changed_check`. `run_supervisor` is still only defined in `backend/app/agent/supervisor.py`.

On a hash change, `assess_page_change` runs. `decide_action` runs only when `meaningful_change` is true or a human-in-the-loop block is detected (`monitoring.py` around the `assessment.meaningful_change or blocked` branch). An irrelevant change therefore does not invoke the Action Agent. The Python trace row named `supervisor` is still not a model call.

`create_supervisor_agent` still wires `monitoring_agent`, `analysis_agent`, and `action_agent` through `as_tool`. That wiring is unused by the check route.

### Tests and build (this pass)

`pytest -m "not network and not browser and not integration"`: **3 failed, 237 passed, 4 deselected**, 42.99s. Same three failures.

`npx tsc --noEmit` and `npm run build` (`tsc --noEmit && vite build`): **exit 0**. Vite 7.3.6 produced `frontend/dist`.

### n8n

The workflow JSON is unchanged: 10-second schedule, skip `kind === 'gmail'`, `POST http://host.docker.internal:8000/api/monitors/{{id}}/check`. Runtime is **not running**. The newest stored observation is 1 October 2026, so this check did not observe a live check reaching FastAPI.

### Correction to the original audit

The original Part 6 sequence said the Action Agent always runs after analysis. The current code skips `decide_action` when the change is not meaningful and no human-in-the-loop block is present. The alert gate still requires an action object, so those checks do not alert.

---

## Appendix B — Remediation (10 October 2026)

Items 1, 2, 4, and 5 from the pre-submission review were implemented. Item 3 was not. `backend/.env`, OAuth settings, and Google Cloud resources were not changed. Pub/Sub push and Gmail watch renewal remain **NOT VERIFIED**.

### Stage 1 — fixtures and the analysis-error test

`demo/pages/changed.html` now says `September 30, 2026`. `initial.html` is unchanged. `test_model_failure_does_not_invent_a_goal_decision` raises `RuntimeError("assessment backend unavailable")` and still expects `analysis_error` and no alert. `_is_model_rate_limit` was not changed.

Affected tests before the later stages: `tests/test_demo_source.py` and that goal-grounding test, **5 passed**.

### Stage 2 — supervisor model on a real text change

`supervise_website_change` in `backend/app/agent/supervisor.py` builds a `supervisor_agent` and calls it with a four-turn limit. Its tools are `analysis_agent` and `action_agent`. Those tools call the existing `assess_page_change` and `decide_action` functions, so the specialist prompts are unchanged. The Strands loop invokes a tool only when the supervisor model requests it.

`run_monitor_check` calls this only when the hash changed, the normalized texts are not equivalent, and the caller did not inject `assess_fn` or `action_fn`. The first observation is still a baseline with no supervisor call. Gmail processing and the 10-second interval were not changed.

If the model skips the tools, calls them in the wrong order, or fails with a non-throttle error, the same specialist functions run directly (`fallback=True`). A rate-limit error is re-raised and becomes the existing pending judgment. It does not create an alert and does not invent `meaningful_change`.

`build_agent_trace` can still name `supervisor` on a baseline. That string is not evidence the model ran. Evidence is `SupervisedDecision.invoked` and `fallback=False`, covered by `tests/test_supervisor_execution.py` (7 passed before the full suite).

Extra model cost on a relevant change: one supervisor turn to call analysis, the analysis model, one supervisor turn to call action, the action model, and a short final supervisor turn. An irrelevant change omits the action model and its supervisor turn. Unchanged checks add no model calls beyond the existing fetch path. A malformed supervisor run can add those specialist calls a second time through the fallback.

`run_supervisor` is still not the check path. `create_supervisor_agent` still exposes `monitoring_agent` via `as_tool`, and the check path does not use that object, so a hash-change judgment cannot refetch the page through the supervisor.

### Stage 3 — ownership

Browser `GET /api/monitors`, monitor get/patch/delete, and alert list/get/patch/notify require the cookie user's `user_id`. A guessed id from another browser returns 404. `GET /api/monitors` no longer returns every row.

n8n's schedule is still 10 seconds and still skips `kind === 'gmail'`. Its list URL is now `GET /api/internal/scheduler/monitors`, which requires header `X-Sentinel-Scheduler` and returns only `id`, `enabled`, and `kind` for non-Gmail monitors. `POST /api/monitors/{id}/check` accepts that same header so the scheduler can check a monitor it does not own as a browser user. The default token is `scheduler_token` in `backend/app/config.py` when `SCHEDULER_TOKEN` is unset. `backend/.env` was not edited. The workflow file contains that local default; override both together before any shared deployment.

### Validation after all three stages

| Check | Result |
| --- | --- |
| `pytest -m "not network and not browser and not integration"` | **253 passed, 4 deselected**, 45.81s |
| `npx tsc --noEmit` and `npm run build` | exit 0 |

The 4 deselected tests are the live network, browser, and Groq integration tests. They were not run. n8n was not started. No live Gmail push was sent.

---

## Appendix C — Gmail new-mail path (10 October 2026)

The stored Gmail connection was `CONNECTED`, a refresh token was present, and one token refresh returned HTTP 200. OAuth client id, client secret, redirect URI, and the token-encryption key were present. `GOOGLE_PUBSUB_TOPIC` and `GMAIL_WEBHOOK_URL` were empty. The mailbox sync was already updating the connection, but `gmail_processed_messages` was empty.

`users.history.list` was called with `historyTypes=messageAdded` and `labelId=INBOX` (`GmailClient.list_history`). A direct comparison on the same start id returned 0 records for that filter and 6 records without it, including `messagesAdded`, `labelsAdded`, and `labelsRemoved`, with both Inbox and Spam label ids. Spam delivery is not an Inbox `messageAdded` event. Not spam is a label change, not a second `messageAdded`. The response `historyId` is the mailbox tip, and `process_history` stored that id, so the missed events were not read again. A Spam skip also called `mark_gmail_message_processed`, which would have blocked a later label change even if the event had been requested.

`process_history` now requests `messageAdded`, `labelAdded`, and `labelRemoved`, follows `nextPageToken`, and does not send `labelId`. Message ids are collected from those events. Spam and Trash are still skipped unless an enabled Gmail goal explicitly asks to include spam (`goals_include_spam`). A skipped Spam or Trash message is not marked processed, so a later Not spam label change, or a copy of that message in the recent Inbox list, can be evaluated once. Fully evaluated messages stay marked processed, so the same message does not create a second alert. The history cursor advances only when the batch has no pending assessment, API, or database failure. A missing or expired cursor keeps the connection and reads the recent Inbox instead of deleting it. A successful sync clears `ERROR` and records `last_sync_at` and `last_sync_evaluated`.

After the backend reloaded, sync completed with the cursor advancing, 15 messages marked processed, and 1 Gmail match with 1 Gmail alert stored at `2026-10-10T12:14:59Z`. Later syncs reported `pending=0` and no new alerts. That recovery was not the controlled manual test below. Pub/Sub push and watch renewal remain **NOT VERIFIED**.

Safe suite after the change: **263 passed, 0 failed, 4 deselected**. `npx tsc --noEmit` and `npm run build` exited 0.

---

## Appendix D — Final acceptance (10 October 2026)

No application code, tests, OAuth settings, Google Cloud resources, or `.env` were changed for this review. The safe suite was rerun: **263 passed, 0 failed, 4 deselected**, 58.20s. Frontend typecheck and production build were not rerun; their last recorded result remains exit 0 from Appendix C.

### Controlled Gmail message

A Gmail match and alert were stored at `2026-10-10T17:21:31Z`. The match is `relevant=1` and its `alert_id` points at the alert. The controlled marker is present in the match subject, the match preview, and the alert reason. It is not present in either summary. That is evidence the message was evaluated and the match and alert were persisted. It is one live Gmail judgment, not evidence that website Groq judgment ran.

The running frontend polls `GET /api/alerts`, and those requests were still returning 200 after the row existed. The Alerts page renders pending Gmail alerts. This review did not capture the screen, so visual display is inferred from that poll and the page code.

### What the safe tests cover

Relevant and irrelevant website changes, Supervisor tool order, ownership isolation, Gmail history pagination, Spam then Not spam, cursor hold on failure, duplicate history events, and Gmail API, assessment, database, and stale-cursor recovery are covered by isolated tests with stand-in models and Gmail responses. Those tests do not call live Groq, Gmail, or Pub/Sub.

### Runtime checked in this review

`GET /api/status` reported `scheduler: ok`, a 10-second interval, and a website check a few seconds earlier. The newest observation was `2026-10-10T17:27:01Z`. Scheduler list and check requests were returning 200. Some overlapping check requests returned 409 while another check for the same monitor returned 200. `GOOGLE_PUBSUB_TOPIC` and `GMAIL_WEBHOOK_URL` are empty, and the Gmail row has no watch expiration.

### Still not verified

Live website Groq judgment, Pub/Sub push delivery, and Gmail watch renewal.

