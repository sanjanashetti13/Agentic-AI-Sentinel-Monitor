"""Goal-driven retrieval choices. External sources are mocked."""

from app.agent.monitoring_plan import accept_plan, capability_plan, plan_from_choice, plan_prompt
from app.models.schemas import ActionDecision, MeaningfulChangeAssessment
from app.services.monitoring import run_monitor_check
from app.storage.database import MonitorStore
from app.tools.errors import WebpageToolError
from app.tools.source_capabilities import feed_entries, probe_source

GOAL = "Tell me when new papers related to LLMs are uploaded."
CHANNEL = "UC1234567890123456789012"
CHANNEL_HTML = (
    '<html><head><link rel="alternate" type="application/rss+xml" title="RSS" '
    'href="https://www.youtube.com/feeds/videos.xml?channel_id='
    + CHANNEL
    + '"></head><body><div id="app"></div></body></html>'
)
ATOM = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
  <entry>
    <id>yt:video:abcdefghijk</id>
    <title>Existing video</title>
    <published>2024-01-01T00:00:00+00:00</published>
    <link rel="alternate" href="https://www.youtube.com/watch?v=abcdefghijk"/>
    <summary>An existing upload.</summary>
  </entry>
</feed>
"""
ATOM_NEW = ATOM.replace(
    "</feed>",
    """<entry>
    <id>yt:video:newvideo123</id>
    <title>A new upload</title>
    <published>2024-02-01T00:00:00+00:00</published>
    <link rel="alternate" href="https://www.youtube.com/watch?v=newvideo123"/>
    <summary>Published today.</summary>
  </entry>
</feed>""",
)
RSS = """<?xml version="1.0"?>
<rss><channel>
  <item><guid>paper-1</guid><title>Older note</title><link>https://example.com/1</link></item>
</channel></rss>
"""
RSS_NEW = """<?xml version="1.0"?>
<rss><channel>
  <item><guid>paper-2</guid><title>LLM retrieval</title><link>https://example.com/2</link><description>Abstract about language models.</description></item>
  <item><guid>paper-1</guid><title>Older note</title><link>https://example.com/1</link></item>
