"""Alerts that carry the links of the new items the agent found.

Generic listing pages and feeds only. Models are stand-ins; nothing here
reaches the network.
"""

from datetime import datetime, timedelta, timezone

from app.models.schemas import (
    ActionDecision,
    ItemLink,
    MeaningfulChangeAssessment,
    SentinelResult,
)
from app.services.monitoring import (
    MAX_OPEN_UNITS,
    _analysis_text,
    _collapse_stale_work,
    _stored_plan,
    run_monitor_check,
)
from app.storage.database import MonitorStore
from app.tools.content_diff import assessment_payloads, observation_texts_equivalent
from app.tools.item_links import TextIndex, feed_entry_links, ground_item_links
from app.tools.page_extract import extract_content_links, hash_content

LISTING_URL = "https://papers.example.org/daily"
GOAL = "Tell me when new papers about LLMs are uploaded."

LISTING_HTML = """
<html><body><main>
  <article>
    <a href="/papers/101" aria-label="View paper"></a>
    <h3><a href="/papers/101">Scaling Laws for Sparse Retrieval Models</a></h3>
    <a href="/papers/101#community">12</a>
  </article>
  <article>
    <a href="/papers/102"><span>10:43</span></a>
    <h3><a href="/papers/102">TAO: Tool-Aware Joint Scheduling for LLM-Based Agents</a></h3>
  </article>
  <a href="https://accounts.example.com/ServiceLogin?continue=x">Sign in</a>
</main></body></html>
"""


