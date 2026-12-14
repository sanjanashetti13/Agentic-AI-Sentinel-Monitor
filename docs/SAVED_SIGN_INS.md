# Saved sign-ins: monitoring pages behind a login

Date: 29 October 2026.

## What Sentinel can monitor

| Monitor | How it is read | Needs |
| --- | --- | --- |
| Public web page | HTTP, or headless Chromium for JavaScript pages | Nothing |
| RSS or Atom feed, direct or advertised by a page | Feed entries with titles and links | Nothing |
| **Page behind a login** (new) | Headless Chromium with your saved sign-in | A saved sign-in on the Integrations page |
| Gmail inbox | Google OAuth, read-only | Gmail connected on the Integrations page |

Alerts for listings name the new items and link to them, as described in [ITEM_LINK_ALERTS.md](ITEM_LINK_ALERTS.md).

## Gmail status

The Gmail code works. The stored Google grant expired on about 14 October. Google sent `refresh_token_expires_in` with that grant, which means the OAuth consent screen in Google Cloud is in **Testing** mode, where access expires after 7 days.

- **Quick fix:** press **Reconnect Gmail** on the Integrations page. It works for another 7 days.
- **Lasting fix:** in Google Cloud Console, open the OAuth consent screen and press **Publish app**. Google will show an "unverified app" warning during consent, because read-only Gmail is a restricted scope, and limits the app to 100 users. That is fine for a personal tool.
- The Gmail card now shows **Reconnect Gmail** and this explanation whenever access stops working.

## How saved sign-ins work

1. On **Integrations → Saved sign-ins**, enter the page you want to monitor and press **Open sign-in window**.
2. A window of your own **Chrome** (or Edge) opens on this computer, with a fresh temporary profile. **You** sign in there, including any one-time code or two-step verification.
3. Press **I've signed in**. Sentinel keeps only the browser session (cookies and local storage), encrypted, and closes the window. Closing the window yourself also keeps the session.
4. Create a monitor for a page on that site. The **Saved sign-in** choice is pre-selected when the site matches. Checks default to every 15 minutes.

Each check opens the page in a headless browser with your session. Cookies the site rotates are saved back, so the sign-in stays alive. The Analysis and Action Agents judge changes exactly as they do for public pages, and alerts carry links to new items.

**If a site refuses to sign in inside Sentinel's window** (Google sometimes says "This browser or app may not be secure"), sign in with your normal browser instead. Export that site's cookies with a cookie-export extension, then press **Import cookies file**. Sentinel reads the Netscape `cookies.txt` format, the JSON that cookie-export extensions produce, and Playwright storage state.

## Why the sign-in window uses your own Chrome or Edge

Updated 29 October 2026. The first version opened Playwright's bundled Chromium. That browser tells every site it is automated (`navigator.webdriver` is true), and Google refuses to finish a sign-in in such a browser: the Google sign-in page closes and you land back on the signed-out page, which is what happened with YouTube.

The window now starts the Chrome or Edge already installed on the computer, the way you would start it yourself, with a throw-away profile in a temporary folder. Sentinel only reads that browser's cookies and local storage; it clicks nothing, types nothing, and changes nothing about how the browser presents itself. When you press "I've signed in", or close the window, Sentinel saves the session, closes the browser, and deletes the temporary profile.

- Order: Chrome, then Edge, then Playwright's Chromium if neither is installed or neither starts.
- Set `SIGN_IN_BROWSER=chrome`, `edge` or `chromium` in `backend/.env` to force one.
- While the window is open, the browser listens for Sentinel on a local-only debugging port, which is closed with the window.
- If the backend restarts while a window is open (it does when a backend file changes in dev), nothing is left to read that window. Sentinel closes it on the next start and deletes its profile.
- The backend log records how long each window stayed open and why it ended (`Sign-in window for … closed (done|closed|timeout)`). Editing backend files while the window is open restarts the dev server and closes it, so sign in first and edit afterwards.
- A sign-in that still does not hold is reported by the check below, not hidden. Cookie import remains the last resort.

Checked live against the demo portal: Chrome opened with `navigator.webdriver` false, the demo sign-in produced the `portal_session` cookie, Sentinel captured it, and no temporary profile was left behind.

## Sentinel checks that a sign-in really works

Updated 29 October 2026. A saved sign-in used to say "Signed in" as soon as cookies were captured, even when no sign-in had happened. A real case showed it: a sign-in for a public video site held only anonymous tracking cookies, none of the site's sign-in cookies, yet the card said "Signed in", because the page opens fine for signed-out visitors too.

