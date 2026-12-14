# Generic website monitoring: changes and how to test them

Date: 29 October 2026. These changes make Sentinel usable with an arbitrary public link, not only the local demo page. Agent prompts and the alert gate are unchanged.

## What changed

| Area | Before | Now | Code |
| --- | --- | --- | --- |
| Creating a website monitor | Goal was mandatory | Goal is optional. A link alone gets a default goal ("meaningful change to the main content") and is named after the page | `MonitorCreate` in `backend/app/models/schemas.py`, `create_monitor_record` in `backend/app/services/monitoring.py`, `frontend/src/components/CreateMonitorForm.tsx` |
| Check frequency | Every monitor every 10 seconds | Each monitor has its own interval. Default 10 s for localhost and private IPs, 5 min for public sites. Options from 10 s to daily | `backend/app/scheduling.py`, `due_website_monitors`, `GET /api/internal/scheduler/monitors`, `PATCH /api/monitors/{id}` |
| What part of a page is read | First `<pre>`, `<textarea>` or `.source` won, so a code sample replaced a docs page | `.source` and non-empty `<textarea>` still win (Pastebin unchanged). `<pre>` wins only if it holds 40% or more of the text. Otherwise a single `main`, `[role=main]`, `articleBody` or `article` landmark, else the whole body | `content_root` in `backend/app/tools/page_extract.py` |
| CAPTCHA / bot wall | The word "captcha" anywhere outside scripts blocked the page forever | Blocked only on visible challenge wording, challenge markup on a near-empty page, or challenge markup with HTTP 401/403/429/503. The Google "protected by reCAPTCHA" footer is ignored | `detect_access_block` |
| Login wall | Not detected unless "password" text appeared | A short page that is mostly a sign-in prompt, or has a password field, is reported as `login_required` | `login_wall_in_text` |
| Human-in-the-loop on alerts | Any page containing "sign in" and "password" forced every alert to approval | Same wall rules as above, so ordinary pages with a Sign-in link alert normally | `backend/app/agent/human_loop.py` |
| HTTP 403 | Reported as "Authentication is required" | Reported as `access_denied`: the site refused Sentinel. Still a blocked state that needs the user. 429 is reported as `rate_limited` | `_http_error_for_status` in `backend/app/tools/web_monitor.py` |
| JavaScript pages | Browser render only for empty `id="root"`/Next/Angular shells | Also for `id="app"`, `react-root`, Nuxt shells, "enable JavaScript" pages, and huge markup with almost no text. Playwright waits for the network to settle (capped) instead of a fixed 400 ms | `looks_like_client_render`, `backend/app/tools/browser_fetch.py` |
| RSS/Atom feeds | Only direct feed URLs and YouTube | On a monitor's first check the page is read once so an advertised feed is found. If the model cannot choose, the page itself is monitored and the feed is the fallback, because many sites advertise one site-wide feed | `_default_run`, `capability_plan` in `backend/app/agent/monitoring_plan.py` |
| Identity | `Sentinel/0.1 (webpage-monitor)` | `Sentinel/0.2 (webpage-monitor)`, plus optional `CRAWLER_CONTACT` from `backend/.env`. Sentinel never impersonates a browser | `backend/app/tools/http_identity.py` |
| Scheduler health | "Not running" if no check ran in 45 s | "Running" if n8n polled in the last 45 s, even when no monitor was due | `system_status` |

## What to expect after the restart

- **Existing public monitors slow down.** Your two Pastebin monitors and the Hugging Face monitor are public, so they now check every 5 minutes. Set a different frequency per monitor with `PATCH /api/monitors/{id}` and `{"check_interval_seconds": 60}`. The create form exposes the same options.
- **Pastebin monitors read exactly as before.** Verified against the stored snapshots: 61 and 44 characters, materially identical.
- **Hugging Face will register a change on its next check.** The site now serves 701 characters of static text, while the stored snapshot has 5,508. The original code reads the same 701 characters, so this is the site changing, not this update. The monitor was already `pending` since 22 October because of model rate limits.
- **The Scheduler card text changed.** It now says "n8n polls every 10 seconds; each monitor runs on its own interval".
- **Gmail sync is failing with `token_refresh_failed`.** This predates these changes. Reconnect Gmail on the Integrations page.
- **The database gains one column**, `monitors.check_interval_seconds`. It is added automatically on startup. Existing rows stay `NULL`, which means "use the default for this URL".

