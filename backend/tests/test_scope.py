"""The saved scope: which sections of a page the goal is about.

The planner (a model) chooses; Python validates and enforces. The model is
a stand-in here, so nothing reaches the network.
"""

import json

from app.agent.scope import (
    MonitorScope,
    accept_scope,
    enforce_scope,
    link_in_scope,
    load_scope,
    scope_prompt,
    section_overview,
    section_titles,
)
from app.models.schemas import ActionDecision, ItemLink, MeaningfulChangeAssessment, SentinelResult
from app.services.monitoring import run_monitor_check
from app.storage.database import MonitorStore
from app.tools.item_links import ground_item_links, newly_present_links
from app.tools.page_extract import hash_content

BASE = "https://video.example.org"
VIDEO = f"{BASE}/watch?v=new1"
OLD_VIDEO = f"{BASE}/watch?v=old1"
CLIP_A = f"{BASE}/clip/a"
CLIP_B = f"{BASE}/clip/b"
SHORT = f"{BASE}/shorts/s1"

LINKS = [
    "Finally shipping the engine | " + VIDEO,
    "Building a game engine part 3 | " + OLD_VIDEO,
    "Nobody expected this ending | " + CLIP_A,
    "The jump scare got everyone | " + CLIP_B,
    "Ten second trick | " + SHORT,
]
SECTIONS = {
    VIDEO: ["Videos"],
    OLD_VIDEO: ["Videos"],
    CLIP_A: ["Top community clips"],
    CLIP_B: ["Top community clips"],
    SHORT: ["Shorts"],
}
SCOPE = MonitorScope(
    relevant_sections=["Videos"],
    sections_seen=["Videos", "Top community clips", "Shorts"],
    reason="Uploads are in Videos.",
)


def _meaningful(items=("x",)) -> MeaningfulChangeAssessment:
    return MeaningfulChangeAssessment(
        meaningful_change=True,
        summary="New videos were uploaded.",
        reason="New titles appeared.",
        action_required=True,
        changed_items=list(items),
        new_item_links=[ItemLink(title="t", url=CLIP_A)],
    )


def _enforce(previous: str, current: str, scope=SCOPE, sections=SECTIONS):
    return enforce_scope(
        _meaningful(),
        ActionDecision(action_type="create_alert", human_loop_state="notification",
                       summary="s", reason="r", requires_approval=False),
        previous_text=previous,
        current_text=current,
        source_links=LINKS,
        link_sections=sections,
        scope=scope,
    )


# ---- Planner answer is validated, never trusted ----------------------------------


def test_only_real_section_titles_are_accepted() -> None:
    titles = ["Videos", "Top community clips", "Shorts"]
    scope = accept_scope(
        {"relevant_sections": ["videos", "Made Up Shelf", "Videos", " Shorts "], "reason": "Uploads."},
        titles,
    )
    assert scope.relevant_sections == ["Videos", "Shorts"]
    assert scope.sections_seen == titles
    assert accept_scope({"relevant_sections": "Videos"}, titles).relevant_sections == ["Videos"]
    # An unusable answer means "no narrowing", never a guess.
    assert accept_scope(None, titles).relevant_sections == []
    assert accept_scope({"relevant_sections": ["Nothing real"]}, titles).relevant_sections == []
    assert accept_scope({"relevant_sections": 7}, titles).relevant_sections == []


def test_the_planner_sees_sections_with_sample_items_and_link_kinds() -> None:
    overview = section_overview(LINKS, SECTIONS)
    assert "- Videos: Finally shipping the engine (/watch)" in overview
    assert "- Top community clips: Nobody expected this ending (/clip)" in overview
    prompt = scope_prompt("Tell me about new videos", overview)
    assert "Tell me about new videos" in prompt and "viewer-made or community" in prompt
    assert section_titles(SECTIONS) == ["Videos", "Top community clips", "Shorts"]


def test_scope_round_trips_through_its_stored_json() -> None:
    assert load_scope(SCOPE.model_dump_json()) == SCOPE
    assert load_scope(None) is None and load_scope("not json") is None


# ---- Enforcement -------------------------------------------------------------------