def _result(text: str, links: list[str]) -> SentinelResult:
    return SentinelResult(
        goal=GOAL,
        url=LISTING_URL,
        summary=text[:80],
        tool_used=True,
        model="test",
        content_hash=hash_content(text),
        page_text=text,
        source_links=links,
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


def test_most_descriptive_label_wins_and_sign_in_links_are_dropped() -> None:
    links = extract_content_links(LISTING_HTML, LISTING_URL)
    assert "Scaling Laws for Sparse Retrieval Models | https://papers.example.org/papers/101" in links
    assert (
        "TAO: Tool-Aware Joint Scheduling for LLM-Based Agents | https://papers.example.org/papers/102"
        in links
    )
    assert not any("View paper" in item or "10:43" in item for item in links)
    assert not any("ServiceLogin" in item for item in links)


def test_feed_entries_become_link_catalog_lines() -> None:
    text = (
        "entry_id=a1 published=2026-10-01 title=Sparse attention for LLMs | link=https://blog.example.org/a1"
        " | summary=Long text\n"
        "entry_id=b2 title=No link here\n"
        "entry_id=c3 title=Second post | link=https://blog.example.org/c3"
    )
    assert feed_entry_links(text) == [
        "Sparse attention for LLMs | https://blog.example.org/a1",
        "Second post | https://blog.example.org/c3",
    ]


def test_label_matching_survives_word_token_diffing() -> None:
    # Large pages reach the agent as lowercased word tokens without punctuation.
    previous = "Intro " * 900
    current = previous + "TAO: Tool-Aware Joint Scheduling for LLM-Based Agents. Read more."
    payloads = assessment_payloads(previous, current)
    diffed = payloads[0].current_text
    assert "TAO:" not in diffed
    assert TextIndex(diffed).contains("TAO: Tool-Aware Joint Scheduling for LLM-Based Agents")
    shown = _analysis_text(
        diffed,
        ["TAO: Tool-Aware Joint Scheduling for LLM-Based Agents | https://papers.example.org/papers/102"],
    )
    assert "SOURCE LINKS" in (shown or "")
    assert "https://papers.example.org/papers/102" in (shown or "")


def test_grounding_rejects_invented_links_and_keeps_the_agents_titles() -> None:
    catalog = [
        "TAO: Tool-Aware Joint Scheduling for LLM-Based Agents | https://papers.example.org/papers/102",
    ]
    grounded = ground_item_links(
        [
            ItemLink(title="TAO paper", url="https://papers.example.org/papers/102"),
            ItemLink(title="Made up", url="https://papers.example.org/papers/999"),
        ],
        catalog,
    )
    assert grounded == [ItemLink(title="TAO paper", url="https://papers.example.org/papers/102")]
    assert ground_item_links(
        [ItemLink(title="x", url="https://papers.example.org/papers/102")],
        catalog,
        meaningful=False,
    ) == []


def test_fallback_uses_only_new_items_the_agent_mentioned() -> None:
    catalog = [
        "Scaling Laws for Sparse Retrieval Models | https://papers.example.org/papers/101",
        "TAO: Tool-Aware Joint Scheduling for LLM-Based Agents | https://papers.example.org/papers/102",
        "Protein Folding with Diffusion Priors | https://papers.example.org/papers/103",
    ]
    previous = "Scaling Laws for Sparse Retrieval Models"
    current = (
        "Scaling Laws for Sparse Retrieval Models "
        "TAO: Tool-Aware Joint Scheduling for LLM-Based Agents "
        "Protein Folding with Diffusion Priors"
    )
    grounded = ground_item_links(
        [],
        catalog,
        previous_text=previous,
        current_text=current,
        mention_text="A new LLM paper: TAO: Tool-Aware Joint Scheduling for LLM-Based Agents",
    )
    assert [link.url for link in grounded] == ["https://papers.example.org/papers/102"]


def test_model_output_shapes_are_coerced() -> None:
    parsed = MeaningfulChangeAssessment.model_validate(
        {
            "meaningful_change": True,
            "summary": "s",
            "reason": "r",
            "action_required": True,
            "changed_items": [{"title": "x"}],
            "new_item_links": [
                "https://papers.example.org/papers/1",
                {"name": "Two", "link": "https://papers.example.org/papers/2"},
                {"title": "no url"},
            ],
        }
    )
    assert [link.url for link in parsed.new_item_links] == [
        "https://papers.example.org/papers/1",
        "https://papers.example.org/papers/2",
    ]
    assert parsed.new_item_links[1].title == "Two"
    assert MeaningfulChangeAssessment.model_validate(
        {"meaningful_change": False, "summary": "s", "reason": "r", "action_required": False, "new_item_links": None}
    ).new_item_links == []


def test_listing_alert_carries_only_the_relevant_new_paper(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "links.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, LISTING_URL)
    old_text = "Daily papers Scaling Laws for Sparse Retrieval Models"
    new_text = (
        old_text
        + " TAO: Tool-Aware Joint Scheduling for LLM-Based Agents"
        + " Protein Folding with Diffusion Priors"
    )
    links = [
        "Scaling Laws for Sparse Retrieval Models | https://papers.example.org/papers/101",
        "TAO: Tool-Aware Joint Scheduling for LLM-Based Agents | https://papers.example.org/papers/102",
        "Protein Folding with Diffusion Priors | https://papers.example.org/papers/103",
    ]
    seen: list[str] = []

    def assess(goal, previous, current):
        seen.append(current or "")
        return MeaningfulChangeAssessment(
            meaningful_change=True,
            summary="A new LLM paper was uploaded.",
            reason="TAO is about LLM-based agents; the protein paper is not about LLMs.",
            action_required=True,
            new_item_links=[
                {"title": "TAO: Tool-Aware Joint Scheduling", "url": "https://papers.example.org/papers/102"},
                {"title": "Invented", "url": "https://papers.example.org/papers/777"},
            ],
        )

    run_monitor_check(store, monitor["id"], run_fn=lambda g, u: _result(old_text, links[:1]))
    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: _result(new_text, links),
        assess_fn=assess,
        action_fn=_alert,
    )
    assert "SOURCE LINKS" in seen[0]
    assert "https://papers.example.org/papers/102" in seen[0]
    assert result.alert_id
    assert [link.url for link in result.new_item_links] == ["https://papers.example.org/papers/102"]
    alert = store.get_alert(result.alert_id)
    assert alert["links"] == [
        {"title": "TAO: Tool-Aware Joint Scheduling", "url": "https://papers.example.org/papers/102"}
    ]
    note = alert["user_notification"]
    assert note.startswith("A new LLM paper was uploaded.")
    assert "New: TAO: Tool-Aware Joint Scheduling — https://papers.example.org/papers/102" in note
    assert f"Source: {LISTING_URL}" in note
    assert "papers/777" not in note
    assert "Previous:" not in note


def test_alert_without_item_links_keeps_the_previous_format(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "plain.db"))
    store.initialize()
    monitor = store.create_monitor("Tell me if the deadline changes.", "https://example.org/admissions")

    def assess(goal, previous, current):
        return MeaningfulChangeAssessment(
            meaningful_change=True,
            summary="The deadline moved.",
            reason="Deadline changed.",
            action_required=True,
        )

    run_monitor_check(store, monitor["id"], run_fn=lambda g, u: _result("Deadline: 20 September 2026", []))
    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: _result("Deadline: 30 September 2026", []),
        assess_fn=assess,
        action_fn=_alert,
    )
    alert = store.get_alert(result.alert_id)
    assert alert["links"] == []
    assert "Previous: Deadline: 20 September 2026" in alert["user_notification"]


def _queue(store: MonitorStore, monitor_id: str, count: int) -> None:
    for index in range(count):
        store.ensure_assessment_work(
            monitor_id,
            f"unit-{index}",
            previous_text=f"old {index}",
            current_text=f"new {index}",
        )


def test_oversized_queue_is_superseded_and_the_snapshot_is_compared(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "queue.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, LISTING_URL)
    run_monitor_check(store, monitor["id"], run_fn=lambda g, u: _result("Paper A", []))
    _queue(store, monitor["id"], MAX_OPEN_UNITS + 5)
    judged: list[tuple[str, str]] = []

    def assess(goal, previous, current):
        judged.append((previous or "", current or ""))
        return MeaningfulChangeAssessment(
            meaningful_change=False, summary="Not relevant.", reason="r", action_required=False
        )

    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: _result("Paper A Paper B", []),
        assess_fn=assess,
    )
    rows = store.list_assessment_work(monitor["id"])
    superseded = [row for row in rows if row["status"] == "superseded"]
    assert len(superseded) == MAX_OPEN_UNITS + 5
    assert judged == [("Paper A", "Paper A Paper B")]
    assert result.change_status == "changed"


