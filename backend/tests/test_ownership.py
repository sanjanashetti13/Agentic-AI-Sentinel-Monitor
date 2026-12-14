from fastapi.testclient import TestClient

from app.config import get_settings


def _create(client: TestClient, goal: str = "Watch this page.") -> dict:
    response = client.post(
        "/api/monitors",
        json={"goal": goal, "url": "https://example.com/owned"},
    )
    assert response.status_code == 200
    return response.json()


def test_owner_can_list_get_patch_and_delete(client: TestClient) -> None:
    created = _create(client)
    listed = client.get("/api/monitors")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["monitors"]] == [created["id"]]

    detail = client.get(f"/api/monitors/{created['id']}")
    assert detail.status_code == 200
    assert detail.json()["goal"] == "Watch this page."

    paused = client.patch(f"/api/monitors/{created['id']}", json={"enabled": False})
    assert paused.status_code == 200
    assert paused.json()["enabled"] is False

    deleted = client.delete(f"/api/monitors/{created['id']}")
    assert deleted.status_code == 204
    assert client.get(f"/api/monitors/{created['id']}").status_code == 404


def test_other_browser_cannot_use_a_guessed_monitor_id(client: TestClient) -> None:
    created = _create(client, "Only the owner should see this.")
    stranger = TestClient(client.app)

    assert stranger.get("/api/monitors").json()["monitors"] == []
    assert stranger.get(f"/api/monitors/{created['id']}").status_code == 404
    assert stranger.patch(
        f"/api/monitors/{created['id']}",
        json={"enabled": False},
    ).status_code == 404
    assert stranger.delete(f"/api/monitors/{created['id']}").status_code == 404
    assert stranger.post(f"/api/monitors/{created['id']}/check").status_code == 404
    assert client.get(f"/api/monitors/{created['id']}").status_code == 200


def test_missing_monitor_and_alert_ids_stay_not_found(client: TestClient) -> None:
    assert client.get("/api/monitors/missing").status_code == 404
    assert client.patch("/api/monitors/missing", json={"enabled": True}).status_code == 404
    assert client.delete("/api/monitors/missing").status_code == 404
    assert client.post("/api/monitors/missing/check").status_code == 404
    assert client.get("/api/alerts/missing").status_code == 404
    assert client.patch("/api/alerts/missing", json={"status": "dismissed"}).status_code == 404
    assert client.post("/api/alerts/missing/notify").status_code == 404


def test_other_browser_cannot_use_a_guessed_alert_id(client: TestClient, monkeypatch) -> None:
    created = _create(client, "Tell me if the application deadline changes")
    store = client.app.state.store
    alert = store.create_alert(
        created["id"],
        content_hash="hash-owned",
        summary="Deadline changed.",
        reason="The date changed.",
        action_required=True,
        action_type="create_alert",
        human_loop_state="notification",
    )
    alert_id = alert["alert_id"]
    stranger = TestClient(client.app)

    assert [item["id"] for item in client.get("/api/alerts").json()["alerts"]] == [alert_id]
    assert stranger.get("/api/alerts").json()["alerts"] == []
    assert stranger.get(f"/api/alerts/{alert_id}").status_code == 404
    assert stranger.patch(
        f"/api/alerts/{alert_id}",
        json={"status": "dismissed"},
    ).status_code == 404
    assert stranger.post(f"/api/alerts/{alert_id}/notify").status_code == 404
    assert client.get(f"/api/alerts/{alert_id}").json()["status"] == "pending"


def test_scheduler_lists_website_monitors_without_a_browser_cookie(client: TestClient) -> None:
    owned = _create(client, "Schedule this website.")
    client.post(
        "/api/monitors",
        json={"goal": "Mail goal", "kind": "gmail"},
    )
    stranger = TestClient(client.app)
    token = get_settings().scheduler_token
    denied = stranger.get("/api/internal/scheduler/monitors")
    assert denied.status_code == 404

    allowed = stranger.get(
        "/api/internal/scheduler/monitors",
        headers={"X-Sentinel-Scheduler": token},
    )
    assert allowed.status_code == 200
    body = allowed.json()["monitors"]
    assert body == [{"id": owned["id"], "enabled": True, "kind": "website"}]
    assert "goal" not in body[0]
    assert stranger.get("/api/monitors").json()["monitors"] == []


def test_scheduler_can_check_without_owning_the_browser_session(client: TestClient, monkeypatch) -> None:
    created = _create(client)
    token = get_settings().scheduler_token

    def fake_run(store, monitor_id, **kwargs):
        from datetime import datetime, timezone

        from app.models.schemas import MonitorCheckResponse

        return MonitorCheckResponse(
            monitor_id=monitor_id,
            goal="Watch this page.",
            url="https://example.com/owned",
            status="unchanged",
            changed=False,
            change_status="unchanged",
            hash_changed=False,
            summary="Unchanged.",
            checked_at=datetime.now(timezone.utc),
            tool_used=True,
            content_hash="hash",
            result_status="unchanged",
        )

    monkeypatch.setattr("app.main.run_monitor_check", fake_run)
    stranger = TestClient(client.app)
    denied = stranger.post(f"/api/monitors/{created['id']}/check")
    assert denied.status_code == 404
    allowed = stranger.post(
        f"/api/monitors/{created['id']}/check",
        headers={"X-Sentinel-Scheduler": token},
    )
    assert allowed.status_code == 200
    assert allowed.json()["change_status"] == "unchanged"
