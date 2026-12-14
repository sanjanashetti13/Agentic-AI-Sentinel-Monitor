# Alerts with links to the new items

Date: 29 October 2026. When a monitored listing gains a new item that matches your goal, such as a paper, a video or a post, the alert now names that item and links to it. Nothing in the code is specific to any website.

## Verified live today

| Source | Goal | What the alert linked | What the agent left out |
| --- | --- | --- | --- |
| `https://huggingface.co/papers`, your existing monitor | "Tell me if any papers are uploaded related to LLMs" | DTCA (diffusion language models) and TAO (LLM-based agentic serving), each to its `/papers/<id>` page | The three new papers on audio-visual speech, video generation and embodied policy |
| Demo paper listing, `/papers` | "new research papers about LLMs or language models" | "Retrieval-Augmented Reasoning in Large Language Models" | "Protein Folding with Diffusion Priors", published at the same moment |
| Demo channel, `/channel` | "when this channel uploads a new video" | "Attention explained from scratch", to its watch URL | Nothing to exclude |

All three ran through n8n, the Supervisor, the Analysis Agent and the Action Agent on Groq, with no stand-ins. The Planning Agent chose the channel's RSS feed itself and explained why in its own words.

## Who decides what

| Step | Decided by | How |
| --- | --- | --- |
| Feed or page | **Planning Agent**, when the page offers both | It reads the goal and the available capabilities. Python only rejects a choice the source doesn't offer. |
| Whether the change is relevant, and which items | **Analysis Agent** | Its instructions gained one field, `new_item_links`. It picks the items that satisfy your goal from a SOURCE LINKS list of the links that appear in the changed text. |
| Alert or not | **Action Agent**, plus the existing alert gate | Unchanged |
| Can a link be invented? | Python, deterministically | Every link must exist in the link catalog of the page or feed that was just read. An invented URL is dropped. |
| Fallback if the agent names no link | Python, deterministically | Only catalog items that are newly present and that the agent itself mentioned in its summary or changed items are attached. Otherwise the alert has no item links and still names the source page. |

## What changed in the code

- **Link catalog.**
  - Of all anchors pointing at the same URL, the label with the most letters wins. Hugging Face now gives the paper titles instead of "View paper", and YouTube gives video titles instead of durations such as "10:43".
  - Sign-in links such as `/ServiceLogin` are dropped.
  - RSS and Atom entries produce catalog lines too.
  - Code is in `backend/app/tools/page_extract.py`, `backend/app/tools/item_links.py` and `backend/app/tools/source_capabilities.py`.
- **Label matching survives diffing.** Large pages reach the agent as lowercase word tokens without punctuation. Labels are now matched as token sequences as well as raw text, so SOURCE LINKS is no longer empty on big listing pages.
- **Agent output.** `MeaningfulChangeAssessment.new_item_links` was added, with lenient parsing of model output. It is merged across batches and grounded before any alert is made (`backend/app/services/monitoring.py`).
- **Delivery.** A new `alerts.links` column. The notification reads "summary · New: title — url; … · Source: page", and WhatsApp gets the same text when configured. The Alerts page and the "Check now" result show a clickable "New items" list. Only http and https links are clickable, and they open in a new tab with `rel="noopener noreferrer"`.
- **YouTube special case removed.**
  - The youtube.com branch, the `youtube_feed` capability and `backend/app/tools/youtube_source.py` are gone.
  - A YouTube channel is now handled like any page that advertises a feed.
  - YouTube's feed endpoint currently returns 404 or 500 for every channel tested, including the uploads-playlist URL the old adapter fell back to. When the feed fails, the monitor switches to the rendered page and stays there.
  - A saved plan that still says `youtube_feed` is re-planned automatically.
- **Sticky fallback and safe format switches.** If the planned method fails and the fallback works, the plan swaps permanently. If a monitor starts reading a feed instead of a page, or the reverse, it stores a new baseline instead of reporting "everything changed". This is tracked in the new `monitors.snapshot_method` column.
- **Stale queues collapse.** More than 24 unfinished judgments, or any older than 24 hours, are marked `superseded`, and the stored snapshot is compared with the current page instead. Your Hugging Face monitor had 292 items queued since 21 October. It collapsed to one fresh comparison and alerted within two checks.
- **Counter noise.** Subscribers, members, stars, forks, watchers and similar tallies with K, M or B suffixes, such as "8.73M subscribers", no longer count as content changes.

## Which links work