def test_small_fresh_queue_is_left_alone(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "fresh.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, LISTING_URL)
    _queue(store, monitor["id"], 3)
    assert _collapse_stale_work(store, monitor["id"]) == 0
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    assert _collapse_stale_work(store, monitor["id"], now=later) == 3


def test_a_superseded_unit_is_reopened_when_the_same_diff_returns(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "revive.db"))
    store.initialize()
    monitor = store.create_monitor(GOAL, LISTING_URL)
    _queue(store, monitor["id"], 1)
    store.supersede_open_assessment_work(monitor["id"])
    assert store.get_assessment_work(monitor["id"], "unit-0")["status"] == "superseded"
    store.ensure_assessment_work(monitor["id"], "unit-0", previous_text="old 0", current_text="new 0")
    row = store.get_assessment_work(monitor["id"], "unit-0")
    assert row["status"] == "pending"
    assert row["attempts"] == 0


def test_retired_site_specific_plan_is_replanned() -> None:
    legacy = (
        '{"objective":"g","relevance_criteria":"g","retrieval_method":"youtube_feed",'
        '"fallback_method":"web_http","alert_requires":"x","reason":"old"}'
    )
    assert _stored_plan({"monitoring_plan": legacy}) is None
    mixed = legacy.replace('"retrieval_method":"youtube_feed"', '"retrieval_method":"feed"').replace(
        '"fallback_method":"web_http"', '"fallback_method":"youtube_feed"'
    )
    plan = _stored_plan({"monitoring_plan": mixed})
    assert plan is not None and plan.fallback_method is None


def test_abbreviated_counters_are_not_content_changes() -> None:
    assert observation_texts_equivalent(
        "Channel 8.73M subscribers 247 videos Latest talk",
        "Channel 8.74M subscribers 247 videos Latest talk",
    )
    assert observation_texts_equivalent("Repo 1.2K stars 310 forks", "Repo 1.3K stars 311 forks")
    assert not observation_texts_equivalent("Latest talk", "Latest talk New talk")


CHANNEL_URL = "https://video.example.org/@someone"
CHANNEL_LINKS = [
    "Home | https://video.example.org/@someone",
    "Sign in | https://video.example.org/account",
    "1:01 | https://video.example.org/watch?v=abc123",
    "Test1321 | https://video.example.org/watch?v=abc123",
]


def test_short_title_of_a_new_item_reaches_the_agent() -> None:
    previous = "Home Sign in Someone 0 videos"
    current = "Home Sign in Someone 1 video 1:01 Test1321"
    shown = _analysis_text(current, CHANNEL_LINKS, previous)
    links_block = (shown or "").split("SOURCE LINKS", 1)[-1]
    assert "Test1321 | https://video.example.org/watch?v=abc123" in links_block
    # Constant navigation and bare durations are not offered as new items.
    assert "Home |" not in links_block
    assert "Sign in |" not in links_block
    assert "1:01 |" not in links_block
    # Without the previous text, short labels are not offered at all.
    assert "SOURCE LINKS" not in (_analysis_text(current, CHANNEL_LINKS) or "")


def test_short_labels_match_whole_words_only() -> None:
    assert TextIndex("New video: Test1321").contains("Test1321", short_ok=True)
    assert not TextIndex("Free delivery today").contains("Live", short_ok=True)
    assert not TextIndex("New video: Test1321").contains("Test1321")


def test_alert_links_a_short_titled_video_when_the_agent_names_no_link(tmp_path) -> None:
    """The reported case: the agent saw the new video "Test1321", said so in
    its summary, but returned no new_item_links. The alert must still link it."""
    store = MonitorStore(str(tmp_path / "short.db"))
    store.initialize()
    monitor = store.create_monitor(
        "Let me know when this channel uploads a new video named Test1321", CHANNEL_URL
    )
    before = "Home Sign in Someone 0 videos"
    after = "Home Sign in Someone 1 video 1:01 Test1321"

    def assess(goal, previous, current):
        return MeaningfulChangeAssessment(
            meaningful_change=True,
            summary='A new video titled "Test1321" has been uploaded to the channel.',
            reason="The new video matches the requested title.",
            action_required=True,
            changed_items=['Video "Test1321" added'],
            new_item_links=[],
        )

    run_monitor_check(store, monitor["id"], run_fn=lambda g, u: _result(before, CHANNEL_LINKS[:2]))
    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda g, u: _result(after, CHANNEL_LINKS),
        assess_fn=assess,
        action_fn=_alert,
    )
    assert [link.url for link in result.new_item_links] == ["https://video.example.org/watch?v=abc123"]
    alert = store.get_alert(result.alert_id)
    assert alert["links"] == [{"title": "Test1321", "url": "https://video.example.org/watch?v=abc123"}]
    assert "New: Test1321 — https://video.example.org/watch?v=abc123" in alert["user_notification"]