## Verified on 29 October 2026 after the restart

- **Scheduler.** n8n polled `/api/internal/scheduler/monitors` every 10 seconds and received only due monitors. `/api/status` reported `scheduler: ok`.
- **Link-only monitor, end to end, live Groq.** A monitor created with only `http://127.0.0.1:8765/` got the default goal, the name `127.0.0.1` and a 10-second interval. The scheduler stored a baseline. After `/change`, the next scheduled check, about 9 seconds later, logged `[SUPERVISOR] invoked=analysis_agent,action_agent fallback=false meaningful=true` and created an alert. The following checks reported `Hash unchanged`. The test monitor was then deleted and the demo page reset.
- **Pastebin incident, repaired.** The first scheduled check after the restart, at 04:00:16 UTC, ran an intermediate build of the extractor. That build read Pastebin's site chrome instead of the paste, so each Pastebin monitor queued a "pending" change. Model rate limits stopped any judgment, so no alert was created and the stored snapshots were never replaced. The extractor was fixed at about 04:03. One queued item, one pending observation and the "latest seen" text per monitor were removed at 04:05:52, after a full database backup. Both monitors now read exactly their stored text, 61 and 44 characters.

## How to test

Everything should be running: backend on 8000, frontend on 5173, n8n on 5678, demo page on 8765.

### 1. Automated tests

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q -m "not network and not browser and not integration"
.\.venv\Scripts\python.exe -m pytest -q -m "browser or network"
```

Expected: 230 passed, then 2 passed. The first run executes the files in `backend/tests`; it does not call Groq. The new tests are in `backend/tests/test_generic_websites.py`.

### 2. Link-only monitor in the UI

1. Open http://localhost:5173/monitors and create a monitor.
2. Paste `https://react.dev/` as the URL, leave the goal empty, and keep the frequency on Automatic.
3. Expect the monitor to be named `react.dev`, with the default goal and "Check frequency: Every 5 minutes" in its details.
4. Press **Check now**. Expect a Baseline. The observation excerpt should begin "React The library for web and native user interfaces", not a JavaScript code sample.

### 3. Per-monitor frequency

1. Create a monitor for `http://127.0.0.1:8765/` with frequency **Every 10 seconds**.
2. Watch the backend terminal. n8n requests `/api/internal/scheduler/monitors` every 10 seconds. The demo monitor is checked about every 10 seconds, and the react.dev monitor about every 5 minutes.
3. In monitor details, "next" shows when the following check is due.

### 4. Relevant and irrelevant change, end to end

This needs a working Groq key.

1. Give the demo monitor the goal "Tell me if the application deadline changes."
2. Run `curl.exe http://127.0.0.1:8765/change`. Within about 10 seconds expect an alert on the Alerts page, showing September 20 to September 30.
3. Run `curl.exe http://127.0.0.1:8765/reset`. The deadline changes back, which is also a deadline change and should alert.
4. If Groq is rate limited, the monitor shows "Change found" (pending) and retries later. That is expected, not a failure.

### 5. Walls are reported, not bypassed

| URL | Expected status |
| --- | --- |
| `https://x.com/` | Blocked, sign-in wall (`login_required`) |
| `https://www.amazon.com/` | Blocked, CAPTCHA or bot check |
| `https://en.wikipedia.org/wiki/Main_Page` | Blocked, site refused Sentinel (`access_denied`). Set `CRAWLER_CONTACT` in `backend/.env` to your URL or email and restart the backend to comply with Wikimedia's policy |
| `https://www.bbc.com/news` | Works. The excerpt starts with headlines, not the navigation bar |

Delete these test monitors afterwards. Public sites should not be checked more often than needed.
