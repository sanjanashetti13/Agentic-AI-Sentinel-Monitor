from app.models.schemas import ActionDecision, MeaningfulChangeAssessment, SentinelResult
from app.services.monitoring import run_monitor_check
from app.storage.database import MonitorStore


def _result(
    summary: str,
    content_hash: str,
    page_text: str | None = None,
) -> SentinelResult:
    return SentinelResult(
        goal="Tell me if the application deadline changes",
        url="https://example.com",
        summary=summary,
        tool_used=True,
        model="openai/gpt-oss-20b",
        content_hash=content_hash,
        page_text=page_text,
    )


def _assessment(
    *,
    meaningful_change: bool,
    summary: str,
    reason: str,
    action_required: bool,
) -> MeaningfulChangeAssessment:
    return MeaningfulChangeAssessment(
        meaningful_change=meaningful_change,
        summary=summary,
        reason=reason,
        action_required=action_required,
    )


def _raise_if_assessed(goal: str, previous_text: str | None, current_text: str | None):
    raise AssertionError("Meaningful-change analysis should not run.")


def _store(tmp_path) -> tuple[MonitorStore, dict]:
    store = MonitorStore(str(tmp_path / "alerts.db"))
    store.initialize()
    monitor = store.create_monitor(
        "Tell me if the application deadline changes",
        "https://example.com",
    )
    return store, monitor


def _baseline(store: MonitorStore, monitor_id: str) -> None:
    run_monitor_check(
        store,
        monitor_id,
        run_fn=lambda goal, url: _result(
            "Deadline is 1 May 2026.",
            "hash-1",
            page_text="Deadline: 1 May 2026",
        ),
        assess_fn=_raise_if_assessed,
    )


def test_baseline_does_not_create_an_alert(tmp_path) -> None:
    store, monitor = _store(tmp_path)
    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result(
            "Deadline is 1 May 2026.",
            "hash-1",
            page_text="Deadline: 1 May 2026",
        ),
        assess_fn=_raise_if_assessed,
    )

    assert result.change_status == "baseline"
    assert result.alert_id is None
    assert store.list_alerts() == []


def test_unchanged_does_not_create_an_alert(tmp_path) -> None:
    store, monitor = _store(tmp_path)
    _baseline(store, monitor["id"])

    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result(
            "Deadline is still 1 May 2026.",
            "hash-1",
            page_text="Deadline: 1 May 2026",
        ),
        assess_fn=_raise_if_assessed,
    )

    assert result.change_status == "unchanged"
    assert result.alert_id is None
    assert store.list_alerts() == []


def test_meaningful_changed_check_creates_an_alert(tmp_path) -> None:
    store, monitor = _store(tmp_path)
    _baseline(store, monitor["id"])

    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result(
            "Deadline is now 15 May 2026.",
            "hash-2",
            page_text="Deadline: 15 May 2026",
        ),
        assess_fn=lambda goal, previous_text, current_text: _assessment(
            meaningful_change=True,
            summary="The deadline changed to 15 May 2026.",
            reason="The date in the current page differs from the previous page.",
            action_required=True,
        ),
    )

    assert result.change_status == "changed"
    assert result.alert_id is not None
    alerts = store.list_alerts()
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["alert_id"] == result.alert_id
    assert alert["id"] == result.alert_id
    assert alert["monitor_id"] == monitor["id"]
    assert alert["content_hash"] == "hash-2"
    assert alert["summary"] == "The deadline changed to 15 May 2026."
    assert alert["reason"] == "The date in the current page differs from the previous page."
    assert alert["action_required"] is True
    assert alert["status"] == "pending"
    assert "Deadline:" not in alert["summary"]


def test_irrelevant_changed_check_does_not_create_an_alert(tmp_path) -> None:
    store, monitor = _store(tmp_path)
    _baseline(store, monitor["id"])

    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result(
            "Footer year changed.",
            "hash-2",
            page_text="Deadline: 1 May 2026. Copyright 2026.",
        ),
        assess_fn=lambda goal, previous_text, current_text: _assessment(
            meaningful_change=False,
            summary="Only the copyright year changed.",
            reason="The deadline is unchanged.",
            action_required=False,
        ),
    )

    assert result.change_status == "changed"
    assert result.meaningful_change is False
    assert result.alert_id is None
    assert store.list_alerts() == []


