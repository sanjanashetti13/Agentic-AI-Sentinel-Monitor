import httpx

from app.models.schemas import ActionDecision, MeaningfulChangeAssessment, SentinelResult
from app.services.monitoring import run_monitor_check
from app.storage.database import MonitorStore
from app.tools.content_diff import describe_observation_change
from app.tools.web_monitor import check_webpage

GOAL = "Tell me when a new video is uploaded."


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def _page(text: str, content_hash: str) -> SentinelResult:
    return SentinelResult(
        goal=GOAL,
        url="https://www.youtube.com/@example",
        summary=text,
        tool_used=True,
        model="test",
        content_hash=content_hash,
        page_text=text,
    )


def _false_assessment(
    goal: str,
    previous_text: str | None,
    current_text: str | None,
) -> MeaningfulChangeAssessment:
    return MeaningfulChangeAssessment(
        meaningful_change=False,
        summary="The analysis agent did not treat this as the goal.",
        reason="The analysis agent decided the goal was not met.",
        action_required=False,
    )


def _true_assessment(
    goal: str,
    previous_text: str | None,
    current_text: str | None,
) -> MeaningfulChangeAssessment:
    return MeaningfulChangeAssessment(
        meaningful_change=True,
        summary="A new item matches the goal.",
        reason="The analysis agent decided the goal was met.",
        action_required=True,
    )


def _alert_action(goal: str, analysis: MeaningfulChangeAssessment) -> ActionDecision:
    return ActionDecision(
        action_type="create_alert",
        human_loop_state="notification",
        summary=analysis.summary,
        reason=analysis.reason,
        user_notification=analysis.summary,
        requires_approval=False,
    )


def test_channel_url_uses_the_generic_http_path() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(
            200,
            text="<html><body><p>Channel home</p></body></html>",
        )

    def render(url: str, timeout: float) -> tuple[int, str, str]:
        raise AssertionError("the generic HTTP page must not force a browser render")

    result = check_webpage(
        "https://www.youtube.com/@example",
        client=_client(handler),
        render_page=render,
    )

    assert seen == ["https://www.youtube.com/@example"]
    assert result.fetch_method == "http"
    assert "Channel home" in result.text


def test_change_record_reports_ids_without_deciding_the_goal() -> None:
    previous = "entry_id=A title=Video A\nentry_id=B title=Video B"
    added = "entry_id=C title=Video C\n" + previous
    edited = "entry_id=A title=Video A - Updated\nentry_id=B title=Video B"
    new_facts = describe_observation_change(previous, added)
    edit_facts = describe_observation_change(previous, edited)

    assert "Added item ids: C (Video C)" in new_facts
    assert "Modified item titles: A (Video A -> Video A - Updated)" in edit_facts
    assert "Added item ids: none" in edit_facts
    assert "meaningful" not in new_facts.lower()


def test_analysis_agent_decision_is_not_overridden_by_item_words(tmp_path) -> None:
    previous = "entry_id=A title=Video A"
    current = "entry_id=C title=Video C\nentry_id=A title=Video A"
    store = MonitorStore(str(tmp_path / "agent.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, "https://www.youtube.com/@example")
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page(previous, "hash-1"),
        assess_fn=_false_assessment,
    )
    declined = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page(current, "hash-2"),
        assess_fn=_false_assessment,
    )
    assert declined.meaningful_change is False
    assert declined.alert_id is None

    accepted = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page(current + "\nextra", "hash-3"),
        assess_fn=_true_assessment,
        action_fn=_alert_action,
    )
    assert accepted.meaningful_change is True
    assert accepted.alert_id


# A channel page as served to a plain HTTP client: a script shell whose
# <head> advertises an Atom feed through the standard <link rel="alternate">.
# Nothing below is YouTube-specific code; these are generic feed tests that
# happen to use a YouTube-shaped page.
HANDLE = "https://www.youtube.com/@example"
FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890123456789012"
_CHANNEL_HTML = (
    '<html><head><link rel="alternate" type="application/rss+xml" title="RSS" href="'
    + FEED_URL
    + '"></head><body><div id="app"></div></body></html>'
)
_ATOM = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>yt:video:abcdefghijk</id>
    <title>Existing video</title>
    <published>2024-01-01T00:00:00+00:00</published>
    <link rel="alternate" href="https://www.youtube.com/watch?v=abcdefghijk"/>
  </entry>
