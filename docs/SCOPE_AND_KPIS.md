# Sentinel: scope, limits and KPIs

Date: 29 October 2026.

## Context

This is the honest scope of Sentinel as the code stands, for defining KPIs. It covers what works, what does not, and what saved sign-ins can do.

## 1. What Sentinel is

A watcher. You give it one link and a goal in plain language. On a schedule (n8n, every 10 s tick) it reads that link, and AI agents (Groq `openai/gpt-oss-20b`, via Strands) decide whether anything changed **that matters for your goal**. If so, it raises an alert that names the new items and links to them.

What is agentic, really:
- **Planning Agent:** reads the goal and picks the source: page, RSS/Atom feed, or Gmail.
- **Monitoring Agent:** picks plain HTTP or a real browser per site; detects blocks (login wall, CAPTCHA, paywall, 403, rate limits) and reports them rather than bypassing.
- **Scope Agent:** on the first check, picks which sections of the page your goal is about, then sticks to them. This is what stops the viewer-clip alerts.
- **Analysis Agent:** judges whether the change matters for the goal and picks which new items to link. It is never allowed to invent a link.
- **Action Agent:** writes the alert.

What is **not** agentic: the agents never click, scroll, type, open menus, or move from page to page. Each check is **one snapshot of one URL**.

## 2. Tasks that work

| Task | Example | Confidence |
| --- | --- | --- |
| New uploads on a YouTube channel | "Tell me when this channel uploads a video about LLMs" | High: uses the channel feed, links each video, ignores clips |
| New papers or posts on a listing page | Hugging Face papers, arXiv lists, blogs, news sections | High: tested; links come only from the page |
| Any RSS or Atom feed | Blogs, release notes, podcasts | High |
| Changes on a public static page | Results, notice boards, pricing, docs | High |
| JavaScript-heavy public pages | SPA sites rendered in headless Chromium | Medium: works when the content renders without interaction |
| Gmail: alert on matching emails | "Tell me when my professor emails about the exam" | High once connected. The grant is currently expired (Testing-mode OAuth, 7 days). Reconnect or publish the OAuth app |
| One page behind a login (saved sign-in) | College ERP notices, results, LMS announcements, job portal "my applications" | Medium-high on plain portals: demo portal verified end to end, including expiry and re-sign-in |

## 3. Tasks that do not work

| Task | Why |
| --- | --- |
| "Tell me if person X messages me on Instagram / WhatsApp / LinkedIn" | Needs navigating and opening threads; one snapshot of the inbox rarely shows enough, and these sites fight reused sessions |
| Anything needing clicks, scrolling, filters, "load more", or pagination | No interaction at all |
| Exploring a site to find where the information lives | You must give the exact URL |
| Pages behind CAPTCHA, bot walls, paywalls | Detected and reported by design, never bypassed |
| Real-time alerts | Public pages are checked every 90 s, signed-in pages every 15 min; feeds lag a few minutes |
| Content inside videos, images, or PDFs | Only page text, titles, and descriptions are judged |
| Acting for you (reply, apply, buy, post) | Read-only by design |
| Heavy scale | Groq free-tier rate limits cap how many judgments run per minute |

## 4. Saved sign-ins: what they actually can do

**Can:**
- Keep you signed in to a site and read **one exact page** there on a schedule, with the same agents and alerts as public pages.
- Confirm a sign-in works by comparing the page with a signed-out visit, and show the account when the page names it.
- Detect expiry, send **one** "Sign-in required" alert, pause the monitor, and resume after you sign in again without missing changes.
- Sign in through your own Chrome or Edge, which Google and Instagram accept. Cookie import is the fallback.

**Cannot:**
- Navigate inside the site (no clicking to Messages, opening a thread, or changing a filter).
- Survive long on social networks. Instagram and X detect reused sessions; LinkedIn and Reddit are mixed.
- Be used on a server without a screen. Cookie import only.

**Where it is genuinely useful:** a page you can bookmark that changes and is behind a login. Examples are a college portal notice board, results page, LMS course announcements, assignment list, a job portal's application status, and a bank or utility "latest statement" page. For a 7th-semester student, the college portals are a real use case.

**Where it is not:** social media messages and feeds.

## 5. Suggested KPIs (measurable today)

| KPI | How to measure | Target to state |
| --- | --- | --- |
| Detection rate (recall) | Planted changes on the demo pages (`/papers`, `/channel`, `/hub`, `/portal/post`) that produced an alert | ≥ 95 % |
| False alert rate | Alerts for irrelevant changes (counters, ads, rotating clips) over a test window | ≤ 5 % |
| Link accuracy | Alerts whose links point at the correct new item | ≥ 95 %, with 0 invented links |
| Alert latency | Time from change to alert at a 10 s interval (observed about 21 s) | ≤ 60 s locally; ≤ one check interval in production |
| Block honesty | Blocked or login-walled pages reported as blocked, never as "no change" | 100 % |
| Session expiry handling | Expired sign-in yields exactly 1 alert and a paused monitor | 100 % |
| Sign-in verification correctness | Signed-out captures reported as not signed in | 100 % on the tested cases |
| Agent cost per check | Model calls per check (unchanged pages skip the model via hash) | Report the average |
| Regression suite | Backend tests passing | 300 / 300, excluding the live Groq tests when rate-limited |

## 6. Recommendation on saved sign-ins

**Keep it, but describe it narrowly:** "monitor one page behind a login on portals." Leave social messaging out of the KPIs and the pitch. Removing it would drop the college-portal use case, which is the strongest real-world story for this project. The sign-in-protected KPIs above (expiry handling, verification correctness) also showcase the agentic, honest-failure behaviour well.

## Verification of the KPIs

Run the demo scenarios with `demo/serve.py` (`/papers`, `/channel`, `/hub`, `/portal`), plant changes, and record alerts, links and timings against the targets above.
