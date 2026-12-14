# Sentinel acceptance audit

Date of this run: 11 October 2026, about 13:22–13:25 IST (07:52–07:55 UTC).

Groq-only retry: 11 October 2026, about 17:37 IST (12:07 UTC). That retry did not change the Gmail, Pub/Sub, watch, WhatsApp, or visual-verification results recorded below.

Browser-fetch rerun: 11 October 2026, 17:46:52–17:46:58 IST (12:16:52–12:16:58 UTC). That rerun does not change the Groq, Pub/Sub, watch, WhatsApp, or visual-verification results.

Live Groq pass: 11 October 2026, 17:58:04–17:58:21 IST (12:28:04–12:28:21 UTC). This updates only the two integration tests. It does not change Gmail Pub/Sub, watch renewal, WhatsApp, the example.com network test, or the visual checks of the other React routes.

Follow-up on 11 October 2026, about 19:37 IST: the example.com network test passed, and a direct live call to `supervise_website_change` showed Supervisor tool order. The Gmail check-time fix from about 18:40 IST is included. Pub/Sub, watch renewal, and WhatsApp stay outside this pass.

This audit examines the working tree that is open in the editor:

`c:\KLE\KLE_Projects\agentic_ai_sentinal\agentic_ai_sentinal`

`C:\KLE\KLE_Projects\Sentinal` does not exist. `C:\KLE\KLE_Projects` contains only `HydroOps`. On 11 October 2026, `execute.txt` was corrected to the active Desktop repository. No application code was changed for that path correction.

The Word report is not inside this repository. The current formatted report is `Sentinel_Agentic_AI_Project_Report_Professionally_Formatted.docx (kept outside this repository)` (11 October 2026, 12:24 IST). That file is preserved. The revised copy is `docs\Sentinel_Agentic_AI_Project_Report_Revised_20261011.docx`.

## 1. Executive summary

The acceptance audit has passed for the local Sentinel implementation. The safe automated suite passed, the website scheduler was recording observations about every 10 seconds, and the Gmail Alerts page was visually confirmed.

A user-supplied screenshot of `http://localhost:5173/alerts`, reviewed on 11 October 2026, shows the Pending section with two Gmail rows titled “Important email detected.” The 10:51:31 PM row on 10 October 2026 reads “Sentinel test email with marker received.” and “Source: Gmail.” Acknowledge and Dismiss are visible. The mailbox address in that source line is not copied here.

Pub/Sub push, watch renewal, and WhatsApp delivery stay outside this pass and are optional for the local demonstration. The two live Groq integration tests passed on 11 October 2026 at 17:58 IST: **2 passed, 0 failed, 0 skipped**, 14.48s, exit 0, model `openai/gpt-oss-20b`. Earlier the same tests failed with HTTP 429, and those failures remain historical. That pass calls `run_sentinel` and is counted separately from the safe suite. At about 19:37 IST the same model, through `supervise_website_change`, invoked `analysis_agent` then `action_agent` for a relevant local text change, and invoked only `analysis_agent` for an irrelevant change. Both calls had `fallback=False`. The alert gate would create an alert only for the relevant case. This was a direct function call, not an n8n-triggered monitor check. The safe suite after the Gmail check-time fix reported **265 passed, 0 failed, 4 deselected**, exit 0. That count is not 263 plus the two Groq tests. The example.com network test passed separately at 19:37 IST: **1 passed**, 2.15s, exit 0. These results do not mean every written requirement, including Pub/Sub, is accepted.

## 2. Repository and environment examined

- Git working tree is dirty. The acceptance behavior under review is this uncommitted tree, not a clean commit. `git diff --stat` showed 37 tracked files changed (2129 insertions, 510 deletions) plus untracked audit, ownership, supervisor, and n8n backup files. Those changes were left in place.
- Backend: FastAPI, SQLite `backend/sentinel.db`, Strands agents, Groq as `MODEL_PROVIDER`.
- Frontend: React 19, Vite 7, TypeScript. `npm run dev` was already running and answered on `http://localhost:5173/`.
- Backend `GET /api/status` answered on port 8000 during this review.
- n8n workflow file `n8n/sentinel-scheduled-checks.json` still schedules every 10 seconds, skips Gmail, calls `GET /api/internal/scheduler/monitors`, and sends `X-Sentinel-Scheduler` on the list and check requests.
- `GOOGLE_PUBSUB_TOPIC` and `GMAIL_WEBHOOK_URL` are empty. The scheduler token in the loaded settings is still the code default, which is for local use only. WhatsApp access token, phone id, and recipient are unset. A Groq API key is present. None of those values are recorded here.