Now, after you press "I've signed in" (or import a cookies file, or press **Check sign-in**), Sentinel opens the page you entered with the saved session, using the same login detection as real checks. It also opens the same page with **no** sign-in and compares:

| What Sentinel sees | Shown as |
| --- | --- |
| The page is blocked or redirects to a login when signed out, but opens with your session | **Signed in** |
| The signed-out page has a Sign in button and yours does not | **Signed in** |
| The page labels an account ("Account: …", "Signed in as …", "Welcome back, …") | **Signed in as …** with that account |
| Both visits show the Sign in button | **Sign-in required**, "you do not appear to be signed in", with advice |
| The page opens but is identical for everyone | **Opens, not confirmed**, with a note |
| It redirects to a sign-in page or shows a login wall | **Sign-in required**, with the reason |

An address that merely appears somewhere in the page text is never shown as your account, because it could be anyone's. If the page does not label an account, the card says so instead of guessing.

**Enter the page you want to monitor once you are signed in, not the login page.** The card now says so.

If Google (or another site) refuses to sign in inside Sentinel's window, the check reports "you do not appear to be signed in" instead of pretending. Sign in with your normal browser, export that site's cookies with a cookie-export extension, and use **Import cookies**. A sign-in window or check that was running when Sentinel restarted is shown as interrupted, not as in progress forever.

## When a sign-in expires

- A check that lands on the site's sign-in page, is redirected there, or gets HTTP 401 or 403 marks the sign-in **Sign-in required**.
- You get **one** alert: "Sign-in required for …".
- Every monitor using that sign-in is paused. Sentinel does not keep visiting with a dead session, and it never tries to sign in for you.
- Press **Sign in again** (on the Integrations page or in the monitor's details), or import fresh cookies. Checks resume and compare against the last good snapshot. Anything that changed while you were signed out is still caught.

## Which sites work

| Kind of site | Expectation |
| --- | --- |
| Plain username and password portals: college ERP, results, LMS, job portals | Works well. Sessions usually last days to weeks. |
| "Sign in with Google or Microsoft" sites | Works after you sign in. If Google refuses inside the window, use cookie import. |
| Social networks: LinkedIn, Reddit, Instagram, X | Mechanism is the same, but these sites detect reused sessions and may sign them out or flag the account. LinkedIn and Reddit mostly work; Instagram and X are flaky. Use a long check interval. |

## What Sentinel will not do

It will not store or type your password, solve a CAPTCHA or one-time code, automate a Google or Microsoft sign-in, or hide its automation from a site's bot detection. If a site refuses the reused session, the monitor says so.

## Privacy

- A saved session is access to your account. It is encrypted at rest with `GOOGLE_TOKEN_ENCRYPTION_KEY` from `backend/.env`, never sent to the frontend, and wiped when you press **Remove**.
- Text from signed-in pages is sent to the AI model provider (Groq) to judge changes, as with any monitored page.
- The sign-in window only opens on the computer running the backend. On a server without a screen, set `ENABLE_INTERACTIVE_LOGIN=false` and use cookie import.

## Verified on 29 October 2026

All of this ran live against the local demo portal, through n8n, a real headless browser and the live Groq models:

| Step | Result |
| --- | --- |
| Signed-in baseline | Read the notice board ("Welcome back, student"), not the sign-in page |
| New notice posted | Alert in about 21 s, linking the new notice |
| Portal ended all sessions | Sign-in marked expired, one "Sign-in required" alert, monitor paused, no further checks or alerts over 30 s |
| Placement notice posted while signed out, then re-signed in | Checks resumed; the first one alerted on the placement notice with its link |
| Sign-in window | Opened on this PC from the backend; finishing without signing in was correctly refused |

Tests: 259 passed, including 11 new ones in `backend/tests/test_browser_sessions.py`. Frontend typecheck and production build passed.

## Rehearse it yourself with the demo portal

Start the demo server with `.\backend\.venv\Scripts\python.exe .\demo\serve.py`.

1. On Integrations, enter `http://127.0.0.1:8765/portal/notices` and press **Open sign-in window**. Sign in with the demo account shown on the page, then press **I've signed in**.
2. Create a monitor for the same address with the goal "Tell me when a new notice about exams or placements is posted", and set it to check every 10 seconds.
3. Open `http://127.0.0.1:8765/portal/post` to publish a notice. An alert with its link follows.
4. Open `http://127.0.0.1:8765/portal/logout-all` to end every session. Expect "Sign-in required" and paused checks.
5. Press **Sign in again**, sign in, and checks resume. `/portal/reset` restores the demo.
