# Sentinel Gmail verification plan

Date: 12 October 2026, inspection about 00:00–00:04 IST.

WhatsApp is out of scope. The Word report and PDF were not changed. No API keys, OAuth secrets, refresh tokens, access tokens, or webhook tokens are recorded here.

## Phase 1 — What is already configured

- Google OAuth client id and client secret are present in `backend/.env`. The redirect URI is `http://127.0.0.1:8000/...` (local callback).
- `GOOGLE_PUBSUB_VERIFICATION_TOKEN` is set (32 characters). Its value is not recorded.
- One Gmail connection is stored. Status `CONNECTED`. `watch_expiration` is empty. A history cursor is stored. Last local sync observed at `2026-10-11T18:29:55Z`, evaluated 0, no error. Connected since `2026-10-10T11:56:42Z`.
- Three enabled Gmail monitors. Their last check time matches that sync. 25 processed-message rows and 3 matches are stored.
- The backend on port 8000 was healthy during inspection. The 20-second local history loop is the path that is actually running.
- `cloudflared` is installed at `C:\Program Files (x86)\cloudflared\cloudflared.exe`. It was not running a tunnel for this check.
- Webhook authentication fails closed: a missing, empty, or wrong token returns HTTP 401. Automated coverage: `test_webhook_rejects_when_verification_token_is_unset` and `test_invalid_webhook_event`.
- Spam and Trash messages are not marked processed. A later Inbox label change can still be evaluated. Automated coverage already includes a Spam-to-Inbox history fixture. That is not a live result.
- Duplicate delivery of the same message does not create a second alert in the automated webhook test.

## Missing configuration

- `gcloud` is not on PATH, so this machine cannot list topics, subscriptions, IAM, or API enablement.
- `GOOGLE_PUBSUB_TOPIC` is empty.
- `GMAIL_WEBHOOK_URL` is empty. `PUBLIC_BASE_URL` is `http://127.0.0.1:8000`, which Google Pub/Sub cannot reach.
- No push subscription or publisher grant could be inspected.
- No Gmail watch is registered. Status is local sync, not `WATCH_ACTIVE`. `watch_registered` is false while expiration is empty.

## Implemented but untested on the live account

- `users.watch` / `users.stop` in `GmailClient.start_watch`.
- Watch registration during OAuth only when a topic is already set.
- History list with `messageAdded`, `labelAdded`, and `labelRemoved`, without an Inbox label filter, with pagination.
- Pub/Sub payload decode and account lookup by email.
- Local 20-second history sync, cursor hold while a message is pending, and stale-cursor recovery.

## Code defects fixed in this pass

1. **Watch renewal replaced the history cursor.** `users.watch` returns the mailbox’s current history ID. Storing that over an existing cursor skips events that have not been synced. Renewal now keeps the stored cursor and updates expiration and `WATCH_ACTIVE`. If no cursor exists yet, the watch history ID is stored. A failed `start_watch` raises before the row is updated.
2. **Nothing renewed a watch on the local loop.** Renewal ran only when the status API saw an already expired watch, or when a webhook arrived inside 24 hours. A connection with no expiration never registered a watch after the topic was added. The existing mailbox loop now calls `renew_due_watches` first. An empty topic does nothing. A missing expiration, or one inside 24 hours, renews. A failure waits 30 minutes and does not change the cursor. This does not change the 20-second sync interval.
3. **A failed push sync was acknowledged.** `process_history` can return `gmail_api_failure` after saving `ERROR` and keeping the cursor. The webhook returned HTTP 200, so Pub/Sub would not retry. The route now returns HTTP 502 for any result other than `ok` or `not_connected`. Invalid tokens still return 401. Messages are not marked processed by that failure.

Regression tests added in `backend/tests/test_gmail.py`:

- `test_renew_watch_keeps_the_history_cursor`
- `test_renew_watch_failure_does_not_change_sync_state`
- `test_due_watch_renewal_skips_a_fresh_watch_and_retries_later`
- `test_webhook_sync_failure_is_not_acknowledged`

Gmail tests: **54 passed**, 13.20s, exit 0, started `2026-10-12T00:02:27+05:30`.

Safe suite, from `backend`:

```text
.\.venv\Scripts\python.exe -m pytest -q --tb=line -m "not network and not browser and not integration"
```

Started `2026-10-12T00:03:04+05:30`, ended `2026-10-12T00:03:58+05:30`. **272 passed, 0 failed, 4 deselected, 51.84s, exit 0.** The four new tests are inside that 272. Frontend files were not changed.

## Actions that need you

Live Pub/Sub delivery, a real watch, and a live Spam-to-Inbox move cannot be completed from this machine until the steps below are done. Do not paste the verification token, OAuth secret, or refresh token into chat.

1. In Google Cloud, on the same project as the existing OAuth client, enable the Gmail API and Pub/Sub API if they are not already enabled.
2. Reuse one Pub/Sub topic if you already created one. Otherwise create one topic. Do not create a second topic for the same watch.
3. Grant `gmail-api-push@system.gserviceaccount.com` the Pub/Sub Publisher role on that topic.
4. In a separate terminal, keep this tunnel running:

```text
& "C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --url http://127.0.0.1:8000
```

5. Copy the `https://....trycloudflare.com` host. In `backend/.env` only, set:

- `GOOGLE_PUBSUB_TOPIC` to `projects/<project>/topics/<topic>`
- `GMAIL_WEBHOOK_URL` to `https://<tunnel-host>/api/webhooks/gmail?token=` plus the token already stored as `GOOGLE_PUBSUB_VERIFICATION_TOKEN`

Do not change the OAuth redirect URI. Do not commit `.env`.

6. Create one push subscription on that topic. The push endpoint must be the same `GMAIL_WEBHOOK_URL`, including the `token` query parameter. Set the acknowledgement deadline to at least 30 seconds. Do not add a second subscription to the same endpoint.
7. Restart the backend with `backend\start.ps1` so the process reloads `.env`. Leave the 20-second local sync running. After restart, because this connection has no watch expiration, the loop will call Gmail `users.watch` once. Tell me when the tunnel is up and the backend has restarted. I can then read the stored expiration and whether a webhook request arrived, without printing secrets.

## Phase 3 and 4 — Live results

| Test | Result |
| --- | --- |
| A. Real Pub/Sub push delivery | **PASS** |
| B. Watch registration | **PASS** for the initial `users.watch` call. Renewal at expiry was not observed. |
| C. Live Spam-to-Inbox transition | **PARTIAL** — Spam and Not spam each produced a real push and advanced the cursor. This message was already processed, so neither label was read and it was not evaluated again. |

### Test A — Pub/Sub push

**PASS** at `2026-10-11T19:18:04Z` (00:48 IST).

Two `POST /api/webhooks/gmail` requests arrived from `192.178.15.166` and `192.178.15.161`. Those are not the earlier local or tunnel authentication probes. Both returned HTTP 200. The token is not copied here.

The first delivery ran history sync with 1 history record, evaluated 1 message, matched 0, created 0 alerts, and advanced the cursor. The second delivery saw 3 history records, evaluated 0, created 0 alerts, and advanced the cursor again. The following local sync saw 0 history records.

The only new processed message is `1a12c6677ddb2255`, with one processed row and no match row. Alert count did not increase. The message was evaluated and was not relevant to the stored goals, so no alert was expected. The subject was not read. Timing is the basis for treating this id as the test message.

Configured topic: `projects/stone-booking-508113-f2/topics/sentinel-gmail`. Configured push host: `trackbacks-versus-circles-sensors.trycloudflare.com`, path `/api/webhooks/gmail`, with a token query parameter that matches `GOOGLE_PUBSUB_VERIFICATION_TOKEN`. The token is not recorded here.

`gcloud` is not installed and there are no application-default credentials, so subscription `sentinel-gmail-push` could not be read from this machine. Its topic and endpoint were not confirmed against Google Cloud.

Webhook authentication, using an unknown account so no mailbox sync ran:

| Request | Result |
| --- | --- |
| Local, missing token | HTTP 401 `invalid_webhook` |
| Local, wrong token | HTTP 401 `invalid_webhook` |
| Local, configured token | HTTP 200 `not_connected` |
| Tunnel, missing token | HTTP 401 `invalid_webhook` |
| Tunnel, wrong token | HTTP 401 `invalid_webhook` |
| Tunnel, configured URL | HTTP 200 `not_connected` |

The six authentication probes above were earlier and are separate from the two Google deliveries. Subscription `sentinel-gmail-push` was not read with `gcloud`; its topic and endpoint were confirmed by the operator. The access log includes the query string, so the local console contains the token; it is not copied here.

### Test B — Watch registration and renewal

**PASS** for initial registration. After the backend restart at `2026-10-11T19:00:48Z`, the stored connection became `WATCH_ACTIVE` with expiration `2026-10-18T19:00:54.978000+00:00`. The history cursor remained set and there was no error. That expiration is about seven days, which is Gmail’s normal watch lifetime. A later renewal before that expiry, and the scheduler at natural expiry, have not been observed.

### Test C — Spam-to-Inbox

**PARTIAL** at `2026-10-11T19:25:13Z`.

One `POST /api/webhooks/gmail` arrived from `35.243.22.66` and returned HTTP 200. It is not one of the earlier authentication probes. History sync saw 4 records, 16 unique candidates, evaluated 0, created 0 alerts, and advanced the cursor from `93883` to `93952`. The following local sync saw 0 history records.

Message `1a12c6677ddb2255` still has one processed row from `2026-10-11T19:18:04Z` and no match row. Processed-message count stayed 26. Alert count stayed 6. There is no `reason=spam` log, because an already processed id is skipped before its labels are read.

The Not spam return was observed at `2026-10-11T19:27:49Z`. One `POST /api/webhooks/gmail` arrived from `35.243.22.66` and returned HTTP 200. History sync saw 3 records, 15 unique candidates, evaluated 0, created 0 alerts, and advanced the cursor from `93952` to `94009`. The following local sync saw 0 history records.

The same message still has one processed row from `2026-10-11T19:18:04Z`. Its labels were not fetched. Processed-message count stayed 26. Alert count stayed 6.

The automated fixture still shows the intended path: a Spam message left unprocessed, then one Inbox evaluation after it leaves Spam. That path was not exercised by this already processed message.

## Remaining blocker

The stored watch expires at `2026-10-18T19:00:54Z`. Renewal runs only when expiration is missing or inside 24 hours, so the live call is not due until about `2026-10-17T19:00:54Z`. Calling it now would change the stored expiration. The unit tests already cover keeping the history cursor and skipping a fresh watch. A live renewal has not been observed. The live Spam-to-Inbox evaluation still needs a message that Sentinel has not already marked processed.