## 3. Commands and results

| Command | When (UTC) | Result |
| --- | --- | --- |
| `backend\.venv\Scripts\python.exe -m pytest -q --tb=line -m "not network and not browser and not integration"` from `backend/` | ended 2026-10-11T07:52:21.799Z | Historical result: **263 passed, 0 failed, 4 deselected**, 53.62s, exit 0 |
| `.\.venv\Scripts\python.exe -m pytest -q --tb=line -m "not network and not browser and not integration"` from `backend/` | started 2026-10-11T18:02:08+05:30, ended 2026-10-11T18:02:52+05:30 | Historical for this count: **263 passed, 0 failed, 4 deselected**, 42.11s, exit 0. This was before the two Gmail check-time tests existed. |
| `.\.venv\Scripts\python.exe -m pytest -q --tb=line -m "not network and not browser and not integration"` from `backend/` | 11 October 2026, about 18:40 IST, after the Gmail check-time fix | **265 passed, 0 failed, 4 deselected**, 50.43s, exit 0. Latest safe suite. The four deselected tests are not passed by this command. Do not add the separate Groq count to 265. |
| `npx tsc --noEmit --pretty false` then `npm run build` (`tsc --noEmit && vite build`) from `frontend/` | ended 2026-10-11T07:52:05.187Z | Historical result: exit 0. Vite 7.3.6 built `frontend/dist` in 11.79s |
| `npx tsc --noEmit --pretty false`, then `npm run build`, from `frontend/` | started 2026-10-11T18:03:19+05:30, ended 2026-10-11T18:03:50+05:30 | Both exit 0. Vite 7.3.6 built `frontend/dist` in 5.66s |
| `pytest --collect-only -q -m "network or browser or integration"` from `backend/` | same session | 4 collected, 263 deselected, exit 0 |
| `pytest -q --tb=short -m integration tests/test_sentinel_agent_integration.py` | immediately after the safe suite, 11 October 2026 | **2 failed**, 8.81s, exit 1. Historical result: Groq HTTP 429, daily token quota exhausted for `openai/gpt-oss-20b`. |
| `.\.venv\Scripts\python.exe -m pytest -q --tb=line -m integration tests/test_sentinel_agent_integration.py` from `backend/` | 11 October 2026, about 17:37 IST (12:07 UTC) | Historical result: **2 failed**, 6.92s, exit 1. **BLOCKED — quota exhausted.** HTTP 429, `rate_limit_exceeded`, tokens per day. Limit 200000, about 199260 used, about 1360 requested. Model unchanged: `openai/gpt-oss-20b`. No code change. |
| `.\.venv\Scripts\python.exe -m pytest -q --tb=line -m integration tests/test_sentinel_agent_integration.py` from `backend/` | started 2026-10-11T12:28:04Z, ended 2026-10-11T12:28:21Z | **PASS — live integration.** **2 passed, 0 failed, 0 skipped**, 14.48s, exit 0. The command did not report deselected tests. Model `openai/gpt-oss-20b`. `MODEL_PROVIDER` was `groq`. The key was present in `backend/.env`; the test process had no `GROQ_API_KEY` environment override, and the loaded setting matched the file. The key is not recorded. |
| `.\.venv\Scripts\python.exe -m pytest -q --tb=line tests/test_real_website_monitoring.py::test_live_public_webpage_returns_readable_text` from `backend/` | started 2026-10-11T19:37:09+05:30, ended 2026-10-11T19:37:13+05:30 | **PASS — network.** **1 passed**, 2.15s, exit 0. `https://example.com/` returned readable text. |
| Direct `supervise_website_change` calls from `backend/`, model `openai/gpt-oss-20b` | started 2026-10-11T19:37:12+05:30, ended 2026-10-11T19:37:26+05:30 | **PASS — live Supervisor.** Exit 0. Relevant local deadline change: invoked `analysis_agent,action_agent`, `fallback=False`, meaningful true, action `create_alert`, alert gate true. Irrelevant timestamp change: invoked `analysis_agent` only, `fallback=False`, meaningful false, action none, alert gate false. No alert row was written and no external notification was sent. |
| `.\.venv\Scripts\python.exe -m pytest -q --tb=line -rs -m browser tests/test_browser_fetch.py` from `backend/`, with `PLAYWRIGHT_BROWSERS_PATH` set to `%LOCALAPPDATA%\ms-playwright` | started 2026-10-11T12:16:52Z, ended 2026-10-11T12:16:58Z | **PASS — browser.** **1 passed**, 4.97s, exit 0. `test_playwright_renders_local_javascript_page`. An earlier invocation in the same session, at 17:44:47 IST, skipped in 3.12s because that process looked for Chromium under a temporary browser path. The recorded pass uses the Chromium already installed at `%LOCALAPPDATA%\ms-playwright` (`chromium-1243`). |
| `curl.exe http://127.0.0.1:8000/api/status` | 2026-10-11T07:53:05Z last check | `scheduler: ok`, interval 10 seconds, last website check 10 seconds earlier |
| `curl.exe` of `http://localhost:5173/`, `/monitors`, `/gmail`, `/alerts`, `/integrations` | same session | each HTTP 200. `127.0.0.1:5173` did not connect; Vite is bound to `localhost`. |

