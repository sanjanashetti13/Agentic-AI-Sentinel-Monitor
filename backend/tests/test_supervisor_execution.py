import json

import pytest
from strands.models.model import Model

from app.agent.supervisor import (
    RateLimitedAfterAssessment,
    SupervisedDecision,
    supervise_website_change,
)
from app.models.schemas import ActionDecision, MeaningfulChangeAssessment, SentinelResult
from app.services.monitoring import MonitoringCheckError, run_monitor_check
from app.storage.database import MonitorStore


def _assessment(meaningful: bool) -> MeaningfulChangeAssessment:
    return MeaningfulChangeAssessment(
        meaningful_change=meaningful,
        summary="The observation changed." if meaningful else "The change is not the requested event.",
        reason="The goal is satisfied." if meaningful else "The change is not the requested event.",
        action_required=meaningful,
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


def _ignore_action(goal: str, analysis: MeaningfulChangeAssessment) -> ActionDecision:
    return ActionDecision(
        action_type="ignore",
        human_loop_state="no_action",
        summary=analysis.summary,
        reason=analysis.reason,
        requires_approval=False,
    )


def _tool_turn(name: str) -> list[dict]:
    return [
        {"messageStart": {"role": "assistant"}},
        {
            "contentBlockStart": {
                "contentBlockIndex": 0,
                "start": {"toolUse": {"name": name, "toolUseId": f"{name}-1"}},
            }
        },
        {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"toolUse": {"input": json.dumps({"task": "Use the supplied observations."})}},
            }
        },
        {"contentBlockStop": {"contentBlockIndex": 0}},
        {"messageStop": {"stopReason": "tool_use"}},
    ]


def _text_turn(text: str) -> list[dict]:
    return [
        {"messageStart": {"role": "assistant"}},
        {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}},
        {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"text": text},
            }
        },
        {"contentBlockStop": {"contentBlockIndex": 0}},
        {"messageStop": {"stopReason": "end_turn"}},
    ]


class ScriptedModel(Model):
    """Yields a fixed sequence of Strands stream events. No network calls."""

    def __init__(self, turns: list[list[dict]]) -> None:
        self._turns = list(turns)
        self._config: dict = {}

    def update_config(self, **model_config) -> None:
        self._config.update(model_config)

    def get_config(self):
        return self._config

    async def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):
        raise RuntimeError("structured output is not used")
        yield {}

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        if not self._turns:
            raise RuntimeError("scripted model has no turns left")
        for event in self._turns.pop(0):
            yield event


def _page(text: str, content_hash: str) -> SentinelResult:
    return SentinelResult(
        goal="goal",
        url="https://example.com/page",
        summary=text,
        tool_used=True,
        model="test",
        content_hash=content_hash,
        page_text=text,
    )


def test_supervisor_model_invokes_analysis_then_action_for_a_relevant_change() -> None:
    calls: list[str] = []

    def analyze(goal, previous, current):
        calls.append("analysis")
        assert "interview" in goal
        return _assessment(True)

    def act(goal, analysis):
        calls.append("action")
        assert analysis.meaningful_change is True
        return _alert_action(goal, analysis)

    decision = supervise_website_change(
        "Tell me when the page announces an interview.",
        "Office hours on Monday.",
        "Interview call for the applicant.",
        model=ScriptedModel([_tool_turn("analysis_agent"), _tool_turn("action_agent")]),
        analyze_fn=analyze,
        act_fn=act,
    )
    assert calls == ["analysis", "action"]
    assert decision.invoked == ("analysis_agent", "action_agent")
    assert decision.fallback is False
    assert decision.assessment.meaningful_change is True
    assert decision.action is not None
    assert decision.action.action_type == "create_alert"


def test_supervisor_model_does_not_call_action_for_an_irrelevant_change() -> None:
    calls: list[str] = []

    def analyze(goal, previous, current):
        calls.append("analysis")
        return _assessment(False)

    def act(goal, analysis):
        calls.append("action")
        return _alert_action(goal, analysis)

    decision = supervise_website_change(
        "Tell me when the page announces an interview.",
        "Lunch menu.",
        "Dinner menu.",
        model=ScriptedModel([_tool_turn("analysis_agent")]),
        analyze_fn=analyze,
        act_fn=act,
    )
    assert calls == ["analysis"]
    assert decision.invoked == ("analysis_agent",)
    assert decision.fallback is False
    assert decision.action is None
    assert decision.assessment.meaningful_change is False


def test_supervisor_without_tool_calls_falls_back_without_inventing_relevance() -> None:
    calls: list[str] = []

    def analyze(goal, previous, current):
        calls.append("analysis")
        return _assessment(False)

    def act(goal, analysis):
        calls.append("action")
        return _alert_action(goal, analysis)

    decision = supervise_website_change(
        "Tell me when the page announces an interview.",
        "Lunch menu.",
        "Dinner menu.",
        model=ScriptedModel([_text_turn("I decided this myself.")]),
        analyze_fn=analyze,
        act_fn=act,
    )
    assert calls == ["analysis"]
    assert decision.fallback is True
    assert decision.invoked == ()
    assert decision.assessment.meaningful_change is False
    assert decision.action is None


