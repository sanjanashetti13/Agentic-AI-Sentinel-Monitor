"""Two more local demo sources: a paper listing and a video channel.

They are ordinary HTML and Atom, shaped like real listing sites, so the
"new item with its link" path can be tested end to end without waiting for
a real site to publish something. Sentinel does not special-case them.

    /papers            paper listing (HTML)
    /papers/add        publish two more papers: one about LLMs, one not
    /papers/reset      back to the original two papers
    /channel           channel page that advertises /channel/feed.xml
    /channel/feed.xml  the channel's Atom feed
    /channel/upload    publish one new video
    /channel/reset     back to the original videos
"""

from __future__ import annotations

from html import escape

_PAPERS_INITIAL = [
    ("2610.10001", "Graph Neural Networks for Traffic Forecasting", "A study of spatio-temporal graph models."),
    ("2610.10002", "Robust Image Segmentation under Sensor Noise", "Segmentation with noisy cameras."),
]
_PAPERS_ADDED = [
    (
        "2610.20003",
        "Retrieval-Augmented Reasoning in Large Language Models",
        "We improve multi-step reasoning in LLMs with retrieval.",
    ),
    ("2610.20004", "Protein Folding with Diffusion Priors", "A diffusion model for protein structure."),
]
_VIDEOS_INITIAL = [
    ("vid0000001", "How transformers work, visually", "2026-10-20T10:00:00+00:00"),
    ("vid0000002", "Linear algebra in 10 minutes", "2026-10-13T10:00:00+00:00"),
]
_VIDEO_NEW = ("vid0000003", "Attention explained from scratch", "2026-10-29T10:00:00+00:00")

STATE = {"papers": "initial", "channel": "initial"}


def _papers() -> list[tuple[str, str, str]]:
    if STATE["papers"] == "added":
        return _PAPERS_ADDED + _PAPERS_INITIAL
    return list(_PAPERS_INITIAL)


def _videos() -> list[tuple[str, str, str]]:
    if STATE["channel"] == "uploaded":
        return [_VIDEO_NEW] + _VIDEOS_INITIAL
    return list(_VIDEOS_INITIAL)


def papers_html() -> str:
    cards = []
    for paper_id, title, abstract in _papers():
        cards.append(
            f"""
      <article class="paper-card">
        <a href="/papers/{paper_id}" aria-label="View paper"><img alt="" src="/thumb.png"></a>
        <h3><a href="/papers/{paper_id}">{escape(title)}</a></h3>
        <p>{escape(abstract)}</p>
        <a href="/papers/{paper_id}#discussion">Discuss</a>
      </article>"""
        )
    return f"""<!doctype html>
<html><head><title>Daily Papers (demo)</title></head>
<body>
  <nav><a href="/">Home</a> <a href="/papers">Papers</a> <a href="/login">Log in</a></nav>
  <main>
    <h1>Daily Papers</h1>
    <p>Research papers submitted today.</p>{"".join(cards)}
  </main>
  <footer>Demo listing served by Sentinel's local demo server.</footer>
</body></html>
"""


def paper_detail_html(paper_id: str) -> str | None:
    for item_id, title, abstract in _PAPERS_ADDED + _PAPERS_INITIAL:
        if item_id == paper_id:
            return (
                f"<!doctype html><html><head><title>{escape(title)}</title></head>"
                f"<body><main><h1>{escape(title)}</h1><p>{escape(abstract)}</p></main></body></html>"
            )
    return None


def channel_html(host: str) -> str:
    rows = "".join(
        f'<li><a href="/channel/watch?v={video_id}"><span>12:0{index}</span></a> '
        f'<a href="/channel/watch?v={video_id}">{escape(title)}</a></li>'
        for index, (video_id, title, _published) in enumerate(_videos())
    )
    return f"""<!doctype html>
<html><head>
  <title>Demo Channel</title>
  <link rel="alternate" type="application/rss+xml" title="RSS" href="http://{host}/channel/feed.xml">
</head>
<body><main><h1>Demo Channel</h1><p>Videos about machine learning.</p><ul>{rows}</ul></main></body></html>
"""


