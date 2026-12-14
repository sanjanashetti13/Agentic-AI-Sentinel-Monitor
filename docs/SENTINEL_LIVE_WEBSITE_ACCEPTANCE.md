# Sentinel live website acceptance

Date: 11 October 2026. First attempt about 22:41–23:03 IST. Resume pass about 23:08–23:24 IST.

This record covers the existing 10-second n8n website schedule only. It does not update the Word report or PDF. A direct Supervisor call was not used as a substitute for the schedule.

## Result

| Test | Result |
| --- | --- |
| Test A, relevant deadline change | **Pass**, resumed at `2026-10-11T17:50:39Z`. n8n ran the check. Live Supervisor returned `analysis_agent,action_agent`, `fallback=false`, `meaningful=true`. Alert `b6346177-c116-40f5-870d-c63c29d318fb` was stored. No external notification. |
| Test B, irrelevant change | **Pass** at `2026-10-11T17:53:35Z`. n8n ran the check. Live Supervisor returned `analysis_agent` only, `fallback=false`, `meaningful=false`. No new alert. |

The first attempt, documented below, was blocked by Groq `tokens_per_day` and is kept as history. It is not the passing run.

## Setup that was already running

- Backend: `backend\start.ps1` (Uvicorn `0.0.0.0:8000`, reload on).
- Frontend: `frontend` via `npm run dev` (`http://localhost:5173`).
- n8n: container `n8n-n8n-1`, published on port 5678, already up. Workflow file `n8n/sentinel-scheduled-checks.json` still uses `secondsInterval` 10 and skips Gmail. The running workflow was not re-imported and the interval was not changed.
- Scheduler proof used in the backend log: `GET /api/internal/scheduler/monitors`, then `[N8N] Scheduled check accepted`, then `POST /api/monitors/{id}/check` with HTTP 200. Docker Desktop shows those calls as `127.0.0.1`.

Commands used for the fixture:

```text
cd "c:\KLE\KLE_Projects\agentic_ai_sentinal\agentic_ai_sentinal"
demo\state.txt set to initial
backend\.venv\Scripts\python.exe demo\serve.py
```

`http://127.0.0.1:8765/` returned HTTP 200. The served page was `demo/pages/initial.html`: application deadline September 20, 2026.

The monitor was inserted for the same user as the already enabled website monitor, with goal “Alert me when the application deadline changes.” and URL `http://127.0.0.1:8765/`. No manual `POST /check` was sent. The other website monitor was not edited or deleted.

## Baseline before Test A

| Field | Value |
| --- | --- |
| Monitor ID | `22728248-7387-447c-8b3b-f8a6d7529cfa` |
| Created | `2026-10-11T17:11:23.185899Z` |
| First observation | `72f59369-0fb3-4def-948f-97730a604fa1` |
| First observation time | `2026-10-11T17:11:35.987255Z` |
| First observation status | `baseline` |
| Baseline hash | `50a1cd5993cffe32a8911363f686c46de8eb79d2ebbba9dc3f8a73ee5737918a` |
| Page | Application deadline: September 20, 2026 |
| Alerts | 0 |

Later unchanged cycles, still on that hash, were logged as `[N8N] Scheduled check accepted monitor_id=22728248-7387-447c-8b3b-f8a6d7529cfa` followed by `POST /api/monitors/22728248-7387-447c-8b3b-f8a6d7529cfa/check` HTTP 200 and `Hash unchanged`. No Supervisor line was expected for an unchanged hash.

## Configuration before the resume

The file `backend/.env` was last written at `2026-10-11T17:38:48Z`. A fresh settings load, with the key itself not printed, showed:

| Field | Effective file value |
| --- | --- |
| `MODEL_PROVIDER` | `groq` |
| Model | `openai/gpt-oss-20b` |
| Base host | `api.groq.com` |
| `GROQ_API_KEY` loaded | yes, length 56, SHA-256 prefix `cdf2f854dcad` |

The process environment did not set `GROQ_API_KEY`, `GROQ_MODEL`, or `MODEL_PROVIDER`. The backend reads them from `backend/.env` once, through the cached settings object. Uvicorn does not reload when only `.env` changes.

The request handler still running at that time had been spawned at `2026-10-11T23:02:46+05:30`, before the `.env` write. It was still the process serving port 8000, so it did not have the updated key.

A raw `urllib` call to Groq returned Cloudflare `error code: 1010` because of that client’s signature. The OpenAI SDK used by the application accepted a short completion with the file’s key and echoed model `openai/gpt-oss-20b`. That probe was not a rate-limit response and was not used as the website check.

`demo/state.txt` had returned to `initial`, so `http://127.0.0.1:8765/` was serving September 20 again. The database baseline was still the September 20 hash, and pending observation `f82d1dc3-b40e-43a8-8bc2-7bd079025638` was still present. `GET http://127.0.0.1:8765/change` restored the September 30 page before the retry. The monitor, the other website monitor, and the database file were not reset.

