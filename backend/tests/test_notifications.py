from app.models.schemas import NotificationResult
from app.services.monitoring import run_monitor_check
from app.services.notifications import (
    MockNotificationService,
    NotificationError,
    NotificationService,
    notify_alert,
)
from app.storage.database import MonitorStore
from tests.test_alerts import _assessment, _result


class _Recorder(NotificationService):
    channel = "recorder"

    def __init__(self) -> None:
        self.messages: list[str] = []
        self.fail = False

    def send(self, text: str) -> NotificationResult:
        if self.fail:
            raise NotificationError("notification_failure", "The provider rejected the message.")
        self.messages.append(text)
        return NotificationResult(
            sent=True,
            channel=self.channel,
            status="sent",
            mocked=False,
            message="The provider accepted the message.",
        )


def _service(recorder: _Recorder):
    return lambda: recorder


def test_saved_alert_is_not_delivery_and_a_sent_alert_is_not_repeated(tmp_path, monkeypatch) -> None:
    recorder = _Recorder()
    monkeypatch.setattr("app.services.notifications.get_notification_service", _service(recorder))
    store = MonitorStore(str(tmp_path / "notify.db"))
    store.initialize()
    monitor = store.create_monitor("Tell me if the deadline changes.", "https://example.com/register")
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result("Deadline is 1 May 2026.", "hash-1", "Deadline: 1 May 2026"),
        assess_fn=lambda goal, previous, current: _assessment(
            meaningful_change=False,
            summary="baseline",
            reason="baseline",
            action_required=False,
        ),
    )
    opened = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result("Deadline is 15 May 2026.", "hash-2", "Deadline: 15 May 2026"),
        assess_fn=lambda goal, previous, current: _assessment(
            meaningful_change=True,
            summary="The deadline changed.",
            reason="The date changed.",
            action_required=True,
        ),
    )
    repeat = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result("Deadline is 15 May 2026.", "hash-2", "Deadline: 15 May 2026"),
        assess_fn=lambda goal, previous, current: _assessment(
            meaningful_change=True,
            summary="The deadline changed.",
            reason="The date changed.",
            action_required=True,
        ),
    )
    again = notify_alert(store, opened.alert_id)
    stored = store.get_alert(opened.alert_id)
    assert opened.notification_status == "sent"
    assert opened.alert_id
    assert repeat.alert_id is None
    assert len(store.list_alerts()) == 1
    assert len(recorder.messages) == 1
    assert again.status == "skipped"
    assert again.sent is False
    assert stored["notification_status"] == "sent"


def test_provider_failure_is_stored_and_can_be_retried_once(tmp_path, monkeypatch) -> None:
    recorder = _Recorder()
    recorder.fail = True
    monkeypatch.setattr("app.services.notifications.get_notification_service", _service(recorder))
    store = MonitorStore(str(tmp_path / "fail.db"))
    store.initialize()
    monitor = store.create_monitor("Tell me if the deadline changes.", "https://example.com/register")
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result("Deadline is 1 May 2026.", "hash-1", "Deadline: 1 May 2026"),
        assess_fn=lambda goal, previous, current: _assessment(
            meaningful_change=False,
            summary="baseline",
            reason="baseline",
            action_required=False,
        ),
    )
    failed = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _result("Deadline is 15 May 2026.", "hash-2", "Deadline: 15 May 2026"),
        assess_fn=lambda goal, previous, current: _assessment(
            meaningful_change=True,
            summary="The deadline changed.",
            reason="The date changed.",
            action_required=True,
        ),
    )
    stored = store.get_alert(failed.alert_id)
    assert failed.notification_status == "failed"
    assert stored["notification_status"] == "failed"
    assert len(store.list_alerts()) == 1
    assert recorder.messages == []
    recorder.fail = False
    retried = notify_alert(store, failed.alert_id)
    assert retried.sent is True
    assert len(recorder.messages) == 1
    assert notify_alert(store, failed.alert_id).status == "skipped"
    assert len(recorder.messages) == 1


def test_unconfigured_provider_is_not_reported_as_delivered(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "mock.db"))
    store.initialize()
    monitor = store.create_monitor("Tell me if the deadline changes.", "https://example.com/register")
    alert = store.create_alert(
        monitor["id"],
        content_hash="hash-1",
        summary="The deadline changed.",
        reason="The date changed.",
        action_required=True,
        user_notification="The deadline changed.",
    )
    result = notify_alert(store, alert["alert_id"], service=MockNotificationService())
    assert result.sent is False
    assert result.mocked is True
    assert result.status == "disabled"
    assert store.get_alert(alert["alert_id"])["notification_status"] == "disabled"