def test_an_alert_for_only_outside_items_is_withdrawn() -> None:
    previous = "Building a game engine part 3 Ten second trick"
    current = previous + " Nobody expected this ending The jump scare got everyone"
    assessment, action, applied = _enforce(previous, current)
    assert applied and action is None
    assert assessment.meaningful_change is False and assessment.action_required is False
    assert assessment.new_item_links == [] and assessment.changed_items == []
    assert "Top community clips" in assessment.reason and "Videos" in assessment.reason


def test_a_new_item_in_a_relevant_section_keeps_the_alert() -> None:
    previous = "Building a game engine part 3"
    current = previous + " Finally shipping the engine Nobody expected this ending"
    assessment, action, applied = _enforce(previous, current)
    assert not applied and assessment.meaningful_change is True and action is not None


def test_uncertain_cases_keep_the_models_judgment() -> None:
    previous = "Building a game engine part 3"
    outside = previous + " Nobody expected this ending"
    # No scope, no relevant sections, or no section map: nothing to enforce.
    assert not _enforce(previous, outside, scope=None)[2]
    assert not _enforce(previous, outside, scope=MonitorScope(sections_seen=["Videos"]))[2]
    assert not _enforce(previous, outside, sections={})[2]
    # A new item with no section label cannot be ruled out.
    unlabeled = {url: v for url, v in SECTIONS.items() if url != CLIP_A}
    assert not _enforce(previous, outside, sections=unlabeled)[2]
    # A section the planner never saw is unknown, not out of scope.
    newer = dict(SECTIONS, **{CLIP_A: ["Live now"]})
    assert not _enforce(previous, outside, sections=newer)[2]
    # Nothing new in the text: the model's judgment stands.
    assert not _enforce(outside, outside)[2]
    # A change the model judged irrelevant is left alone.
    quiet = _meaningful().model_copy(update={"meaningful_change": False})
    assert enforce_scope(
        quiet, None, previous_text=previous, current_text=outside,
        source_links=LINKS, link_sections=SECTIONS, scope=SCOPE,
    )[2] is False


def test_links_outside_the_goals_sections_are_not_attached() -> None:
    assert link_in_scope(VIDEO, SECTIONS, SCOPE) and not link_in_scope(CLIP_A, SECTIONS, SCOPE)
    assert link_in_scope(CLIP_A, SECTIONS, None) and link_in_scope("https://other", SECTIONS, SCOPE)
    grounded = ground_item_links(
        [ItemLink(title="Clip", url=CLIP_A), ItemLink(title="Video", url=VIDEO)],
        LINKS,
        allow=lambda url: link_in_scope(url, SECTIONS, SCOPE),
    )
    assert [link.url for link in grounded] == [VIDEO]
    fallback = ground_item_links(
        [], LINKS,
        previous_text="Building a game engine part 3",
        current_text="Building a game engine part 3 Finally shipping the engine Nobody expected this ending",
        mention_text="New: Finally shipping the engine and Nobody expected this ending",
        allow=lambda url: link_in_scope(url, SECTIONS, SCOPE),
    )
    assert [link.url for link in fallback] == [VIDEO]
    assert [url for _l, url in newly_present_links(LINKS, "Ten second trick", "Ten second trick Nobody expected this ending")] == [CLIP_A]


# ---- Through a real check ----------------------------------------------------------


def _result(text: str) -> SentinelResult:
    return SentinelResult(
        goal="g", url=BASE, summary=text[:60], tool_used=True, model="test",
        content_hash=hash_content(text), page_text=text, source_links=LINKS, link_sections=SECTIONS,
    )


def _alert(goal, analysis):
    return ActionDecision(
        action_type="create_alert", human_loop_state="notification", summary=analysis.summary,
        reason=analysis.reason, user_notification=analysis.summary, requires_approval=False,
    )


def _setup(tmp_path, monkeypatch, planner):
    monkeypatch.setattr("app.services.monitoring.llm_scope", planner)
    store = MonitorStore(str(tmp_path / "scope.db"))
    store.initialize()
    monitor = store.create_monitor("Let me know if the channel uploads new videos", BASE)
    run_monitor_check(
        store, monitor["id"],
        run_fn=lambda g, u: _result("Building a game engine part 3 Ten second trick Nobody expected this ending"),
    )
    return store, monitor


