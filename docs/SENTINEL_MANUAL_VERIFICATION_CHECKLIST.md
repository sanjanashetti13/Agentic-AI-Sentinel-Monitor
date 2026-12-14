# Sentinel manual verification checklist

Only steps that this audit could not finish are listed. Do not send personal mail contents, tokens, or API keys back into the repository.

The commands assume the repository that was actually audited:

`c:\KLE\KLE_Projects\agentic_ai_sentinal\agentic_ai_sentinal`

`execute.txt` was corrected on 11 October 2026 to this Desktop repository. `C:\KLE\KLE_Projects\Sentinal` still does not exist.

## 1. Live Groq integration tests — done

Rerun on 11 October 2026, 17:58:04–17:58:21 IST. From `backend/`:

`.\.venv\Scripts\python.exe -m pytest -q --tb=line -m integration tests/test_sentinel_agent_integration.py`

Result: **2 passed, 0 failed, 0 skipped**, 14.48s, exit 0. Model `openai/gpt-oss-20b`. The 07:52 UTC and 17:37 IST HTTP 429 failures remain historical. This command does not prove Supervisor tool order. That order was checked separately at 19:37 IST.

## 1a. Live Supervisor tool order — done

On 11 October 2026, 19:37:12–19:37:26 IST, `supervise_website_change` was called directly with local text and model `openai/gpt-oss-20b`. A relevant deadline change invoked `analysis_agent` then `action_agent`, with `fallback=False`, and the alert gate was true. An irrelevant timestamp change invoked only `analysis_agent`, with `fallback=False`, and the alert gate was false. No alert was stored and no external notification was sent. This was not an n8n monitor check. Scripted tests remain separate regression coverage.

## 1b. example.com network test — done

On 11 October 2026, 19:37:09–19:37:13 IST, from `backend/`:

`.\.venv\Scripts\python.exe -m pytest -q --tb=line tests/test_real_website_monitoring.py::test_live_public_webpage_returns_readable_text`

Result: **1 passed**, 2.15s, exit 0.

## 1c. Gmail last-check time — done

A completed Gmail sync now writes `last_checked_at` for enabled Gmail monitors. A pending assessment does not. The safe suite after the fix was **265 passed, 0 failed, 4 deselected**, 50.43s, exit 0. Monitor `202be770` was checked at `2026-10-11T14:07:13Z`. A deadline-related message matched that monitor at `2026-10-11T13:56:04Z` and has one pending alert. That subject is not the previously missing quoted deadline subject. A later sync did not create a duplicate.

## 2. Alerts page visual check — done

Reviewed on 11 October 2026. The Alerts page Pending section shows “Important email detected” at 10/10/2026, 10:51:31 PM, with the summary “Sentinel test email with marker received.” and a Gmail source line. Acknowledge and Dismiss are visible. This item is closed.

## 2a. Playwright browser-fetch test — done

Rerun on 11 October 2026, 17:46:52–17:46:58 IST. From `backend/`:

`.\.venv\Scripts\python.exe -m pytest -q --tb=line -rs -m browser tests/test_browser_fetch.py`

Result: **1 passed**, 4.97s, exit 0. Chromium was already installed under `%LOCALAPPDATA%\ms-playwright`. This checks a local JavaScript page. It does not pass the live Groq tests, and it does not visually verify the React routes.

## 3. Gmail Pub/Sub — optional, not required for the local demonstration

- Account/service: Google Cloud project that owns the existing OAuth client, plus a public HTTPS URL that can reach this API.
- Why: `GOOGLE_PUBSUB_TOPIC` and `GMAIL_WEBHOOK_URL` are empty. This audit did not create a topic, subscription, or IAM binding.
- Steps, only after you decide to pay for or enable those resources:
  1. Create or reuse a Pub/Sub topic and a push subscription aimed at `POST /api/webhooks/gmail` with the existing verification token.
  2. Put the topic name and webhook URL in `backend/.env`. Do not commit that file.
  3. Restart the API.
  4. Send one new test message to the connected account.
  5. Confirm the API log shows the webhook, not only the 20-second local sync.
- Expected result: one authenticated push arrives and the local sync still runs. The 20-second sync must stay in place.
- Evidence to keep: a log line that names the webhook route and a non-secret result category. Do not copy the notification body or the verification token.

## 4. Watch registration and renewal — optional, not required for the local demonstration

- Account/service: the same Gmail connection, after step 3.
- Why: the stored connection has no watch expiration, and renewal does nothing while the topic is empty.
- Steps:
  1. Reconnect Gmail from `http://localhost:5173/integrations`, or call the existing renew path after the topic is set.
  2. Confirm the connection status shows a future watch expiration.
  3. Before that expiration, confirm a later renewal writes a new expiration without deleting monitors or processed-message history.
- Expected result: two different future expirations, the second later than the first.
- Evidence to keep: the two expiration timestamps and the status string. Do not copy tokens.

## 5. Optional live Spam then Not spam check

This is optional future evidence. It is not required for the local demonstration. Automated test `test_spam_is_deferred_until_it_leaves_spam` passed.

- Account/service: the connected Gmail account.
- Why: the automated test covers this with fake Gmail responses. A live label change was not performed in this audit.
- Steps:
  1. Send a message whose subject contains a new marker, such as `SENTINEL-CHECK-SPAM-20261011`.
  2. If Gmail puts it in Spam, leave it there for one 20-second sync and confirm no new alert.
  3. Choose Not spam.
  4. Wait one more sync.
- Expected result: no alert while it stays in Spam, then one alert after it reaches the Inbox, and no second alert on the following sync.
- Evidence to keep: alert count before, after the Spam sync, and after Not spam. Do not copy the message body.

## 6. WhatsApp delivery — optional, not configured

Not required for the local demonstration. Access token, phone id, and recipient are unset. Do not describe WhatsApp delivery as working.