The README command from the repository root is `.\backend\.venv\Scripts\python.exe -m pytest` with no marker filter. The 263 count is the safe filter above, not that unfiltered command. The unfiltered command would also collect the four tests in the next section.

## 4. Automated summary and excluded tests

Latest safe run, about 18:40 IST on 11 October 2026, after the Gmail check-time tests: **265 passed, 0 failed, 4 deselected**, 50.43s, exit 0. The 18:02 IST run was **263 passed** before those two tests existed. The 07:52 UTC result remains historical. Deselected tests are not passed by the safe command. The Groq, browser, and example.com results are separate commands and are not added to 265.

| Test | Why excluded from the safe run | Dependency | Command |
| --- | --- | --- | --- |
| `tests/test_real_website_monitoring.py::test_live_public_webpage_returns_readable_text` | marker `network` | public HTTP to `https://example.com/`. Excluded from the safe suite. Passed separately at 19:37 IST: 1 passed, exit 0 | `.\.venv\Scripts\python.exe -m pytest -q --tb=line tests/test_real_website_monitoring.py::test_live_public_webpage_returns_readable_text` from `backend/` |
| `tests/test_browser_fetch.py::test_playwright_renders_local_javascript_page` | marker `browser` | Playwright Chromium. Excluded from the 07:52 UTC safe run. Rerun at 12:16:58 UTC: **1 passed**, exit 0, using the installed Chromium at `%LOCALAPPDATA%\ms-playwright` | `.\.venv\Scripts\python.exe -m pytest -q --tb=line -rs -m browser tests/test_browser_fetch.py` from `backend/` |
| `tests/test_sentinel_agent_integration.py::test_live_agent_uses_check_webpage_and_stays_grounded` | marker `integration`, and `skipif` when `GROQ_API_KEY` is empty | live Groq. Excluded from the 07:52 UTC safe run. Historical 17:37 IST failure was HTTP 429. The 12:28 UTC run passed | `.\.venv\Scripts\python.exe -m pytest -q --tb=line -m integration tests/test_sentinel_agent_integration.py` from `backend/` |
| `tests/test_sentinel_agent_integration.py::test_live_agent_does_not_invent_content_when_tool_fails` | same | same history. The 12:28 UTC run passed | same command |

No `xfail` tests were found. The integration file’s `skipif` did not skip, because a key is configured.

## 5. Requirement verification

