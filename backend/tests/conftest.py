from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.models.schemas import ActionDecision, MeaningfulChangeAssessment


def _default_action(goal: str, analysis: MeaningfulChangeAssessment) -> ActionDecision:
    if analysis.meaningful_change and analysis.action_required:
        return ActionDecision(
            action_type="notify_user",
            human_loop_state="notification",
            summary=analysis.summary,
            reason=analysis.reason,
            user_notification=analysis.summary,
            requires_approval=False,
        )
    return ActionDecision(
        action_type="ignore",
        human_loop_state="no_action",
        summary=analysis.summary,
        reason=analysis.reason,
        requires_approval=False,
    )


def _supervised_without_live_model(goal, previous, current, page_text=None, **kwargs):
    """Keep API checks off Groq while still using the patched specialist functions."""
    from app.agent.human_loop import apply_human_loop_safety, detect_human_loop_block
    from app.agent.supervisor import SupervisedDecision
    from app.services import monitoring as monitoring_service

    assessment = monitoring_service.assess_page_change(goal, previous, current)
    blocked = detect_human_loop_block(page_text=page_text or current)
    action = None
    if assessment.meaningful_change or blocked is not None:
        action = apply_human_loop_safety(
            monitoring_service.decide_action(goal, assessment),
            page_text=page_text or current,
        )
    return SupervisedDecision(
        assessment=assessment,
        action=action,
        invoked=("analysis_agent",) if action is None else ("analysis_agent", "action_agent"),
        fallback=True,
    )


@pytest.fixture(autouse=True)
def stub_action_agent(monkeypatch) -> None:
    """Keep monitor-check tests off the live Action Agent / Groq path."""
    monkeypatch.setenv("GMAIL_MAILBOX_SYNC", "false")
    monkeypatch.setattr("app.services.monitoring.decide_action", _default_action)
    monkeypatch.setattr(
        "app.services.monitoring.supervise_website_change",
        _supervised_without_live_model,
    )


@pytest.fixture
def client(tmp_path, monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "")
    monkeypatch.setenv("WHATSAPP_RECIPIENT_PHONE", "")
    get_settings.cache_clear()

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client

    get_settings.cache_clear()


@pytest.fixture
def client(tmp_path, monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    get_settings.cache_clear()

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client

    get_settings.cache_clear()