def test_action_required_false_does_not_create_an_alert(tmp_path) -> None:
    store, monitor = _store(tmp_path)
    _baseline(store, monitor["id"])

    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result(
            "A related note was added.",
            "hash-2",
            page_text="Deadline: 1 May 2026. See FAQ.",
        ),
        assess_fn=lambda goal, previous_text, current_text: _assessment(
            meaningful_change=True,
            summary="A related note was added, but no action is needed yet.",
            reason="The deadline itself did not change.",
            action_required=False,
        ),
        action_fn=lambda goal, analysis: ActionDecision(
            action_type="create_alert",
            human_loop_state="notification",
            summary="alert",
            reason="alert",
            requires_approval=False,
        ),
    )

    assert result.change_status == "changed"
    assert result.meaningful_change is True
    assert result.action_required is False
    assert result.alert_id is None
    assert store.list_alerts() == []


def test_create_alert_with_no_action_state_still_alerts(tmp_path) -> None:
    store, monitor = _store(tmp_path)
    _baseline(store, monitor["id"])

    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result(
            "Interview call for Sanjana.",
            "hash-2",
            page_text="Interview call for Sanjana. To be reporting in the next 5 mins",
        ),
        assess_fn=lambda goal, previous_text, current_text: _assessment(
            meaningful_change=True,
            summary="Interview call for Sanjana.",
            reason="The page calls Sanjana for an interview.",
            action_required=True,
        ),
        action_fn=lambda goal, analysis: ActionDecision(
            action_type="create_alert",
            human_loop_state="no_action",
            summary="Interview call for Sanjana detected",
            reason=analysis.reason,
        ),
    )

    assert result.alert_id is not None
    assert result.human_loop_state == "notification"
    assert len(store.list_alerts()) == 1


def test_duplicate_check_does_not_create_duplicate_alerts(tmp_path) -> None:
    store, monitor = _store(tmp_path)
    _baseline(store, monitor["id"])

    first = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result(
            "Deadline is now 15 May 2026.",
            "hash-2",
            page_text="Deadline: 15 May 2026",
        ),
        assess_fn=lambda goal, previous_text, current_text: _assessment(
            meaningful_change=True,
            summary="The deadline changed to 15 May 2026.",
            reason="The date changed.",
            action_required=True,
        ),
    )
    assert first.alert_id is not None
    assert len(store.list_alerts()) == 1

    unchanged = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result(
            "Deadline is still 15 May 2026.",
            "hash-2",
            page_text="Deadline: 15 May 2026",
        ),
        assess_fn=_raise_if_assessed,
    )
    assert unchanged.change_status == "unchanged"
    assert unchanged.alert_id is None
    assert len(store.list_alerts()) == 1

    later = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result(
            "Deadline is now 1 June 2026.",
            "hash-3",
            page_text="Deadline: 1 June 2026",
        ),
        assess_fn=lambda goal, previous_text, current_text: _assessment(
            meaningful_change=True,
            summary="The deadline changed to 1 June 2026.",
            reason="The date changed again.",
            action_required=True,
        ),
    )
    assert later.alert_id != first.alert_id
    assert len(store.list_alerts()) == 2
    first_alert = store.get_alert(first.alert_id)
    assert first_alert is not None
    assert first_alert["status"] == "pending"
    assert first_alert["content_hash"] == "hash-2"
    later_alert = store.get_alert(later.alert_id)
    assert later_alert is not None
    assert later_alert["status"] == "pending"
    assert later_alert["content_hash"] == "hash-3"
    assert "1 June" in later_alert["summary"]

    acknowledged = store.set_alert_status(first.alert_id, "acknowledged")
    assert acknowledged is not None
    assert acknowledged["status"] == "acknowledged"

    after_ack = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result(
            "Applications are now closed.",
            "hash-4",
            page_text="Applications closed",
        ),
        assess_fn=lambda goal, previous_text, current_text: _assessment(
            meaningful_change=True,
            summary="Applications closed.",
            reason="The process ended.",
            action_required=True,
        ),
    )
    assert after_ack.alert_id is not None
    assert after_ack.alert_id != first.alert_id
    assert after_ack.alert_id != later.alert_id
    assert len(store.list_alerts()) == 3


def _flip_back_and_forth(store: MonitorStore, monitor_id: str, *, repeat: bool) -> list:
    """Page goes A -> B -> A -> B; B is the event the goal cares about."""

    def check(text: str, content_hash: str, meaningful: bool):
        return run_monitor_check(
            store,
            monitor_id,
            run_fn=lambda goal, url: _result(text, content_hash, page_text=text),
            assess_fn=lambda goal, previous_text, current_text: MeaningfulChangeAssessment(
                meaningful_change=meaningful,
                summary=text,
                reason="Test.",
                action_required=meaningful,
                repeat_requested=repeat,
            ),
        )

    _baseline(store, monitor_id)
    first = check("Deadline: 1 June 2026", "hash-2", True)
    check("Deadline: 1 May 2026", "hash-1", False)
    second = check("Deadline: 1 June 2026", "hash-2", True)
    return [first, second]