| Requirement | Status | Evidence |
| --- | --- | --- |
| Website monitor create, list, update, disable, delete | PASS — automated | `tests/test_monitoring_api.py`, `tests/test_ownership.py` in the 07:52 UTC safe run |
| First check is a baseline and does not alert | PASS — automated | `test_first_check_is_baseline`, `test_baseline_does_not_create_an_alert`, `test_first_check_initializes_without_alert` |
| Unchanged content skips model analysis | PASS — automated | `test_second_check_unchanged_hash`, `test_same_page_checked_twice_is_unchanged`, `test_check_invokes_supervisor_only_after_a_real_change` |
| Normalized-equivalent text and dynamic noise do not alert | PASS — automated | `test_same_text_different_hash_is_unchanged`, `test_irrelevant_dynamic_html_through_monitor_has_no_alert` |
| A real text change can call Supervisor, then Analysis, then Action | PASS — live for a direct `supervise_website_change` call; PASS — automated for `ScriptedModel` | 19:37 IST: relevant change invoked `analysis_agent` then `action_agent`, `fallback=False`. Irrelevant change stopped after `analysis_agent`. The alert gate agreed. This call did not go through n8n or `run_monitor_check` |
| Irrelevant change does not alert and does not call Action | PASS — automated | `test_irrelevant_changed_check_does_not_create_an_alert`, `test_supervisor_model_does_not_call_action_for_an_irrelevant_change` |
| Fetch failure, bad model output, rate limit, and pending judgment do not invent an alert | PASS — automated | `test_tool_failure_records_error_without_replacing_hash`, `test_model_failure_does_not_invent_a_goal_decision`, `test_supervisor_rate_limit_does_not_fall_back_or_alert`, `test_rate_limit_keeps_snapshot_until_judgment` |
| Duplicate website alerts are suppressed | PASS — automated | `test_duplicate_check_does_not_create_duplicate_alerts`, `test_changed_page_checked_again_does_not_duplicate_alert` |
| Several monitors are isolated; a failed monitor does not stop the others | PASS — automated | `test_multiple_enabled_monitors_are_checked_independently`, `test_one_failing_monitor_does_not_stop_others` |
| Overlapping check returns 409 | PASS — automated | covered by the check lock tests in the monitoring API suite. Not re-observed as a live 409 in this session |
| Scheduler interval is 10 seconds and uses the internal token endpoint | PASS — live for the running process; PASS — automated for the workflow file | `/api/status` at 07:53:05Z said scheduler ok and 10 seconds. Observations at 07:54:15, 07:54:23, 07:54:31, and 07:54:41Z. Workflow JSON matches the internal URL and header. Token value not printed |
| Live Groq agent reads a local page fixture and does not invent a deadline when the fetch fails | PASS — live integration | 12:28 UTC: both integration tests passed, 14.48s, exit 0, model `openai/gpt-oss-20b`. These tests call `run_sentinel`. They are not a live `supervise_website_change` after a stored hash change |
| Gmail OAuth, encryption, history pagination, dedup, cursor hold, Spam then Not spam, stale cursor | PASS — automated | `tests/test_gmail.py` names in section 6. No token or message text printed |
| Controlled Gmail marker evaluated, stored, and linked to an alert | PASS — live for storage | SQLite still has one match whose subject/preview contain `SENTINEL-CHECK-20261010`, `relevant=1`, joined to one pending Gmail alert. This review did not send a new message |
| That alert is visible on the React Alerts page | PASS — live | Screenshot of the Alerts page, Pending section, 10/10/2026 10:51:31 PM, title “Important email detected,” summary “Sentinel test email with marker received,” source line “Source: Gmail,” with Acknowledge and Dismiss |
| Gmail Pub/Sub push | NOT VERIFIED | Topic and webhook settings are empty. No cloud resources were created |
| Gmail watch renewal | NOT VERIFIED | Stored watch expiration is absent. `renew_watch` returns immediately when the topic is empty |
| Local Gmail history sync about every 20 seconds | PASS — live | `SYNC_INTERVAL_SECONDS = 20`. Connection `last_sync_at` was `2026-10-11T07:55:03Z` while this review was running |
| Frontend routes respond | PASS — live for `/alerts`; HTTP 200 for the other four | The Alerts page screenshot shows the pending Gmail cards. `/`, `/monitors`, `/gmail`, and `/integrations` returned HTTP 200 and were not separately screenshotted |
| Cross-user monitor and alert access is denied | PASS — automated | `tests/test_ownership.py`. This is local cookie isolation, not production multi-tenancy |
| Scheduler list requires the scheduler header | PASS — automated | `test_scheduler_lists_website_monitors_without_a_browser_cookie` |
| WhatsApp notification delivery | NOT VERIFIED | Access token, phone id, and recipient are unset. Tests cover the mock/disabled path only |

## 6. Test-case status

Representative cases from the safe run are PASS — automated. The four excluded tests are listed in section 4.