| Kind of link | Works? | Notes |
| --- | --- | --- |
| A public listing page with item links: paper lists, blogs, news, job boards, release pages, notice boards | Yes | Example: Hugging Face Papers, which gave 5 of 5 titled paper links in the live probe. |
| A page that advertises an RSS or Atom feed, or a direct feed URL | Yes | The Planning Agent decides between the feed and the page from your goal. |
| A YouTube channel | Yes, through the rendered page | Link the Videos tab, `https://www.youtube.com/@name/videos`. It gave 29 titled video links in the live probe. The channel home page mixes shelves and posts. |
| A JavaScript-only page | Usually | It needs to render in headless Chromium, and it is read once the network settles. |
| A page behind login, CAPTCHA, a bot wall or a paywall | No | Reported as blocked. Sentinel never bypasses these. |
| Content that appears only after scrolling, clicking or "load more" | No | Only the first rendered view is read. |
| Very long pages | Partly | Only the first 24,000 characters are read. |

## Limits to know

- **Groq's free tier throttles judgments.** Several changes at once can wait 3 minutes or more as "pending". They are retried, never dropped, and never turned into a guessed verdict.
- **The agent's summary sentence is model-written prose.** In one live test it wrote "https" for an http link. The clickable links and the "New:" list always come from the verified catalog.
- **Item links need the item's title to appear as link text** somewhere on the page or in the feed. A listing whose items have no links produces an alert without item links.
- **Short titles are matched only when they are new.** Titles under 12 characters, such as a video called "Test1321", are matched as whole words and only when they were not on the page before. This keeps constant navigation labels like "Home" or "Sign in" out. Pure numbers and durations such as "1:01" are never treated as titles. This was fixed on 29 October 2026, after a real channel alert arrived without its video link.

## Clips, shorts and recommendations no longer raise "new video" alerts

Date: 29 October 2026. A channel home page is a mix of shelves: **Videos** (the channel's own uploads), **Shorts**, **Featured**, and **Top community clips** (viewer-made clips of old videos, each credited "Clipped by …", which rotate on every visit). Sentinel used to flatten the page into text, so the agent could not see which shelf an item came from and alerted on clips as if they were new uploads.

Three generic layers now work together. None of them names a site.

1. **The agent sees the page's sections.** When a page is read, Sentinel records which `<h1>` or `<h2>` heading each link sits under, and shows the Analysis Agent its candidate links grouped under those headings. A heading must be a short label (up to 6 words) and hold at least 3 links, and the page needs at least two such sections. Single-list pages such as Hugging Face Papers get no section labels and behave exactly as before.
2. **The agent's instructions cover provenance.** Items credited to another account ("clipped by", "reposted by"), items in community, recommended, related or trending sections, and items that merely rotated into view are not new content from the monitored source, unless you asked for that kind of item.
3. **A saved, agent-chosen scope backs it up.** The first time a monitor must judge a change on a page with sections, a Scope Agent is asked one simple question: which of these sections does the goal care about? Its answer is saved (for the channel monitor it chose `Videos`, with a reason) and shown in the monitor's details under **Watching**. Python checks the answer against the page's real headings and then enforces it: if the model says "meaningful" but **every** new item sits in a section the goal is not about, the alert is withdrawn. Anything uncertain keeps the model's judgment, so a section the planner never saw, or a link with no section, is never ruled out. Links attached to alerts are limited to the goal's sections too.

Why layer 3 exists: replaying the four stored judgments that caused the false alerts through the live model, instructions alone fixed 3 of 4 on one run and only 2 of 4 on the next, because the small model is inconsistent. With the scope guard, all four were withdrawn on both runs, and a genuine upload still alerted with only its own link.

**Tip:** monitoring a channel's Videos tab (`https://www.youtube.com/@name/videos`) avoids the clips shelf altogether and spends fewer model calls, because the home page's rotating clips otherwise trigger one judgment each time they change.

Rehearse it locally: start the demo server and monitor `http://127.0.0.1:8765/hub` with the goal "Let me know if the channel uploads new videos". Open `/hub/rotate-clips` to swap the clips (no alert), then `/hub/upload` to publish a video (alert linking only that video). `/hub/reset` restores the page.

## How to test it yourself

The demo server must be running: `.\backend\.venv\Scripts\python.exe .\demo\serve.py`.

1. Create a monitor for `http://127.0.0.1:8765/papers` with the goal "Tell me when new research papers about LLMs are uploaded." Wait for its Baseline.
2. Run `curl.exe http://127.0.0.1:8765/papers/add`. Within about 10 seconds, or a few minutes if Groq is throttling, the Alerts page shows "New items found" with one link: the LLM paper. The protein paper is not linked.
3. Create a monitor for `http://127.0.0.1:8765/channel` with the goal "Tell me when this channel uploads a new video." Then run `curl.exe http://127.0.0.1:8765/channel/upload`. The alert links "Attention explained from scratch".
4. Reset with `/papers/reset` and `/channel/reset`, and delete the test monitors.
5. Run the automated tests: `.\.venv\Scripts\python.exe -m pytest -q -m "not network and not browser and not integration"` from `backend`. Expect 245 passed. The new tests are in `backend/tests/test_item_links.py` and `backend/tests/test_feed_sources.py`.
