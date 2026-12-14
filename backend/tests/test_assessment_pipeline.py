"""General assessment, retry, and alert behavior. Not tied to one site."""

from datetime import datetime, timedelta, timezone

from app.agent.supervisor import RateLimitedAfterAssessment, SupervisedDecision
from app.models.schemas import ActionDecision, MeaningfulChangeAssessment, SentinelResult
from app.services.monitoring import MAX_ASSESSMENT_ATTEMPTS, run_monitor_check
from app.storage.database import MonitorStore


def _page(text: str, content_hash: str, goal: str) -> SentinelResult:
    return SentinelResult(
        goal=goal,
        url="https://example.com/source",
        summary=text,
        tool_used=True,
        model="test",
        content_hash=content_hash,
        page_text=text,
    )


def _assessment(meaningful: bool, summary: str) -> MeaningfulChangeAssessment:
    return MeaningfulChangeAssessment(
        meaningful_change=meaningful,
        summary=summary,
        reason=summary,
        action_required=meaningful,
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


def test_counter_changes_do_not_call_assessment(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "counters.db"))
    store.initialize()
    goal = "Tell me when a new story is published."
    monitor = store.create_monitor(goal, "https://example.com/feed")
    calls = {"n": 0}

    def assess(goal_text, previous, current):
        calls["n"] += 1
        return _assessment(True, goal_text)

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("City desk: Harbor report 12", "h1", goal),
        assess_fn=assess,
    )
    again = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("City desk: Harbor report 40", "h2", goal),
        assess_fn=assess,
    )
    assert again.change_status == "unchanged"
    assert calls["n"] == 0
    assert store.list_alerts() == []


def test_new_text_is_assessed_with_the_monitor_goal(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "goal.db"))
    store.initialize()
    goal = "Tell me when the bulletin names a new exhibit."
    monitor = store.create_monitor(goal, "https://example.com/bulletin")
    seen: dict[str, str | None] = {}

    def assess(goal_text, previous, current):
        seen["goal"] = goal_text
        seen["current"] = current
        return _assessment(False, "The new sentence is not an exhibit.")

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Lobby hours are unchanged.", "h1", goal),
        assess_fn=assess,
    )
    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page(
            "Lobby hours are unchanged. North hall opens the glass exhibit.",
            "h2",
            goal,
        ),
        assess_fn=assess,
        action_fn=_alert,
    )
    assert seen["goal"] == goal
    assert "glass exhibit" in (seen["current"] or "")
    assert result.change_status == "changed"
    assert result.meaningful_change is False
    assert result.alert_id is None
    assert store.list_alerts() == []


def test_relevant_change_creates_one_alert(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "alert.db"))
    store.initialize()
    goal = "Tell me when registration opens."
    monitor = store.create_monitor(goal, "https://example.com/register")

    def assess(goal_text, previous, current):
        return _assessment("registration" in (current or "").lower(), goal_text)

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Applications are closed.", "h1", goal),
        assess_fn=assess,
        action_fn=_alert,
    )
    opened = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Registration opens on Monday.", "h2", goal),
        assess_fn=assess,
        action_fn=_alert,
    )
    repeat = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Registration opens on Monday.", "h2", goal),
        assess_fn=assess,
        action_fn=_alert,
    )
    assert opened.alert_id
    assert repeat.change_status == "unchanged"
    assert len(store.list_alerts()) == 1


def test_rate_limit_is_retryable_and_does_not_duplicate_work(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "retry.db"))
    store.initialize()
    goal = "Tell me when the catalog adds a title."
    monitor = store.create_monitor(goal, "https://example.com/catalog")
    calls = {"n": 0}

    def limited(goal_text, previous, current):
        calls["n"] += 1
        raise RuntimeError("Error code: 429 - Rate limit reached for tokens per day")

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Catalog: Atlas of Roads", "h1", goal),
        assess_fn=limited,
    )
    first = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Catalog: Atlas of Roads. Added: River Notes", "h2", goal),
        assess_fn=limited,
    )
    second = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Catalog: Atlas of Roads. Added: River Notes", "h3", goal),
        assess_fn=limited,
    )
    assert first.change_status == "pending"
    assert first.alert_id is None
    assert second.change_status == "pending"
    assert calls["n"] == 1
    pending = [
        item
        for item in store.list_observations(monitor["id"])
        if item["change_status"] == "pending"
    ]
    assert len(pending) == 1
    work = store.list_assessment_work(monitor["id"])
    assert len(work) == 1
    assert work[0]["status"] == "pending"
    assert work[0]["next_retry_at"] is not None
    saved = store.get_monitor(monitor["id"])
    assert saved is not None
    assert saved["previous_content_hash"] == "h1"

    store.save_assessment_work(
        monitor["id"],
        work[0]["unit_id"],
        status="pending",
        attempts=work[0]["attempts"],
        next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        last_error=work[0]["last_error"],
        assessment_json=None,
    )

    def succeed(goal_text, previous, current):
        calls["n"] += 1
        assert goal_text == goal
        assert "River Notes" in (current or "")
        return _assessment(True, "River Notes was added.")

    done = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Catalog: Atlas of Roads. Added: River Notes", "h4", goal),
        assess_fn=succeed,
        action_fn=_alert,
    )
    assert done.alert_id
    assert calls["n"] == 2
    assert store.list_assessment_work(monitor["id"])[0]["status"] == "assessed_relevant"