The old listener was stopped only after that database state was confirmed. The replacement backend was started with the same command as `backend\start.ps1`:

```text
backend\.venv\Scripts\uvicorn.exe app.main:app --reload --host 0.0.0.0 --port 8000
```

The new process started at `2026-10-11T17:44:27Z`, after the `.env` write, and then became the listener on port 8000. No manual `POST /check` was sent.

## Test A — first attempt, quota block

At `2026-10-11T22:43:34+05:30` the fixture was switched with the demo server’s own control:

```text
curl.exe http://127.0.0.1:8765/change
```

The page then read “Application deadline: September 30, 2026”. The next scheduled check, not a manual check, observed the new text.

| Field | Value |
| --- | --- |
| Pending observation | `f82d1dc3-b40e-43a8-8bc2-7bd079025638` |
| Pending time | `2026-10-11T17:13:43.403990Z` (22:43:43 IST) |
| Current hash | `c156095c29800b2899c1dfaf5bf84b78966ccab9a6790914333aeb6449abd33b` |
| Stored baseline hash after the check | unchanged `50a1cd5993cffe32a8911363f686c46de8eb79d2ebbba9dc3f8a73ee5737918a` |
| Monitor `last_change` | `pending` |
| Meaningful / action | not set |
| Alert ID | none (0 alerts for this monitor) |

Sanitized trace from the n8n cycle that saw the new hash:

```text
GET /api/internal/scheduler/monitors HTTP/1.1 200
[N8N] Scheduled check accepted monitor_id=22728248-7387-447c-8b3b-f8a6d7529cfa
POST /api/monitors/22728248-7387-447c-8b3b-f8a6d7529cfa/check HTTP/1.1 200
[WEB FETCH] URL: http://127.0.0.1:8765/ Status: 200
Hash: c156095c29800b2899c1dfaf5bf84b78966ccab9a6790914333aeb6449abd33b
[CHANGE] previous_hash=50a1cd5993cffe32a8911363f686c46de8eb79d2ebbba9dc3f8a73ee5737918a current_hash=c156095c29800b2899c1dfaf5bf84b78966ccab9a6790914333aeb6449abd33b hash_changed=true
[Monitor] Hash changed: true
```

The persisted pending summary says the page text changed from the September 20 deadline to the September 30 deadline, that Groq’s token limit blocked the judgment, and that no alert was created. The saved snapshot was not replaced.

A later scheduled retry at `2026-10-11T17:23:04Z` logged:

```text
OpenAI threw rate limit error
[Analysis] Model rate limit. The page change is saved for a later judgment.
```

After the rate-limit log was given a sanitized category, the in-memory wait cleared on reload and the next scheduled check at `2026-10-11T17:30:47Z` logged:

```text
OpenAI threw rate limit error
[Analysis] Model rate limit kind=tokens_per_day exception=EventLoopException. The page change is saved for a later judgment.
```

There was no `[SUPERVISOR]` line. That line is written only after `supervise_website_change` returns a decision. This call raised before a decision, so Analysis-before-Action, relevance, and the alert gate were not reached. The exception is the provider throttling wrapper, and the classified kind is `tokens_per_day`. Rate limits are re-raised and are not turned into `_direct_specialists` (`fallback=True`).

The open application requested `GET /api/alerts` during this window and received HTTP 200. No alert row exists for this monitor, so the Alerts page has no alert to show for this change. No external notification was sent.

## Test A — resumed pass

After the new process owned port 8000, the existing 10-second schedule retried the September 30 page against the stored September 20 baseline. No manual check was sent.

| Field | Value |
| --- | --- |
| Observation | `4ed00096-cd7b-45a3-8911-3d29497a54d6` |
| Time | `2026-10-11T17:50:39.093894Z` (23:20:39 IST) |
| New stored hash | `c156095c29800b2899c1dfaf5bf84b78966ccab9a6790914333aeb6449abd33b` |
| Previous stored hash | `50a1cd5993cffe32a8911363f686c46de8eb79d2ebbba9dc3f8a73ee5737918a` |
| Meaningful / action required | true / true |
| Agents recorded | supervisor, monitoring, analysis, action |
| Alert | `b6346177-c116-40f5-870d-c63c29d318fb` |
| Alert created | `2026-10-11T17:50:39.129731+00:00` |
| Alert status | `pending` |
| Alert hash | same September 30 hash |
| Notification status | empty; nothing was sent externally |

Sanitized trace:

```text
GET /api/internal/scheduler/monitors HTTP/1.1 200
[N8N] Scheduled check accepted monitor_id=22728248-7387-447c-8b3b-f8a6d7529cfa
[CHANGE] previous_hash=50a1cd5993cffe32a8911363f686c46de8eb79d2ebbba9dc3f8a73ee5737918a current_hash=c156095c29800b2899c1dfaf5bf84b78966ccab9a6790914333aeb6449abd33b hash_changed=true
[SUPERVISOR] monitor_id=22728248-7387-447c-8b3b-f8a6d7529cfa invoked=analysis_agent,action_agent fallback=false meaningful=true
[ANALYSIS] meaningful_change=true action_required=true reason=The user requested to be alerted when the application deadline changes, and the deadline has indeed changed in the monitored content.
[ACTION] decision=create_alert
[ALERT] Alert created: true Alert ID: b6346177-c116-40f5-870d-c63c29d318fb
POST /api/monitors/22728248-7387-447c-8b3b-f8a6d7529cfa/check HTTP/1.1 200
```

