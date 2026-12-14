# Review-day runbook

## Start everything

From the project folder, in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\start-sentinel.ps1
```

The script starts Docker and n8n (importing and activating the 10-second scheduled-check workflow), then opens one window each for the backend, the frontend and the demo pages. It skips anything already running and ends with an OK or FAIL line per part. Open http://localhost:5173.

Starting by hand instead, one terminal each:

| Part | Folder | Command |
| --- | --- | --- |
| n8n | `n8n` | `.\ensure-workflow.ps1` (Docker Desktop must be running) |
| Backend | `backend` | `.\start.ps1` |
| Frontend | `frontend` | `npm run dev` |
| Demo pages | project folder | `.\backend\.venv\Scripts\python.exe .\demo\serve.py` |

## Before the demo (only you can do these)

1. **Reconnect Gmail.** The Google consent screen is in Testing mode, so access expires after 7 days. Integrations page → **Reconnect Gmail**.
2. **Cloudflare tunnel** (only needed for Gmail push; the 10-second Gmail check works without it). Easiest: `powershell -ExecutionPolicy Bypass -File .\start-sentinel.ps1 -Tunnel` opens the tunnel window and writes the new link into `backend/.env` for you. By hand:
   ```powershell
   & "C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --url http://127.0.0.1:8000
   ```
   Keep that window open. Copy the `https://….trycloudflare.com` link it prints, then:
   - set `GMAIL_WEBHOOK_URL=<link>/api/webhooks/gmail?token=<existing token>` in `backend/.env` (the backend restarts by itself);
   - in Google Cloud Console → Pub/Sub → Subscriptions, edit the push subscription and set the same URL;
   - check `<link>/health` returns `{"status":"ok"}`.
3. **Free the AI quota.** Pause monitors you will not show (for example the Hugging Face and CaseOh monitors). Groq's free tier limits tokens per minute; busy monitors delay judgments.
4. Reset the demo pages: open http://127.0.0.1:8765/reset and http://127.0.0.1:8765/portal/reset.

## If something goes wrong

| Symptom | Fix |
| --- | --- |
| Dashboard says the scheduler is stale | In `n8n`, run `.\ensure-workflow.ps1` again. |
| Backend window closed or `/health` fails | In `backend`, run `.\start.ps1`. |
| Alerts are slow, log says `rate_limited` | Groq quota. Pause other monitors; the change is kept and judged on a later check. |
| Gmail shows "Reconnect" | Press **Reconnect Gmail**. |
| Sign-in window closes itself | Don't edit backend files while it is open (the dev server restarts). Open it again. |
| n8n editor asks for a password you forgot | `docker exec -it n8n-n8n-1 n8n user-management:reset`, then create a new owner. Workflows are kept. |

## Stop everything

Close the backend, frontend and demo windows, and run `docker stop n8n-n8n-1`.