def test_new_content_is_kept_while_earlier_work_is_pending(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "both.db"))
    store.initialize()
    goal = "Tell me when either notice changes."
    monitor = store.create_monitor(goal, "https://example.com/notices")
    calls = {"n": 0}

    def limited(goal_text, previous, current):
        calls["n"] += 1
        raise RuntimeError("tokens per day quota")

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Notice A is posted.", "h1", goal),
        assess_fn=limited,
    )
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Notice A is revised.", "h2", goal),
        assess_fn=limited,
    )
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Notice A is revised. Notice B is posted.", "h3", goal),
        assess_fn=limited,
    )
    work = store.list_assessment_work(monitor["id"])
    assert len(work) == 2
    assert calls["n"] == 1
    assert all(row["status"] == "pending" for row in work)
    assert "Notice A is revised." in work[0]["current_text"]
    assert "Notice B" in work[1]["current_text"]
    assert work[1]["attempts"] == 0
    assert work[1]["next_retry_at"] is not None
    assert work[1]["next_retry_at"] > datetime.now(timezone.utc)


def test_invalid_model_output_does_not_create_an_alert(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "invalid.db"))
    store.initialize()
    goal = "Tell me when the scoreboard changes."
    monitor = store.create_monitor(goal, "https://example.com/board")
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Home side listed.", "h1", goal),
        assess_fn=lambda goal, previous, current: _assessment(False, "baseline"),
    )

    def broken(goal_text, previous, current):
        raise ValueError("Sentinel did not return a structured change assessment.")

    try:
        run_monitor_check(
            store,
            monitor["id"],
            run_fn=lambda goal, url: _page("Home side listed. Visitors arrived.", "h2", goal),
            assess_fn=broken,
            action_fn=_alert,
        )
    except Exception as exc:
        assert getattr(exc, "code", "") == "analysis_error"
    else:
        raise AssertionError("Invalid model output should not finish as a success.")
    assert store.list_alerts() == []
    saved = store.get_monitor(monitor["id"])
    assert saved is not None
    assert saved["previous_content_hash"] == "h1"
    assert store.list_assessment_work(monitor["id"])[0]["status"] == "pending"


def test_permanent_failure_stays_recorded(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("app.services.monitoring.MAX_ASSESSMENT_ATTEMPTS", 1)
    store = MonitorStore(str(tmp_path / "failed.db"))
    store.initialize()
    goal = "Tell me when the roster changes."
    monitor = store.create_monitor(goal, "https://example.com/roster")

    def limited(goal_text, previous, current):
        raise RuntimeError("Rate limit reached")

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Roster: Ada", "h1", goal),
        assess_fn=limited,
    )
    pending = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Roster: Ada and Bao", "h2", goal),
        assess_fn=limited,
    )
    assert pending.change_status == "pending"
    assert store.list_alerts() == []
    assert store.list_assessment_work(monitor["id"])[0]["status"] == "failed"
    finished = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Roster: Ada and Bao", "h2", goal),
        assess_fn=limited,
        action_fn=_alert,
    )
    assert finished.alert_id is None
    assert store.list_alerts() == []
    saved = store.get_monitor(monitor["id"])
    assert saved is not None
    assert saved["previous_content"] == "Roster: Ada and Bao"
    assert store.list_assessment_work(monitor["id"])[0]["current_text"]