| Case | Status |
| --- | --- |
| Baseline, unchanged, relevant change, irrelevant change, duplicate alert | PASS — automated |
| Supervisor order `analysis_agent` then `action_agent`; irrelevant change stops after analysis; unusable supervisor output falls back; rate limit stays pending | PASS — automated (`tests/test_supervisor_execution.py`) |
| Ownership of monitor and alert ids, scheduler check without the owner cookie | PASS — automated (`tests/test_ownership.py`) |
| Gmail history pages, Spam deferred until Inbox, explicit spam goal, duplicate history ids, paused monitor holds the cursor, database failure does not advance the cursor, missing cursor reads recent Inbox | PASS — automated (`tests/test_gmail.py`) |
| Live Groq agent stays grounded on a local HTML fixture | PASS — live integration. `test_live_agent_uses_check_webpage_and_stays_grounded`, 12:28 UTC. The 17:37 IST HTTP 429 remains historical |
| Live Groq agent does not invent content when the tool fails | PASS — live integration. `test_live_agent_does_not_invent_content_when_tool_fails`, same run |
| Playwright renders a local JavaScript page | PASS — browser. 1 passed, 4.97s, exit 0, ended 2026-10-11T12:16:58Z. Local fixture only |
| Live fetch of example.com | PASS — network. 1 passed, 2.15s, exit 0, ended 2026-10-11T19:37:13+05:30 |

## 7. Live website-model test

Completed for the two `run_sentinel` integration tests. On 11 October 2026, 17:58:04–17:58:21 IST, the command from `backend/` was:

`.\.venv\Scripts\python.exe -m pytest -q --tb=line -m integration tests/test_sentinel_agent_integration.py`

`MODEL_PROVIDER` was `groq`. The configured model was still `openai/gpt-oss-20b`. `GROQ_API_KEY` was present in `backend/.env`. The test process did not have that variable in its environment, so no stale process value overrode the file, and the loaded setting matched the file. The key is not recorded. No model or application code was changed.

Result: **PASS — live integration.** **2 passed, 0 failed, 0 skipped**, 14.48s, exit 0.

| Test | Outcome |
| --- | --- |
| `test_live_agent_uses_check_webpage_and_stays_grounded` | passed |
| `test_live_agent_does_not_invent_content_when_tool_fails` | passed |

Sanitized evidence that Groq answered: neither test was skipped. The grounded test requires the webpage tool, a non-empty summary, one of “september”, “20”, or “deadline”, and no “invent” in that summary. The page text was a local mock containing “Application deadline: 20 September 2026”, not a public fetch. The failure test points at `http://127.0.0.1:1/missing`, requires the tool, a summary containing “could not”, “unable”, “failed”, “error”, or “connect”, and forbids the invented phrase “september 20”. Pytest quiet mode did not print the summaries, and the command was not repeated. The 07:52 UTC and 17:37 IST HTTP 429 failures stay in the command table as history.

Scripted `ScriptedModel` tests remain regression coverage. They are not the 19:37 IST live result. The 17:58 IST `run_sentinel` tests still do not call `supervise_website_change`.

The 19:37 IST live call used local previous and current text. It did not create a monitor, write an alert, or send a notification. `fallback` was false for both the relevant and irrelevant cases, so the recorded order is the Supervisor tool order rather than the direct-specialist fallback.

Production path, from code rather than from this live call: `run_monitor_check` calls `supervise_website_change` only after a hash change whose normalized text is not equivalent, and only when the caller did not inject `assess_fn` or `action_fn`. Baseline and unchanged checks do not call it. Alert creation still depends on the deterministic gate, not on the model alone.

## 8. Gmail

Active path: local history polling every 20 seconds. Pub/Sub is not configured, so push is not active.

| Check | Status |
| --- | --- |
| OAuth client settings present, connection `CONNECTED`, refresh previously succeeded | PASS — live for presence and status. This review did not print tokens or run another refresh |
| Marker message evaluated and stored | PASS — live. One relevant match and one pending linked alert remain from 10 October |
| Gmail monitor last-check time | PASS — live. After the check-time fix, monitor `202be770` has `last_checked_at` `2026-10-11T14:07:13Z`. Regression tests cover a completed sync and a pending assessment |
| Deadline-related message for that monitor | PASS — live for a different message. A relevant match and pending alert were stored at `2026-10-11T13:56:04Z`. The subject is not the previously missing quoted deadline subject. A later sync at 14:07Z evaluated 0 messages and did not add another alert. No duplicate message rows |
| Duplicate processing of that message | PASS — live for the current sync. `last_sync_evaluated` is not a new alert; the row is already stored. Automated duplicate tests also passed |
| Alert rendered in React | PASS — live. Screenshot described in section 9 |
| Pub/Sub topic, subscription, webhook, and a real notification | NOT VERIFIED |
| Watch registration and renewal | NOT VERIFIED. No stored expiration |
| Live Spam to Not spam | NOT VERIFIED in this pass. Automated test `test_spam_is_deferred_until_it_leaves_spam` passed |