</feed>
"""
_ATOM_NEW = _ATOM.replace(
    "</feed>",
    """<entry>
    <id>yt:video:newvideo123</id>
    <title>A new upload</title>
    <published>2024-02-01T00:00:00+00:00</published>
    <link rel="alternate" href="https://www.youtube.com/watch?v=newvideo123"/>
  </entry>
</feed>""",
)
_PAGE_TEXT = "Example channel Videos Existing video A new upload"


def _page_observation(url: str, **kwargs):
    from datetime import datetime, timezone

    from app.models.schemas import WebpageObservation
    from app.tools.page_extract import hash_content

    return WebpageObservation(
        url=url,
        status_code=200,
        title="Example",
        text=_PAGE_TEXT,
        content_hash=hash_content(_PAGE_TEXT),
        fetched_at=datetime.now(timezone.utc),
        final_url=url,
        fetch_method="browser",
        source_links=[
            "A new upload | https://www.youtube.com/watch?v=newvideo123",
            "Existing video | https://www.youtube.com/watch?v=abcdefghijk",
        ],
    )


def _feed_planner(goal, report):
    return {"retrieval_method": "feed", "deeper_retrieval": False, "reason": "The feed lists uploads."}


def test_advertised_feed_is_found_without_site_specific_code() -> None:
    from app.tools.source_capabilities import probe_source

    without_reading = probe_source(HANDLE)
    reading = probe_source(HANDLE, lambda url: _CHANNEL_HTML)
    assert without_reading.candidates == ("web_http",)
    assert reading.candidates == ("feed", "web_http")
    assert reading.feed_url == FEED_URL


def test_feed_failure_falls_back_to_the_page_and_stays_there(tmp_path, monkeypatch) -> None:
    from app.tools.errors import WebpageToolError

    store = MonitorStore(str(tmp_path / "fallback.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, HANDLE)
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        if url == HANDLE:
            return _CHANNEL_HTML
        raise WebpageToolError("http_error", "The source returned HTTP 404.", status_code=404)

    monkeypatch.setattr("app.services.monitoring.llm_planner", _feed_planner)
    monkeypatch.setattr("app.services.monitoring.http_get_text", fetch)
    monkeypatch.setattr("app.tools.web_monitor.check_webpage", _page_observation)
    monkeypatch.setattr("app.tools.web_monitor.render_webpage", _page_observation)

    first = run_monitor_check(store, monitor["id"], assess_fn=_true_assessment, action_fn=_alert_action)
    saved = store.get_monitor(monitor["id"])
    assert first.change_status == "baseline"
    assert first.retrieval_method == "web_http"
    assert '"retrieval_method":"web_http"' in saved["monitoring_plan"]
    assert '"fallback_method":"feed"' in saved["monitoring_plan"]
    assert saved["snapshot_method"] == "page"

    fetched.clear()
    second = run_monitor_check(store, monitor["id"], assess_fn=_true_assessment, action_fn=_alert_action)
    assert second.change_status == "unchanged"
    assert FEED_URL not in fetched
    assert store.list_alerts() == []


def test_invalid_feed_responses_do_not_alert(tmp_path, monkeypatch) -> None:
    from app.tools.errors import WebpageToolError

    store = MonitorStore(str(tmp_path / "invalid-feed.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, HANDLE)

    def fetch(url: str) -> str:
        if url == HANDLE:
            return _CHANNEL_HTML
        raise WebpageToolError("http_error", "The source returned HTTP 404.", status_code=404)

    def page_failed(url: str, **kwargs):
        raise WebpageToolError("http_error", "The source returned HTTP 404.")

    monkeypatch.setattr("app.services.monitoring.llm_planner", _feed_planner)
    monkeypatch.setattr("app.services.monitoring.http_get_text", fetch)
    monkeypatch.setattr("app.tools.web_monitor.check_webpage", page_failed)
    result = run_monitor_check(store, monitor["id"], assess_fn=_true_assessment, action_fn=_alert_action)
    assert result.change_status in {"error", "blocked"}
    assert result.alert_id is None
    assert store.list_alerts() == []


def test_new_feed_entry_alerts_once_with_its_link(tmp_path, monkeypatch) -> None:
    from app.models.schemas import ItemLink

    store = MonitorStore(str(tmp_path / "feed.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, HANDLE)
    feeds = {"body": _ATOM}

    def fetch(url: str) -> str:
        if url == HANDLE:
            return _CHANNEL_HTML
        if url == FEED_URL:
            return feeds["body"]
        raise AssertionError(url)

    def assess(goal, previous, current):
        new = "newvideo123" in (current or "") and "newvideo123" not in (previous or "")
        return MeaningfulChangeAssessment(
            meaningful_change=new,
            summary="A new video was uploaded." if new else "No new video.",
            reason="The agent compared the entries.",
            action_required=new,
            new_item_links=[
                ItemLink(title="A new upload", url="https://www.youtube.com/watch?v=newvideo123"),
                ItemLink(title="Invented", url="https://www.youtube.com/watch?v=madeup00000"),
            ] if new else [],
        )

    monkeypatch.setattr("app.services.monitoring.llm_planner", _feed_planner)
    monkeypatch.setattr("app.services.monitoring.http_get_text", fetch)
    baseline = run_monitor_check(store, monitor["id"], assess_fn=assess, action_fn=_alert_action)
    feeds["body"] = _ATOM_NEW
    opened = run_monitor_check(store, monitor["id"], assess_fn=assess, action_fn=_alert_action)
    repeat = run_monitor_check(store, monitor["id"], assess_fn=assess, action_fn=_alert_action)

    assert baseline.change_status == "baseline"
    assert baseline.retrieval_method == "feed"
    assert opened.alert_id
    assert [link.url for link in opened.new_item_links] == [
        "https://www.youtube.com/watch?v=newvideo123"
    ]
    alert = store.list_alerts()[0]
    assert alert["links"] == [
        {"title": "A new upload", "url": "https://www.youtube.com/watch?v=newvideo123"}
    ]
    assert "https://www.youtube.com/watch?v=newvideo123" in alert["user_notification"]
    assert "madeup00000" not in alert["user_notification"]
    assert repeat.change_status == "unchanged"
    assert len(store.list_alerts()) == 1


def test_switching_between_feed_and_page_is_a_new_baseline(tmp_path, monkeypatch) -> None:
    from app.tools.errors import WebpageToolError

    store = MonitorStore(str(tmp_path / "switch.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, HANDLE)
    feed_up = {"value": True}
    calls = {"n": 0}

    def fetch(url: str) -> str:
        if url == HANDLE:
            return _CHANNEL_HTML
        if url == FEED_URL and feed_up["value"]:
            return _ATOM
        raise WebpageToolError("http_error", "The source returned HTTP 404.", status_code=404)

    def assess(goal, previous, current):
        calls["n"] += 1
        return _true_assessment(goal, previous, current)

    monkeypatch.setattr("app.services.monitoring.llm_planner", _feed_planner)
    monkeypatch.setattr("app.services.monitoring.http_get_text", fetch)
    monkeypatch.setattr("app.tools.web_monitor.check_webpage", _page_observation)
    monkeypatch.setattr("app.tools.web_monitor.render_webpage", _page_observation)

    first = run_monitor_check(store, monitor["id"], assess_fn=assess, action_fn=_alert_action)
    assert first.retrieval_method == "feed"
    assert store.get_monitor(monitor["id"])["snapshot_method"] == "feed"

    feed_up["value"] = False
    switched = run_monitor_check(store, monitor["id"], assess_fn=assess, action_fn=_alert_action)
    assert switched.change_status == "baseline"
    assert switched.alert_id is None
    assert calls["n"] == 0
    assert store.get_monitor(monitor["id"])["snapshot_method"] == "page"
    assert store.list_alerts() == []