def test_same_event_again_alerts_once_unless_the_goal_asks_for_repeats(tmp_path) -> None:
    store, monitor = _store(tmp_path)
    first, second = _flip_back_and_forth(store, monitor["id"], repeat=False)
    assert first.alert_id is not None and second.alert_id is None
    assert len(store.list_alerts()) == 1

    store2 = MonitorStore(str(tmp_path / "repeat.db"))
    store2.initialize()
    repeating = store2.create_monitor("Tell me every time the deadline changes", "https://example.com")
    first, second = _flip_back_and_forth(store2, repeating["id"], repeat=True)
    assert first.alert_id is not None and second.alert_id is not None
    assert first.alert_id != second.alert_id
    assert [a["content_hash"] for a in store2.list_alerts()] == ["hash-2", "hash-2"]


def test_dismissed_event_can_alert_again(tmp_path) -> None:
    store, monitor = _store(tmp_path)
    first, _ = _flip_back_and_forth(store, monitor["id"], repeat=False)
    store.set_alert_status(first.alert_id, "dismissed")
    assert store.list_alerts() == []
    again = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result("Deadline: 1 May 2026", "hash-1", page_text="Deadline: 1 May 2026"),
        assess_fn=lambda goal, previous_text, current_text: _assessment(
            meaningful_change=False, summary="Back.", reason="Test.", action_required=False
        ),
    )
    assert again.alert_id is None
    back = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result("Deadline: 1 June 2026", "hash-2", page_text="Deadline: 1 June 2026"),
        assess_fn=lambda goal, previous_text, current_text: _assessment(
            meaningful_change=True, summary="Changed.", reason="Test.", action_required=True
        ),
    )
    assert back.alert_id is not None and len(store.list_alerts()) == 1


def test_create_alert_without_since_stays_once_only(tmp_path) -> None:
    store, monitor = _store(tmp_path)
    one = store.create_alert(monitor["id"], content_hash="h", summary="s", reason="r", action_required=True)
    two = store.create_alert(monitor["id"], content_hash="h", summary="s", reason="r", action_required=True)
    assert one["alert_id"] == two["alert_id"] and len(store.list_alerts()) == 1


def test_item_that_flickers_out_and_back_alerts_once(tmp_path) -> None:
    """A page that briefly loses an item and shows it again with a new fingerprint."""
    from app.models.schemas import ItemLink

    store, monitor = _store(tmp_path)
    _baseline(store, monitor["id"])
    video = "https://video.example.com/watch?v=abc&pp=x"

    def check(text: str, content_hash: str, links: list[str]):
        return run_monitor_check(
            store,
            monitor["id"],
            run_fn=lambda goal, url: _result(text, content_hash, page_text=text).model_copy(
                update={"source_links": [f"Test1321 | {link}" for link in links]}
            ),
            assess_fn=lambda goal, previous_text, current_text: MeaningfulChangeAssessment(
                meaningful_change=bool(links),
                summary=text,
                reason="Test.",
                action_required=bool(links),
                new_item_links=[ItemLink(title="Test1321", url=url) for url in links],
            ),
        )

    first = check("Videos: Test1321 1 min ago", "hash-2", [video])
    check("Videos: (loading)", "hash-x", [])
    again = check("Videos: Test1321 3 min ago", "hash-3", ["https://VIDEO.example.com/watch?pp=x&v=abc"])
    assert first.alert_id is not None and again.alert_id is None
    assert len(store.list_alerts()) == 1

    reupload = check("Videos: Test1321 just now", "hash-4", ["https://video.example.com/watch?v=new"])
    assert reupload.alert_id is not None and len(store.list_alerts()) == 2


def test_monitor_being_checked_is_not_handed_out_again(tmp_path) -> None:
    from app.services import monitoring

    store, monitor = _store(tmp_path)
    assert [m["id"] for m in monitoring.due_website_monitors(store)] == [monitor["id"]]
    lock = monitoring._lock_for(monitor["id"])
    lock.acquire()
    try:
        assert monitoring.due_website_monitors(store) == []
    finally:
        lock.release()
    assert [m["id"] for m in monitoring.due_website_monitors(store)] == [monitor["id"]]