</channel></rss>
"""


def _assessment(meaningful: bool, summary: str, *, sufficient: bool = True) -> MeaningfulChangeAssessment:
    return MeaningfulChangeAssessment(
        meaningful_change=meaningful,
        summary=summary,
        reason=summary,
        action_required=meaningful,
        evidence_sufficient=sufficient,
    )


def _alert(goal: str, analysis: MeaningfulChangeAssessment) -> ActionDecision:
    return ActionDecision(
        action_type="create_alert",
        human_loop_state="notification",
        summary=analysis.summary,
        reason=analysis.reason,
        user_notification=analysis.summary,
        requires_approval=False,
    )


def test_plain_page_and_feed_and_youtube_expose_different_capabilities() -> None:
    page = probe_source("https://example.com/register")
    feed = probe_source("https://example.com/rss.xml")
    channel = probe_source("https://www.youtube.com/@example")
    advertised = probe_source(
        "https://example.com/news",
        lambda url: '<link rel="alternate" type="application/rss+xml" href="https://example.com/news.xml">',
    )
    assert page.candidates == ("web_http",)
    assert feed.candidates == ("feed",)
    # No host is special-cased: an unread channel URL is an ordinary page.
    assert channel.candidates == ("web_http",)
    assert advertised.candidates[0] == "feed"
    assert advertised.feed_url == "https://example.com/news.xml"


def test_planner_choice_is_used_only_when_the_source_supports_it() -> None:
    report = probe_source(
        "https://example.com/news",
        lambda url: '<link rel="alternate" type="application/rss+xml" href="https://example.com/news.xml">',
    )
    feed_choice = plan_from_choice(
        GOAL,
        report,
        lambda goal, source: {
            "retrieval_method": "feed",
            "reason": "The feed lists entries.",
            "deeper_retrieval": "false",
        },
    )
    page_choice = plan_from_choice(
        "Tell me when the visible page wording changes.",
        report,
        lambda goal, source: {
            "retrieval_method": "web_http",
            "reason": "The page text is the evidence.",
            "deeper_retrieval": False,
        },
    )
    rejected = accept_plan(
        GOAL,
        report,
        {"retrieval_method": "web_browser", "reason": "Not offered here."},
    )
    assert feed_choice.retrieval_method == "feed"
    assert feed_choice.deeper_retrieval is False
    assert page_choice.retrieval_method == "web_http"
    # An advertised feed may be site-wide, so the fallback reads the linked
    # page and keeps the feed as the second method.
    assert rejected.retrieval_method == "web_http"
    assert rejected.fallback_method == "feed"
    assert rejected.planner == "rejected"
    prompt = plan_prompt(GOAL, report)
    assert "Available capabilities: feed, web_http" in prompt
    assert GOAL in prompt


def test_feed_monitor_alerts_once_for_a_new_entry(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "feed.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, "https://example.com/rss.xml")
    report = probe_source(monitor["url"])
    plan = capability_plan(GOAL, report)
    store.save_monitoring_plan(monitor["id"], plan.model_dump_json())
    documents = {"https://example.com/rss.xml": RSS}
    calls = {"n": 0}

    def fetch(url: str) -> str:
        return documents[url]

    def assess(goal, previous, current):
        calls["n"] += 1
        return _assessment("paper-2" in (current or ""), "A new paper entry appeared.")

    from app.services.monitoring import retrieve_with_plan

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: retrieve_with_plan(goal, url, plan, fetch),
        assess_fn=assess,
        action_fn=_alert,
    )
    documents["https://example.com/rss.xml"] = RSS_NEW
    opened = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: retrieve_with_plan(goal, url, plan, fetch),
        assess_fn=assess,
        action_fn=_alert,
    )
    repeat = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: retrieve_with_plan(goal, url, plan, fetch),
        assess_fn=assess,
        action_fn=_alert,
    )
    assert opened.retrieval_method == "feed"
    assert opened.alert_id
    assert calls["n"] == 1
    assert repeat.change_status == "unchanged"
    assert len(store.list_alerts()) == 1
    assert "entry_id=paper-2" in feed_entries(RSS_NEW)


def test_channel_page_reaches_its_advertised_feed(tmp_path, monkeypatch) -> None:
    """A channel page that advertises a feed is read through that feed.

    The URL is YouTube-shaped, but nothing in the code path names a site:
    the feed is found from the page's own <link rel="alternate"> tag.
    """
    store = MonitorStore(str(tmp_path / "yt.db"))
    store.initialize()
    monitor = store.create_monitor(
        "Notify me when this YouTube channel publishes a new video.",
        "https://www.youtube.com/@example",
    )
    feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL}"
    pages = {"https://www.youtube.com/@example": CHANNEL_HTML, feed_url: ATOM}

    def fetch(url: str) -> str:
        if url not in pages:
            raise WebpageToolError("http_error", "The source returned HTTP 404.")
        return pages[url]

    monkeypatch.setattr(
        "app.services.monitoring.llm_planner",
        lambda goal, report: {
            "retrieval_method": "feed",
            "reason": "The public feed lists video ids and titles.",
            "deeper_retrieval": False,
        },
    )
    monkeypatch.setattr("app.services.monitoring.http_get_text", fetch)
    calls = {"n": 0}

    def assess(goal, previous, current):
        calls["n"] += 1
        return _assessment("newvideo123" in (current or ""), "A new video was published.")

    baseline = run_monitor_check(store, monitor["id"], assess_fn=assess, action_fn=_alert)
    pages[feed_url] = ATOM_NEW
    opened = run_monitor_check(store, monitor["id"], assess_fn=assess, action_fn=_alert)
    repeat = run_monitor_check(store, monitor["id"], assess_fn=assess, action_fn=_alert)
    assert baseline.change_status == "baseline"
    assert baseline.retrieval_method == "feed"
    assert "entry_id=abcdefghijk" in (baseline.current_observation or "")
    assert opened.alert_id
    assert calls["n"] == 1
    assert repeat.change_status == "unchanged"
    assert len(store.list_alerts()) == 1
    reopened = MonitorStore(str(tmp_path / "yt.db"))
    reopened.initialize()
    again = reopened.get_monitor(monitor["id"])
    assert again is not None
    assert '"retrieval_method":"feed"' in (again["monitoring_plan"] or "")
    assert feed_url in (again["monitoring_plan"] or "")


def test_failed_feed_stays_unresolved(tmp_path, monkeypatch) -> None:
    store = MonitorStore(str(tmp_path / "fail.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, "https://www.youtube.com/@example")

    def fetch(url: str) -> str:
        raise WebpageToolError("http_error", "The source returned HTTP 503.")

    def page_failed(*args, **kwargs):
        raise WebpageToolError("http_error", "The source returned HTTP 503.")

    monkeypatch.setattr(
        "app.services.monitoring.llm_planner",
        lambda goal, report: {"retrieval_method": "feed", "reason": "Use the feed."},
    )
    monkeypatch.setattr("app.services.monitoring.http_get_text", fetch)
    monkeypatch.setattr("app.tools.web_monitor.check_webpage", page_failed)
    # The page could not be read, so no plan offers a feed; the Monitoring
    # Agent would be asked how to read the page. Keep that offline.
    monkeypatch.setattr("app.services.monitoring.fetch_monitor_page", page_failed)
    result = run_monitor_check(store, monitor["id"])
    assert result.change_status in {"error", "blocked"}
    assert store.list_alerts() == []
    assert store.list_assessment_work(monitor["id"]) == []


def test_deeper_evidence_is_read_before_the_decision(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "deep.db"))
    store.initialize()
    goal = "Tell me when registration opens."
    monitor = store.create_monitor(goal, "https://example.com/register")
    report = probe_source(monitor["url"])
    plan = capability_plan(goal, report)
    plan.deeper_retrieval = True
    plan.reason = "The listing may not contain the registration detail."
    store.save_monitoring_plan(monitor["id"], plan.model_dump_json())
    seen: list[str] = []

    def assess(goal_text, previous, current):
        seen.append(current or "")
        if "ADDITIONAL EVIDENCE" not in (current or ""):
            return _assessment(False, "The listing does not say.", sufficient=False)
        return _assessment(True, "The linked notice says registration opens on Monday.")

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: __import__("app.models.schemas", fromlist=["SentinelResult"]).SentinelResult(
            goal=g,
            url=u,
            summary="closed",
            tool_used=True,
            model="test",
            content_hash="h1",
            page_text="Applications are closed. https://example.com/notice",
        ),
        assess_fn=assess,
    )
    opened = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: __import__("app.models.schemas", fromlist=["SentinelResult"]).SentinelResult(
            goal=g,
            url=u,
            summary="link",
            tool_used=True,
            model="test",
            content_hash="h2",
            page_text="Status updated. https://example.com/notice",
        ),
        assess_fn=assess,
        action_fn=_alert,
        evidence_fn=lambda text: "Registration opens on Monday.",
    )
    assert opened.meaningful_change is True
    assert opened.alert_id
    assert any("ADDITIONAL EVIDENCE" in item for item in seen)


def test_missing_deeper_evidence_is_not_irrelevant(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "missing.db"))
    store.initialize()
    goal = "Tell me when registration opens."
    monitor = store.create_monitor(goal, "https://example.com/register")
    plan = capability_plan(goal, probe_source(monitor["url"]))
    plan.deeper_retrieval = True
    store.save_monitoring_plan(monitor["id"], plan.model_dump_json())

    def assess(goal_text, previous, current):
        return _assessment(False, "Not enough evidence.", sufficient=False)

    from app.models.schemas import SentinelResult

    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: SentinelResult(
            goal=g,
            url=u,
            summary="baseline",
            tool_used=True,
            model="test",
            content_hash="h1",
            page_text="Applications are closed.",
        ),
        assess_fn=assess,
    )

    def unavailable(text: str) -> str:
        raise WebpageToolError("evidence_unavailable", "The full text is a PDF and was not downloaded.")

    pending = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: SentinelResult(
            goal=g,
            url=u,
            summary="changed",
            tool_used=True,
            model="test",
            content_hash="h2",
            page_text="See https://example.com/notice",
        ),
        assess_fn=assess,
        action_fn=_alert,
        evidence_fn=unavailable,
    )
    work = store.list_assessment_work(monitor["id"])
    assert result.change_status == "baseline"
    assert pending.change_status == "pending"
    assert store.list_alerts() == []
    assert work[0]["status"] == "pending"
    assert work[0]["assessment_json"]
    assert "irrelevant" not in work[0]["status"]


def test_content_links_are_stable_and_do_not_change_the_text_hash() -> None:
    from app.tools.page_extract import extract_content_links, extract_readable_text, hash_content

    first = """
    <html><body>
      <nav><a href="https://example.com/home?utm_source=nav">Home</a></nav>
      <a href="https://example.com/paper?utm_source=a&id=1">Paper one</a>
      <a href="/notes">Notes</a>
    </body></html>
    """
    second = """
    <html><body>
      <a href="https://example.com/paper?id=1&utm_campaign=b">Paper one</a>
      <a href="https://example.com/notes">Notes</a>
      <nav><a href="https://example.com/home">Home</a></nav>
    </body></html>
    """
    page = "https://example.com/list"
    assert extract_content_links(first, page) == extract_content_links(second, page)
    assert extract_content_links(first, page) == [
        "Notes | https://example.com/notes",
        "Paper one | https://example.com/paper?id=1",
    ]
    assert hash_content(extract_readable_text(first)[1]) == hash_content(extract_readable_text(second)[1])
    assert "http" not in extract_readable_text(first)[1]


def test_empty_link_keeps_a_later_label_and_auth_links_are_omitted() -> None:
    from app.tools.page_extract import extract_content_links

    html = """
    <html><body>
      <a href="/login?next=/papers/1">Log in</a>
      <a href="/papers/1"></a>
      <h3><a href="/papers/1">A Sufficiently Long Paper Title</a></h3>
      <a href="https://example.com/notes">Notes</a>
    </body></html>
    """
    assert extract_content_links(html, "https://example.com/papers") == [
        "A Sufficiently Long Paper Title | https://example.com/papers/1",
        "Notes | https://example.com/notes",
    ]



def test_single_capability_does_not_call_the_planner_and_a_limit_is_saved_once(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "plan.db"))
    store.initialize()
    web = store.create_monitor("Tell me when registration opens.", "https://example.com/register")
    channel = store.create_monitor(
        "Notify me when this channel publishes a video.",
        "https://www.youtube.com/@example",
    )
    calls = {"n": 0}

    def limited(goal, report):
        calls["n"] += 1
        raise RuntimeError("tokens per minute")

    from app.services.monitoring import ensure_monitoring_plan

    web_plan = ensure_monitoring_plan(store, web, planner=limited)
    assert calls["n"] == 0
    assert web_plan.retrieval_method == "web_http"
    assert web_plan.deeper_retrieval is True
    # The channel page advertises a feed, so there are two capabilities and
    # the planner is asked. It is rate limited, so the capability fallback
    # reads the page itself and keeps the advertised feed second.
    fallback = ensure_monitoring_plan(
        store, channel, planner=limited, fetch_text=lambda url: CHANNEL_HTML
    )
    assert calls["n"] == 1
    assert fallback.planner == "capability"
    assert fallback.retrieval_method == "web_http"
    assert fallback.fallback_method == "feed"
    ensure_monitoring_plan(store, channel, planner=limited, fetch_text=lambda url: CHANNEL_HTML)
    assert calls["n"] == 1
    reopened = MonitorStore(str(tmp_path / "plan.db"))
    reopened.initialize()
    saved = reopened.get_monitor(channel["id"])
    assert saved is not None
    assert '"fallback_method":"feed"' in (saved["monitoring_plan"] or "")


def test_insufficient_listing_stays_unresolved_without_a_link(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "unresolved.db"))
    store.initialize()
    goal = "Tell me when a relevant paper is listed."
    monitor = store.create_monitor(goal, "https://example.com/papers")

    def assess(goal_text, previous, current):
        return _assessment(False, "The title alone does not decide.", sufficient=False)

    from app.models.schemas import SentinelResult

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: SentinelResult(
            goal=g,
            url=u,
            summary="list",
            tool_used=True,
            model="test",
            content_hash="h1",
            page_text="A paper title is listed.",
        ),
        assess_fn=assess,
    )
    pending = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: SentinelResult(
            goal=g,
            url=u,
            summary="list changed",
            tool_used=True,
            model="test",
            content_hash="h2",
            page_text="Another paper title is listed.",
        ),
        assess_fn=assess,
        action_fn=_alert,
    )
    work = store.list_assessment_work(monitor["id"])
    assert pending.change_status == "pending"
    assert store.list_alerts() == []
    assert work[0]["status"] == "pending"
    assert work[0]["assessment_json"]


def test_the_agent_selects_the_link_that_matches_the_changed_entry(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "select.db"))
    store.initialize()
    goal = "Tell me if any papers are uploaded related to LLMs."
    monitor = store.create_monitor(goal, "https://example.com/papers")
    plan = capability_plan(goal, probe_source(monitor["url"]))
    store.save_monitoring_plan(monitor["id"], plan.model_dump_json())
    fetched: list[str] = []
    seen: list[str] = []

    def assess(goal_text, previous, current):
        seen.append(current or "")
        if "ADDITIONAL EVIDENCE" not in (current or ""):
            return _assessment(False, "The title is not enough.", sufficient=False)
        return _assessment(True, "The abstract describes a language model.")

    def evidence(text: str) -> str:
        fetched.append(text)
        return "Abstract: a new language model architecture."

    from app.models.schemas import SentinelResult

    links = [
        "Weekly index | https://example.com/index",
        "Attention Is All You Need | https://example.com/papers/attention",
    ]
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: SentinelResult(
            goal=g,
            url=u,
            summary="baseline",
            tool_used=True,
            model="test",
            content_hash="h1",
            page_text="Existing list.",
            source_links=links,
        ),
        assess_fn=assess,
    )
    opened = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: SentinelResult(
            goal=g,
            url=u,
            summary="new paper",
            tool_used=True,
            model="test",
            content_hash="h2",
            page_text="New listing: Attention Is All You Need",
            source_links=links,
        ),
        assess_fn=assess,
        action_fn=_alert,
        evidence_fn=evidence,
    )
    work = store.list_assessment_work(monitor["id"])
    assert fetched == ["https://example.com/papers/attention"]
    assert opened.meaningful_change is True
    assert opened.alert_id
    assert any("SOURCE LINKS" in item for item in seen)
    assert all("SOURCE LINKS" not in row["current_text"] for row in work)