def test_rate_limit_pauses_other_due_units(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "pause.db"))
    store.initialize()
    goal = "Tell me when the catalog adds a title."
    monitor = store.create_monitor(goal, "https://example.com/catalog")
    calls = {"n": 0}

    def limited(goal_text, previous, current):
        calls["n"] += 1
        raise RuntimeError("tokens per minute")

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Catalog: Atlas", "h1", goal),
        assess_fn=limited,
    )
    store.ensure_assessment_work(
        monitor["id"],
        "earlier-unit",
        previous_text="Catalog: Atlas",
        current_text="Catalog: Atlas. Added: Older Notes",
    )
    store.save_assessment_work(
        monitor["id"],
        "earlier-unit",
        status="pending",
        attempts=0,
        next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=5),
        last_error=None,
        assessment_json=None,
    )
    first = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Catalog: Atlas. Added: River Notes", "h2", goal),
        assess_fn=limited,
    )
    assert first.change_status == "pending"
    assert calls["n"] == 1
    work = store.list_assessment_work(monitor["id"])
    assert len(work) == 2
    paused = [row for row in work if row["attempts"] == 0]
    assert len(paused) == 1
    assert paused[0]["next_retry_at"] is not None
    assert paused[0]["next_retry_at"] > datetime.now(timezone.utc)
    assert all(row["status"] == "pending" for row in work)
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Catalog: Atlas. Added: River Notes", "h3", goal),
        assess_fn=limited,
    )
    assert calls["n"] == 1


def test_finished_analysis_survives_a_later_rate_limit(tmp_path, monkeypatch) -> None:
    calls = {"n": 0}

    def supervise(goal, previous, current, page_text=None, **kwargs):
        calls["n"] += 1
        raise RateLimitedAfterAssessment(_assessment(True, "Registration opened."))

    monkeypatch.setattr("app.services.monitoring.supervise_website_change", supervise)
    store = MonitorStore(str(tmp_path / "kept.db"))
    store.initialize()
    goal = "Tell me when registration opens."
    monitor = store.create_monitor(goal, "https://example.com/register")
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Applications are closed.", "h1", goal),
    )
    pending = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Registration opens on Monday.", "h2", goal),
    )
    assert pending.change_status == "pending"
    assert pending.alert_id is None
    assert store.list_alerts() == []
    work = store.list_assessment_work(monitor["id"])
    assert len(work) == 1
    assert work[0]["status"] == "pending"
    assert work[0]["assessment_json"]
    assert "true" in work[0]["assessment_json"].lower()
    saved = store.get_monitor(monitor["id"])
    assert saved is not None
    assert saved["previous_content_hash"] == "h1"

    store.save_assessment_work(
        monitor["id"],
        work[0]["unit_id"],
        status="pending",
        attempts=work[0]["attempts"],
        next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        last_error=work[0]["last_error"],
        assessment_json=work[0]["assessment_json"],
    )
    done = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Registration opens on Monday.", "h2", goal),
    )
    assert calls["n"] == 1
    assert done.alert_id
    assert len(store.list_alerts()) == 1
    assert store.list_assessment_work(monitor["id"])[0]["status"] == "assessed_relevant"
    repeat = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Registration opens on Monday.", "h2", goal),
    )
    assert repeat.change_status == "unchanged"
    assert len(store.list_alerts()) == 1


def test_one_live_provider_call_per_check(tmp_path, monkeypatch) -> None:
    calls = {"n": 0}

    def supervise(goal, previous, current, page_text=None, **kwargs):
        calls["n"] += 1
        return SupervisedDecision(
            assessment=_assessment(False, "This change is outside the goal."),
            action=None,
            invoked=("analysis_agent",),
            fallback=False,
        )

    monkeypatch.setattr("app.services.monitoring.supervise_website_change", supervise)
    store = MonitorStore(str(tmp_path / "budget.db"))
    store.initialize()
    goal = "Tell me when registration opens."
    monitor = store.create_monitor(goal, "https://example.com/register")
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Applications are closed.", "h1", goal),
    )
    store.ensure_assessment_work(
        monitor["id"],
        "earlier-unit",
        previous_text="Applications are closed.",
        current_text="The cafeteria changed its menu.",
    )
    first = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Registration opens on Monday.", "h2", goal),
    )
    assert first.change_status == "pending"
    assert first.alert_id is None
    assert calls["n"] == 1
    assert any(
        row["status"] == "pending" for row in store.list_assessment_work(monitor["id"])
    )
    second = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Registration opens on Monday.", "h2", goal),
    )
    assert calls["n"] == 2
    assert second.alert_id is None
    assert all(
        row["status"] == "assessed_irrelevant"
        for row in store.list_assessment_work(monitor["id"])
    )


