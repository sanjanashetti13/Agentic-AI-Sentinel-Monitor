# Sentinel security measures

Date: 17 November 2026.

Sentinel runs on your own computer, but the Cloudflare tunnel puts its API on the internet, so it ships with these basic protections. The measures marked **new** were added on 17 November; the others existed already.

| Area | Measure |
| --- | --- |
| Identity | Each browser gets an HMAC-signed `sentinel_user` cookie (HttpOnly, SameSite, Secure over HTTPS). A tampered cookie is ignored. Every monitor, alert and saved sign-in is only visible to its owner; others get 404. |
| Secrets at rest | Gmail tokens and saved sign-in cookies are encrypted (Fernet) with `GOOGLE_TOKEN_ENCRYPTION_KEY`. Cookies and tokens are never sent to the frontend. |
| Internal endpoints | The n8n scheduler endpoint needs the `X-Sentinel-Scheduler` token, compared in constant time. The Gmail webhook needs its own token. |
| CORS | Only the configured frontend origins (`CORS_ORIGINS`) may call the API from a browser. |
| **Security headers** (new) | Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, a restrictive `Permissions-Policy` and `Cross-Origin-Opener-Policy`; JSON responses also get `Content-Security-Policy: default-src 'none'`. |
| **Rate limiting** (new) | Requests that change data (POST, PUT, PATCH, DELETE) are limited to 60 per minute per client, using Cloudflare's `CF-Connecting-IP` behind the tunnel. Excess requests get HTTP 429 with `Retry-After`. Scheduler and webhook calls carry their own tokens and are not limited. |
| **Request size** (new) | Request bodies over 2 MB are refused with HTTP 413. Goals are capped at 2,000 characters, URLs at 2,048, sign-in labels at 120. |
| **Unsafe URLs** (new) | Monitors and sign-ins may not target link-local, cloud-metadata (`169.254.169.254`), multicast or unspecified addresses (SSRF protection). Setting `BLOCK_PRIVATE_NETWORK_URLS=true` also blocks private and loopback addresses; it is off by default so the local demo pages work. |
| **Default-secret warnings** (new) | At start-up the backend logs a `[Security]` warning when `SCHEDULER_TOKEN`, `GOOGLE_TOKEN_ENCRYPTION_KEY` or `SESSION_SECRET` is still the built-in default or empty. |
| Errors | Unexpected errors return a generic message; details go only to the server log. |
| Agent safety | Agents never type passwords, solve CAPTCHAs, bypass bot walls or invent links; alert links must come from the page itself. |

## Before exposing Sentinel beyond your own computer

1. Set your own `SCHEDULER_TOKEN` in `backend/.env` and the same value in the n8n workflow header.
2. Set a long random `SESSION_SECRET` and `GOOGLE_TOKEN_ENCRYPTION_KEY`. Changing the encryption key makes existing saved sign-ins and Gmail tokens unreadable, so reconnect them afterwards.
3. Set `BLOCK_PRIVATE_NETWORK_URLS=true` if other people can create monitors.

Tests: `backend/tests/test_security.py`.