## 9. Frontend routes

| Route | HTTP | Visual |
| --- | --- | --- |
| `/` | 200 | NOT VERIFIED. The browser-fetch test does not render this route |
| `/monitors` | 200 | NOT VERIFIED |
| `/gmail` | 200 | NOT VERIFIED |
| `/alerts` | 200 | PASS — live. User screenshot shows Pending Gmail alerts, including the controlled marker at 10:51:31 PM |
| `/integrations` | 200 | NOT VERIFIED |

`npx tsc --noEmit` and `npm run build` were rerun on 11 October 2026, 18:03:19–18:03:50 IST, and both exited 0. Vite 7.3.6 built `frontend/dist` in 5.66s. The Alerts route was also seen rendered: the screenshot shows the Pending list, two “Important email detected” cards, and Acknowledge and Dismiss. The mailbox address on those cards is omitted from this file. The other four routes were checked as HTTP 200 only.

## 10. Security and deployment boundary

- Browser monitor and alert routes compare `user_id` with the `sentinel_user` cookie. A mismatch or missing row is 404. Automated tests cover this. The cookie is an anonymous browser id, not an account system.
- `GET /api/internal/scheduler/monitors` rejects a missing or wrong `X-Sentinel-Scheduler` header. The loaded token is the code default `sentinel-local-scheduler` when `SCHEDULER_TOKEN` is unset. That default is not production-safe. `backend/.env` was not edited.
- Gmail tokens are encrypted before storage. This review did not print the blob or the key.
- The safe tests assert that untrusted email text and prompt-injection wording do not become instructions, and that a negative analysis does not create an alert.
- SQLite is a local file, `backend/sentinel.db`. The running API is one local process.
- WhatsApp is not configured, so notification delivery must not be described as working.
- These checks do not show production multi-tenancy, hosted isolation, or a deployed secret store.

## 11. Defects fixed

The Gmail check-time defect was fixed on 11 October 2026. A completed sync with no pending assessment now writes `last_checked_at` for enabled Gmail monitors. A pending assessment does not. Tests: `test_new_gmail_monitor_check_time_advances_when_sync_has_no_new_mail` and `test_gmail_monitor_check_time_stays_empty_when_assessment_is_pending`. The safe suite after that change was **265 passed, 0 failed, 4 deselected**, 50.43s, exit 0. No test was weakened or deleted. The 17:58 IST Groq pass and the 19:37 IST Supervisor and example.com runs did not change application code.

## 12. Remaining blockers

| Blocker | Needed for the local demonstration | Manual action |
| --- | --- | --- |
| Pub/Sub | No. Optional future scope. The verified path is local history sync about every 20 seconds | Do not create topic, subscription, or IAM changes until you explicitly accept the cloud change. Then set `GOOGLE_PUBSUB_TOPIC` and a public `GMAIL_WEBHOOK_URL` with the existing verification token, and send one real mailbox notification |
| Watch renewal | No. Optional, and only after Pub/Sub is configured | Reconnect or renew, then confirm a future `watch_expiration` and a later renewal before that time |
| WhatsApp delivery | No. Optional future scope. Not configured | Access token, phone id, and recipient are unset. Do not describe notification delivery as working |
| Live Spam then Not spam | No. Optional. Automated coverage exists | A live label change was not performed |

## 13. Claims that must not be written as completed