The following scheduled cycle stored the same hash with `last_change=unchanged` and did not create a second alert. The open application requested `GET /api/alerts` at `2026-10-11T17:50:52Z` and again at `17:51:44Z`. This session did not capture a screenshot of that page.

## Test B — irrelevant change

Not run on the first attempt, while the relevant change was still pending.

After Test A advanced the stored hash to the September 30 page, `demo/pages/changed.html` gained one sentence that normalization does not remove: “Campus tour information is posted on the notice board.” The deadline stayed September 30, 2026. The edit was made at `2026-10-11T23:23:32+05:30`. The live page served both the deadline and that sentence. No manual check was sent.

| Field | Value |
| --- | --- |
| Observation | `78d8d81f-6e49-40b8-9f02-14cc9abbcc02` |
| Time | `2026-10-11T17:53:35.612800Z` (23:23:35 IST) |
| Previous hash | `c156095c29800b2899c1dfaf5bf84b78966ccab9a6790914333aeb6449abd33b` |
| New stored hash | `319c3208d351b5e4c792aaa6d65c762a3068cbd8031066b57f4f350d2a1f659c` |
| Meaningful / action required | false / false |
| Agents recorded | supervisor, monitoring, analysis |
| Alerts for this monitor | still 1, the Test A alert only |

Sanitized trace:

```text
GET /api/internal/scheduler/monitors HTTP/1.1 200
[N8N] Scheduled check accepted monitor_id=22728248-7387-447c-8b3b-f8a6d7529cfa
[CHANGE] previous_hash=c156095c29800b2899c1dfaf5bf84b78966ccab9a6790914333aeb6449abd33b current_hash=319c3208d351b5e4c792aaa6d65c762a3068cbd8031066b57f4f350d2a1f659c hash_changed=true
[SUPERVISOR] monitor_id=22728248-7387-447c-8b3b-f8a6d7529cfa invoked=analysis_agent fallback=false meaningful=false
[ANALYSIS] meaningful_change=false action_required=false reason=The user’s goal is to be alerted only when the application deadline changes; the observed change does not affect the deadline.
[ACTION] decision=ignore
[ALERT] Decision: ignore Alert created: false Alert ID: (none)
POST /api/monitors/22728248-7387-447c-8b3b-f8a6d7529cfa/check HTTP/1.1 200
```

`[ACTION] decision=ignore` is the log line used when the Supervisor returns no action. The invoked list is only `analysis_agent`. The next cycle logged `hash_changed=false` for hash `319c3208d351b5e4c792aaa6d65c762a3068cbd8031066b57f4f350d2a1f659c`, which distinguishes this completed judgment from a skipped or failed check.

The campus-tour sentence is still on the local fixture. The stored baseline now includes it.

## What went through n8n and the live Supervisor

- First attempt: n8n yes; Supervisor entered and raised `tokens_per_day` before a decision. Not a fallback decision.
- Test A pass: n8n yes; live Supervisor decision `analysis_agent` then `action_agent`, `fallback=false`.
- Test B pass: n8n yes; live Supervisor decision `analysis_agent` only, `fallback=false`.

## Code changes

No hashing, equivalence, deduplication, pending-model, or alert-gate behavior was changed. The 10-second interval was not changed.

1. `backend/app/main.py` logs `[N8N] Scheduled check accepted monitor_id=...` only for a scheduler-authorized check.
2. `backend/app/services/monitoring.py` logs `[SUPERVISOR] monitor_id=... invoked=... fallback=... meaningful=...` only after a real Supervisor decision returns. This run did not reach that line.
3. `backend/app/services/monitoring.py` adds `_rate_limit_kind` and includes `kind` and the exception class on the existing pending rate-limit warning. The provider message is not logged.

Regression test: `test_rate_limit_kind_classifies_daily_token_limit` in `backend/tests/test_monitoring.py`.

Safe suite, from `backend`, after that test was added:

```text
.\.venv\Scripts\python.exe -m pytest -q --tb=line -m "not network and not browser and not integration"
```

Started `2026-10-11T23:03:13+05:30`, ended `2026-10-11T23:03:46+05:30`. **268 passed, 0 failed, 4 deselected, 32.17s, exit 0.** The new test is inside that 268. The four deselected tests were not run.

No application code was changed for this resume. The earlier log lines and `test_rate_limit_kind_classifies_daily_token_limit` remain as previously recorded. The safe suite was not rerun.

## Remaining blockers

- Pub/Sub push, watch renewal, a live Spam-to-Inbox transition, and WhatsApp delivery remain unverified.
- The Word report and PDF were not changed.