def test_action_rate_limit_keeps_the_analysis_result() -> None:
    calls: list[str] = []

    def analyze(goal, previous, current):
        calls.append("analysis")
        return _assessment(True)

    def act(goal, analysis):
        calls.append("action")
        raise RuntimeError("tokens per minute")

    with pytest.raises(RateLimitedAfterAssessment) as caught:
        supervise_website_change(
            "Tell me when the page announces an interview.",
            "Applications are closed.",
            "Registration opens on Monday.",
            model=ScriptedModel(
                [_tool_turn("analysis_agent"), _tool_turn("action_agent")]
            ),
            analyze_fn=analyze,
            act_fn=act,
        )
    assert calls == ["analysis", "action"]
    assert caught.value.assessment.meaningful_change is True
    assert caught.value.assessment.action_required is True


def test_supervisor_rate_limit_does_not_fall_back_or_alert(tmp_path, monkeypatch) -> None:
    def limited(goal, previous, current):
        raise RuntimeError("rate limit")

    monkeypatch.setattr(
        "app.services.monitoring.supervise_website_change",
        lambda *args, **kwargs: supervise_website_change(
            *args,
            model=ScriptedModel([_tool_turn("analysis_agent"), _text_turn("stopped")]),
            analyze_fn=limited,
            act_fn=_alert_action,
            **kwargs,
        ),
    )
    store = MonitorStore(str(tmp_path / "supervisor-limit.db"))
    store.initialize()
    monitor = store.create_monitor("Tell me about an interview.", "https://example.com/page")
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("before", "hash-1"),
    )
    result = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("after", "hash-2"),
    )
    assert result.change_status == "pending"
    assert result.alert_id is None
    assert store.list_alerts() == []


def test_check_invokes_supervisor_only_after_a_real_change(tmp_path, monkeypatch) -> None:
    calls: list[str] = []

    def supervise(goal, previous, current, page_text=None, **kwargs):
        calls.append("supervisor")
        meaningful = "interview" in (current or "").lower()
        assessment = _assessment(meaningful)
        action = _alert_action(goal, assessment) if meaningful else None
        return SupervisedDecision(
            assessment=assessment,
            action=action,
            invoked=("analysis_agent", "action_agent") if meaningful else ("analysis_agent",),
            fallback=False,
        )

    monkeypatch.setattr("app.services.monitoring.supervise_website_change", supervise)
    store = MonitorStore(str(tmp_path / "supervisor-check.db"))
    store.initialize()
    monitor = store.create_monitor(
        "Tell me when the page announces an interview.",
        "https://example.com/page",
    )
    baseline = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Lunch menu.", "hash-1"),
    )
    assert baseline.change_status == "baseline"
    assert calls == []

    irrelevant = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Dinner menu.", "hash-2"),
    )
    assert irrelevant.change_status == "changed"
    assert irrelevant.meaningful_change is False
    assert irrelevant.alert_id is None
    assert calls == ["supervisor"]

    relevant = run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("Interview call.", "hash-3"),
    )
    assert relevant.alert_id
    assert store.list_alerts()[0]["content_hash"] == "hash-3"
    assert calls == ["supervisor", "supervisor"]


def test_supervisor_model_error_falls_back_and_still_refuses_an_unsupported_alert() -> None:
    calls: list[str] = []

    class BrokenModel(ScriptedModel):
        async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
            raise RuntimeError("provider unavailable")
            yield {}

    def analyze(goal, previous, current):
        calls.append("analysis")
        return _assessment(False)

    decision = supervise_website_change(
        "Tell me when the page announces an interview.",
        "Lunch menu.",
        "Dinner menu.",
        model=BrokenModel([]),
        analyze_fn=analyze,
        act_fn=_ignore_action,
    )
    assert calls == ["analysis"]
    assert decision.fallback is True
    assert decision.assessment.action_required is False
    assert decision.action is None


def test_non_rate_limit_supervisor_failure_on_a_check_is_an_analysis_error(tmp_path, monkeypatch) -> None:
    def explode(*args, **kwargs):
        raise RuntimeError("assessment backend unavailable")

    monkeypatch.setattr("app.services.monitoring.supervise_website_change", explode)
    store = MonitorStore(str(tmp_path / "supervisor-error.db"))
    store.initialize()
    monitor = store.create_monitor("Tell me about an interview.", "https://example.com/page")
    run_monitor_check(
        store,
        monitor["id"],
        run_fn=lambda goal, url: _page("before", "hash-1"),
    )
    with pytest.raises(MonitoringCheckError) as exc:
        run_monitor_check(
            store,
            monitor["id"],
            run_fn=lambda goal, url: _page("after", "hash-2"),
        )
    assert exc.value.code == "analysis_error"
    assert store.list_alerts() == []