def test_a_wrong_model_alert_about_clips_is_withdrawn_end_to_end(tmp_path, monkeypatch) -> None:
    calls = {"n": 0}

    def planner(goal, overview):
        calls["n"] += 1
        return {"relevant_sections": ["Videos"], "reason": "Uploads live in Videos."}

    store, monitor = _setup(tmp_path, monkeypatch, planner)

    def wrongly_meaningful(goal, previous, current):
        return _meaningful(["The jump scare got everyone"])

    rotated = "Building a game engine part 3 Ten second trick The jump scare got everyone"
    outcome = run_monitor_check(
        store, monitor["id"], run_fn=lambda g, u: _result(rotated),
        assess_fn=wrongly_meaningful, action_fn=_alert,
    )
    assert outcome.alert_id is None and outcome.meaningful_change is False
    assert store.list_alerts() == []
    saved = store.get_monitor(monitor["id"])
    assert saved["watched_sections"] == ["Videos"]
    assert json.loads(saved["scope_json"])["sections_seen"] == ["Videos", "Top community clips", "Shorts"]

    # A real upload still alerts, with only the video's link.
    upload = rotated + " Finally shipping the engine"

    def right(goal, previous, current):
        return _meaningful(["Finally shipping the engine"]).model_copy(
            update={"new_item_links": [ItemLink(title="Finally shipping the engine", url=VIDEO),
                                       ItemLink(title="Clip", url=CLIP_B)]}
        )

    real = run_monitor_check(
        store, monitor["id"], run_fn=lambda g, u: _result(upload), assess_fn=right, action_fn=_alert,
    )
    assert real.alert_id
    assert [link.url for link in real.new_item_links] == [VIDEO]
    assert calls["n"] == 1  # the scope is planned once, then reused


def test_a_failed_scope_planner_never_blocks_the_check_and_is_retried(tmp_path, monkeypatch) -> None:
    attempts = {"n": 0}

    def planner(goal, overview):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("model unavailable")
        return {"relevant_sections": ["Videos"], "reason": "ok"}

    store, monitor = _setup(tmp_path, monkeypatch, planner)
    first = "Building a game engine part 3 Ten second trick Finally shipping the engine"
    outcome = run_monitor_check(
        store, monitor["id"], run_fn=lambda g, u: _result(first),
        assess_fn=lambda g, p, c: _meaningful(), action_fn=_alert,
    )
    assert outcome.alert_id  # the model's judgment stood while the planner was down
    assert store.get_monitor(monitor["id"])["scope_json"] is None
    second = first + " The jump scare got everyone"
    run_monitor_check(
        store, monitor["id"], run_fn=lambda g, u: _result(second),
        assess_fn=lambda g, p, c: _meaningful(), action_fn=_alert,
    )
    assert attempts["n"] == 2
    assert store.get_monitor(monitor["id"])["watched_sections"] == ["Videos"]


def test_pages_without_sections_never_call_the_scope_planner(tmp_path, monkeypatch) -> None:
    def planner(goal, overview):
        raise AssertionError("a page without sections has nothing to choose between")

    monkeypatch.setattr("app.services.monitoring.llm_scope", planner)
    store = MonitorStore(str(tmp_path / "plain.db"))
    store.initialize()
    monitor = store.create_monitor("Tell me if the deadline changes", "https://example.org/admissions")

    def plain(text):
        return SentinelResult(goal="g", url=BASE, summary=text, tool_used=True, model="t",
                              content_hash=hash_content(text), page_text=text)

    run_monitor_check(store, monitor["id"], run_fn=lambda g, u: plain("Deadline: 20 September 2026"))
    outcome = run_monitor_check(
        store, monitor["id"], run_fn=lambda g, u: plain("Deadline: 30 September 2026"),
        assess_fn=lambda g, p, c: _meaningful(), action_fn=_alert,
    )
    assert outcome.alert_id