def test_pending_work_survives_reopening_the_database(tmp_path) -> None:
    path = str(tmp_path / "restart.db")
    store = MonitorStore(path)
    store.initialize()
    goal = "Tell me when the catalog adds a title."
    monitor = store.create_monitor(goal, "https://example.com/catalog")
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Catalog: Atlas", "h1", goal),
        assess_fn=lambda goal_text, previous, current: _assessment(False, "baseline"),
    )

    def limited(goal_text, previous, current):
        raise RuntimeError("tokens per minute")

    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Catalog: Atlas. Added: River Notes", "h2", goal),
        assess_fn=limited,
    )
    reopened = MonitorStore(path)
    reopened.initialize()
    work = reopened.list_assessment_work(monitor["id"])
    assert len(work) == 1
    assert work[0]["status"] == "pending"
    assert work[0]["attempts"] == 1
    assert work[0]["next_retry_at"] is not None
    assert "River Notes" in work[0]["current_text"]
    saved = reopened.get_monitor(monitor["id"])
    assert saved is not None
    assert saved["previous_content_hash"] == "h1"
    assert saved["latest_seen_hash"] == "h2"
    assert "River Notes" in (saved["latest_seen_content"] or "")


def test_successive_versions_keep_each_change_without_recreating_the_baseline(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "versions.db"))
    store.initialize()
    goal = "Tell me when a paper is added."
    monitor = store.create_monitor(goal, "https://example.com/papers")
    calls = {"n": 0}

    def limited(goal_text, previous, current):
        calls["n"] += 1
        raise RuntimeError("tokens per minute")

    pages = [
        "Version one stays.",
        "Version one stays. Paper Alpha added.",
        "Version one stays. Paper Alpha added. Paper Beta added.",
    ]
    for index, text in enumerate(pages, start=1):
        run_monitor_check(
            store,
            monitor["id"],
            run_fn=lambda goal, url, text=text, index=index: _page(text, f"h{index}", goal),
            assess_fn=limited,
        )
    repeated = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page(pages[-1], "h3", goal),
        assess_fn=limited,
    )
    work = store.list_assessment_work(monitor["id"])
    saved = store.get_monitor(monitor["id"])
    assert repeated.change_status == "pending"
    assert calls["n"] == 1
    assert len(work) == 2
    assert work[0]["previous_text"] == pages[0]
    assert "Paper Alpha" in work[0]["current_text"]
    assert "Paper Beta" not in work[0]["current_text"]
    assert "Paper Alpha" in work[1]["previous_text"]
    assert "Paper Beta" in work[1]["current_text"]
    assert work[1]["attempts"] == 0
    assert work[1]["next_retry_at"] is not None
    assert work[1]["next_retry_at"] > datetime.now(timezone.utc)
    assert saved is not None
    assert saved["previous_content_hash"] == "h1"
    assert saved["latest_seen_hash"] == "h3"
    assert saved["last_change"] == "pending"


def test_snapshot_advances_only_after_the_pending_versions_are_judged(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "advance.db"))
    store.initialize()
    goal = "Tell me when a paper is added."
    monitor = store.create_monitor(goal, "https://example.com/papers")

    def limited(goal_text, previous, current):
        raise RuntimeError("tokens per minute")

    pages = [
        "Version one stays.",
        "Version one stays. Paper Alpha added.",
        "Version one stays. Paper Alpha added. Paper Beta added.",
    ]
    for index, text in enumerate(pages, start=1):
        run_monitor_check(
            store,
            monitor["id"],
            run_fn=lambda goal, url, text=text, index=index: _page(text, f"h{index}", goal),
            assess_fn=limited,
        )
    held = store.get_monitor(monitor["id"])
    assert held is not None
    assert held["previous_content_hash"] == "h1"

    for row in store.list_assessment_work(monitor["id"]):
        store.save_assessment_work(
            monitor["id"],
            row["unit_id"],
            status="pending",
            attempts=row["attempts"],
            next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            last_error=row["last_error"],
            assessment_json=row["assessment_json"],
        )

    judged = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page(pages[-1], "h3", goal),
        assess_fn=lambda goal_text, previous, current: _assessment(False, "not a requested paper"),
    )
    finished = store.get_monitor(monitor["id"])
    assert judged.change_status == "changed"
    assert judged.meaningful_change is False
    assert judged.alert_id is None
    assert finished is not None
    assert finished["previous_content_hash"] == "h3"
    assert finished["previous_content"] == pages[-1]
    assert all(
        row["status"] == "assessed_irrelevant"
        for row in store.list_assessment_work(monitor["id"])
    )
    def reject(goal_text, previous, current):
        raise AssertionError("unchanged content must not be assessed")

    repeat = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page(pages[-1], "h3", goal),
        assess_fn=reject,
    )
    assert repeat.change_status == "unchanged"
    assert len(store.list_assessment_work(monitor["id"])) == 2
    assert store.list_alerts() == []