- The 07:52 UTC and 17:37 IST Groq runs proved a live website judgment. Both failed with HTTP 429 and remain historical.
- The 17:58 IST `run_sentinel` pass observed Supervisor tool order. Those two tests do not call `supervise_website_change`. The 19:37 IST direct call is the live Supervisor evidence.
- The 19:37 IST Supervisor call was an n8n monitor check. It was a direct function call with local text and did not write an alert.
- The two passing `run_sentinel` tests, the 265 safe-suite result, or the example.com pass means every written requirement is accepted. Pub/Sub, watch renewal, and WhatsApp remain unverified.
- Gmail Pub/Sub push delivered a notification.
- Gmail watch was registered or renewed.
- WhatsApp or another external notification was delivered.
- The previously missing quoted deadline subject was the message matched at 13:56 UTC. That match mentions a deadline and is a different subject.
- The Playwright browser-fetch pass is a visual check of the React routes, or a pass of the live Groq tests. It only rendered a local JavaScript fixture.
- The result 263 or 265 passed means every test in the repository passed. Four tests were deselected from each safe run. Groq, browser, and example.com passed in separate commands.
- Local cookie isolation is production multi-tenancy.
- The project currently lives at `C:\KLE\KLE_Projects\Sentinal`. `execute.txt` was corrected on 11 October 2026 to the Desktop repository. The KLE folder still does not exist.

## 14. Evidence

- Safe pytest, historical: ended 2026-10-11T07:52:21.799Z, 263 passed, 4 deselected, 53.62s, exit 0.
- Safe pytest, fresh before the Gmail check-time tests: 11 October 2026, 18:02:08–18:02:52 IST, 263 passed, 0 failed, 4 deselected, 42.11s, exit 0.
- Safe pytest, latest: 11 October 2026, about 18:40 IST, **265 passed, 0 failed, 4 deselected**, 50.43s, exit 0. This includes the two Gmail check-time tests and does not include the live Groq, browser, or example.com commands.
- Frontend build, historical: ended 2026-10-11T07:52:05.187Z, exit 0.
- Frontend build, fresh: 11 October 2026, 18:03:19–18:03:50 IST, `tsc` exit 0 and `npm run build` exit 0. Vite 7.3.6 built in 5.66s.
- Live Groq, historical: the two integration tests just after 07:52 UTC, exit 1, HTTP 429.
- Live Groq, 11 October 2026 about 17:37 IST: same two tests, 2 failed, 6.92s, exit 1, HTTP 429, `rate_limit_exceeded`, daily tokens about 199260 of 200000. The organization id and raw error body are intentionally omitted. Historical only.
- Live Groq, 11 October 2026, 17:58:04–17:58:21 IST: same command, **2 passed, 0 failed, 0 skipped**, 14.48s, exit 0. Model `openai/gpt-oss-20b`. Key source was `backend/.env`, with no process-environment override. The key is omitted. Grounding evidence is the passed assertions in section 7, not a stored model transcript.
- Live Supervisor, 11 October 2026, 19:37:12–19:37:26 IST: direct `supervise_website_change`, exit 0. Relevant order `analysis_agent,action_agent`. Irrelevant order `analysis_agent`. Both `fallback=False`. Alert gate true only for the relevant case. No stored alert and no external notification.
- example.com, 11 October 2026, 19:37:09–19:37:13 IST: **1 passed**, 2.15s, exit 0.
- Gmail check time: monitor `202be770` `last_checked_at` `2026-10-11T14:07:13Z`. Match and pending alert at `2026-10-11T13:56:04Z` for a deadline-related subject that is not the previously missing quoted subject. Later sync did not add a duplicate.
- Browser fetch, 11 October 2026, 17:46:52–17:46:58 IST: `.\.venv\Scripts\python.exe -m pytest -q --tb=line -rs -m browser tests/test_browser_fetch.py` from `backend/`, **1 passed**, 4.97s, exit 0. Chromium path: `%LOCALAPPDATA%\ms-playwright`. An earlier same-session run at 17:44:47 IST skipped because its browser path was a temporary directory.
- Scheduler: `GET /api/status` body with `scheduler: ok` and the four observation timestamps in section 5.
- Gmail marker: one relevant match and one pending linked alert. The Alerts screenshot shows the summary “Sentinel test email with marker received.” at 10/10/2026, 10:51:31 PM. The mailbox address is not copied here.
- Workflow file: `n8n/sentinel-scheduled-checks.json`.
- Visual evidence: user screenshot of the Alerts page, reviewed 11 October 2026. Not stored in the repository.
- Word report: the formatted original and the 18:16 IST revised copy were not overwritten. The synchronized copy is `docs\Sentinel_Agentic_AI_Project_Report_Revised_20261011_1937.docx` with PDF `docs\Sentinel_Agentic_AI_Project_Report_Revised_20261011_1937.pdf`. Contents page numbers match the rendered 15-page document. No table row crossed a page boundary. The same two files were copied to Downloads.