def channel_feed(host: str) -> str:
    entries = "".join(
        f"""
  <entry>
    <id>demo:video:{video_id}</id>
    <title>{escape(title)}</title>
    <published>{published}</published>
    <link rel="alternate" href="http://{host}/channel/watch?v={video_id}"/>
    <summary>{escape(title)}</summary>
  </entry>"""
        for video_id, title, published in _videos()
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Demo Channel</title>
  <link rel="alternate" href="http://{host}/channel"/>{entries}
</feed>
"""


# ---- A channel home page with several shelves ---------------------------------
# Real uploads sit next to a rotating shelf of viewer-made clips and a shelf
# of shorts, the way a channel home page does. Used to rehearse "tell me about
# new uploads" without alerting on clips.

_HUB_VIDEOS = [
    ("v1", "Building a game engine, part 3"),
    ("v2", "Why my code was slow"),
    ("v3", "Q and A stream highlights"),
]
_HUB_NEW_VIDEO = ("v4", "Finally shipping the engine")
_HUB_CLIP_SETS = [
    [
        ("c1", "Funniest moment ever", "fan_one"),
        ("c2", "He actually did it", "fan_two"),
        ("c3", "Chat went wild", "fan_three"),
    ],
    [
        ("c4", "Wait that actually worked", "fan_four"),
        ("c5", "Absolute chaos in chat", "fan_five"),
        ("c6", "Best reaction of the night", "fan_six"),
    ],
    [
        ("c7", "Nobody expected this ending", "fan_seven"),
        ("c8", "The jump scare got everyone", "fan_eight"),
        ("c9", "Greatest comeback this year", "fan_nine"),
    ],
]
_HUB_SHORTS = [
    ("s1", "Ten second trick"),
    ("s2", "Cat on the keyboard"),
    ("s3", "Speedrun split"),
]
STATE.update({"hub_clips": 0, "hub_uploaded": False})


def hub_html() -> str:
    videos = ([_HUB_NEW_VIDEO] if STATE["hub_uploaded"] else []) + _HUB_VIDEOS
    video_cards = "".join(
        f'<h3><a href="/hub/watch?v={vid}">{escape(title)}</a></h3>' for vid, title in videos
    )
    clip_cards = "".join(
        f'<h3><a href="/hub/clip/{cid}">{escape(title)}</a></h3><p>Clipped by {escape(who)}</p>'
        for cid, title, who in _HUB_CLIP_SETS[STATE["hub_clips"] % len(_HUB_CLIP_SETS)]
    )
    short_cards = "".join(
        f'<h3><a href="/hub/shorts/{sid}">{escape(title)}</a></h3>' for sid, title in _HUB_SHORTS
    )
    return f"""<!doctype html>
<html><head><title>Demo Hub Channel</title></head>
<body><main>
  <h1>Demo Hub Channel</h1>
  <p>Videos about building software.</p>
  <section><h2>Videos</h2>{video_cards}</section>
  <section><h2>Shorts</h2>{short_cards}</section>
  <section><h2>Top community clips</h2>{clip_cards}</section>
</main></body></html>
"""


def _hub_handle(path: str) -> tuple[int, str, str] | None:
    html = "text/html; charset=utf-8"
    text = "text/plain; charset=utf-8"
    if path == "/hub":
        return 200, hub_html(), html
    if path == "/hub/rotate-clips":
        STATE["hub_clips"] += 1
        return 200, "clips rotated\n", text
    if path == "/hub/upload":
        STATE["hub_uploaded"] = True
        return 200, "video uploaded\n", text
    if path == "/hub/reset":
        STATE.update({"hub_clips": 0, "hub_uploaded": False})
        return 200, "hub reset\n", text
    if path in ("/hub/watch",) or path.startswith(("/hub/clip/", "/hub/shorts/")):
        return 200, "<!doctype html><html><body><p>Demo item page</p></body></html>", html
    return None


def handle(path: str, host: str) -> tuple[int, str, str] | None:
    if path == "/hub" or path.startswith("/hub/"):
        return _hub_handle(path)
    """Return (status, body, content type) for a listing route, or None."""
    html = "text/html; charset=utf-8"
    text = "text/plain; charset=utf-8"
    if path == "/papers":
        return 200, papers_html(), html
    if path == "/papers/add":
        STATE["papers"] = "added"
        return 200, "papers added\n", text
    if path == "/papers/reset":
        STATE["papers"] = "initial"
        return 200, "papers reset\n", text
    if path.startswith("/papers/"):
        page = paper_detail_html(path.rsplit("/", 1)[-1])
        if page is not None:
            return 200, page, html
        return None
    if path == "/channel":
        return 200, channel_html(host), html
    if path == "/channel/feed.xml":
        return 200, channel_feed(host), "application/atom+xml; charset=utf-8"
    if path == "/channel/upload":
        STATE["channel"] = "uploaded"
        return 200, "video uploaded\n", text
    if path == "/channel/reset":
        STATE["channel"] = "initial"
        return 200, "channel reset\n", text
    if path == "/channel/watch":
        return 200, "<!doctype html><html><body><p>Demo video page</p></body></html>", html
    return None
