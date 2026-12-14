from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
from typing import Any

from strands import Agent, tool
from strands.hooks import HookProvider, HookRegistry
from strands.hooks.events import BeforeModelCallEvent

from app.agent.action_agent import decide_action
from app.agent.human_loop import apply_human_loop_safety, detect_human_loop_block
from app.agent.sentinel_agent import (
    ACTION_PROMPT,
    ANALYSIS_PROMPT,
    SUPERVISOR_PROMPT,
    SYSTEM_PROMPT,
    AgentConfigError,
    _final_text,
    assess_page_change,
    create_action_agent,
    create_analysis_agent,
    create_model,
    create_monitoring_agent,
    parse_structured_payload,
)
from app.models.schemas import (
    ActionDecision,
    ChangeAnalysis,
    MeaningfulChangeAssessment,
    MonitoringObservation,
    SentinelResult,
    SupervisorResult,
)
from app.services.usage_log import (
    configured_model_name,
    failure_outcome,
    provider_usage,
    record_model_call,
)

logger = logging.getLogger("sentinel.supervisor")


def create_supervisor_agent(
    model: Any | None = None,
    *,
    monitoring_agent: Agent | None = None,
    analysis_agent: Agent | None = None,
    action_agent: Agent | None = None,
) -> Agent:
    """Create the Supervisor Agent with specialist agents as tools."""
    shared_model = model or create_model()
    monitoring = monitoring_agent or create_monitoring_agent(model=shared_model)
    analysis = analysis_agent or create_analysis_agent(model=shared_model)
    action = action_agent or create_action_agent(model=shared_model)
    return Agent(
        name="supervisor_agent",
        description="Coordinates Sentinel's specialist monitoring, analysis, and action agents.",
        model=shared_model,
        system_prompt=SUPERVISOR_PROMPT,
        tools=[
            monitoring.as_tool(
                name="monitoring_agent",
                description="Obtain a structured observation from a supported source.",
            ),
            analysis.as_tool(
                name="analysis_agent",
                description=(
                    "Decide whether a hash-detected change is meaningful "
                    "for the user's goal."
                ),
            ),
            action.as_tool(
                name="action_agent",
                description="Decide the next alert, notification, or approval action.",
            ),
        ],
        callback_handler=None,
    )


def coordinate_changed_check(
    goal: str,
    previous_text: str | None,
    current_text: str | None,
    *,
    analyze_fn: Callable[[str, str | None, str | None], MeaningfulChangeAssessment]
    | None = None,
    act_fn: Callable[[str, MeaningfulChangeAssessment], ActionDecision] | None = None,
) -> SupervisorResult:
    """Supervisor workflow for an already-detected content change.

    Hash comparison stays outside the agents. This only coordinates
    Analysis then Action, then synthesizes a structured result.
    """
    analyze = analyze_fn or assess_page_change
    analysis = analyze(goal, previous_text, current_text)
    change_analysis = ChangeAnalysis.model_validate(analysis.model_dump())
    act = act_fn or decide_action
    action = act(goal, change_analysis)
    return SupervisorResult(
        goal=goal,
        change_status="changed",
        observation=MonitoringObservation(
            source_type="webpage",
            summary=change_analysis.summary,
            page_text=current_text,
        ),
        analysis=change_analysis,
        action=action,
        summary=action.user_notification or action.summary or change_analysis.summary,
        agents_invoked=["analysis_agent", "action_agent"],
    )


def run_supervisor(
    goal: str,
    url: str,
    *,
    agent: Agent | None = None,
) -> str:
    """LLM-led Supervisor coordination for an open-ended request."""
    supervisor = agent or create_supervisor_agent()
    prompt = (
        f"User goal: {goal.strip()}\n"
        f"Source URL: {url.strip()}\n\n"
        "Coordinate the specialist agents as needed and return a concise "
        "final result."
    )
    result = supervisor(prompt)
    return _final_text(result)


def specialist_prompts() -> dict[str, str]:
    return {
        "monitoring_agent": SYSTEM_PROMPT,
        "analysis_agent": ANALYSIS_PROMPT,
        "action_agent": ACTION_PROMPT,
        "supervisor_agent": SUPERVISOR_PROMPT,
    }


CHANGE_SUPERVISOR_INSTRUCTIONS = """
A webpage check already fetched the page and SHA-256 already detected a
non-equivalent text change. Do not fetch the page again.

Call the analysis_agent tool exactly once. Pass the user goal. The
observations are already available to that tool, so do not paste the page
text into the tool input or repeat it. After that tool returns:
- if meaningful_change is false, stop and do not call action_agent
- if meaningful_change is true, call the action_agent tool exactly once

Do not invent the relevance decision yourself. Use only the tool results.
""".strip()


@dataclass(frozen=True)
class SupervisedDecision:
    """Decision produced by the supervisor model or by the direct fallback."""

    assessment: MeaningfulChangeAssessment
    action: ActionDecision | None
    invoked: tuple[str, ...]
    fallback: bool


class RateLimitedAfterAssessment(Exception):
    """Analysis finished, then a later model call was rate limited.

    The assessment is retained so the retry does not repeat it. No action
    or alert is implied by this exception.
    """

    def __init__(self, assessment: MeaningfulChangeAssessment) -> None:
        self.assessment = assessment
        super().__init__("rate limit after assessment")


def _rate_limited(exc: BaseException) -> bool:
    from app.services.monitoring import _is_model_rate_limit

    return _is_model_rate_limit(exc)


def _raise_preserved_rate_limit(exc: BaseException, state: dict[str, Any]) -> None:
    """Keep a finished analysis when a later call is rate limited.

    A rate limit before analysis still propagates unchanged. A rate limit
    after analysis is not turned into a relevance decision or a second
    analysis call.
    """
    stored_error = state.get("error")
    rate_error = exc if _rate_limited(exc) else None
    if rate_error is None and isinstance(stored_error, BaseException) and _rate_limited(stored_error):
        rate_error = stored_error
    if rate_error is None:
        return
    assessment = state.get("assessment")
    if isinstance(assessment, MeaningfulChangeAssessment):
        raise RateLimitedAfterAssessment(assessment) from rate_error
    raise rate_error


class _StopWhenSpecialistsFinish(HookProvider):
    """Skip a provider call once the required specialist result is stored.

    The Supervisor model still chooses analysis, and action when the
    assessment is meaningful. A later acknowledgement turn is not sent.
    """

    def __init__(
        self,
        state: dict[str, Any],
        *,
        page_text: str | None,
        current_text: str | None,
    ) -> None:
        self._state = state
        self._page_text = page_text
        self._current_text = current_text

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeModelCallEvent, self._before_model)

    def _before_model(self, event: BeforeModelCallEvent) -> None:
        if self._state.get("error"):
            return
        assessment = self._state.get("assessment")
        if not isinstance(assessment, MeaningfulChangeAssessment):
            return
        blocked = detect_human_loop_block(page_text=self._page_text or self._current_text)
        needs_action = bool(assessment.meaningful_change or blocked is not None)
        if needs_action and not isinstance(self._state.get("action"), ActionDecision):
            return
        event.cancel = "specialist_result_complete"


def _direct_specialists(
    goal: str,
    previous_text: str | None,
    current_text: str | None,
    *,
    page_text: str | None,
    analyze_fn: Callable[[str, str | None, str | None], MeaningfulChangeAssessment],
    act_fn: Callable[[str, MeaningfulChangeAssessment], ActionDecision],
) -> SupervisedDecision:
    """Call Analysis, then Action only when the change is meaningful or blocked.

    This path does not invent booleans. A failure here propagates.
    """
    assessment = analyze_fn(goal, previous_text, current_text)
    blocked = detect_human_loop_block(page_text=page_text or current_text)
    action = None
    if assessment.meaningful_change or blocked is not None:
        action = apply_human_loop_safety(
            act_fn(goal, assessment),
            page_text=page_text or current_text,
        )
    return SupervisedDecision(
        assessment=assessment,
        action=action,
        invoked=(),
        fallback=True,
    )


def supervise_website_change(
    goal: str,
    previous_text: str | None,
    current_text: str | None,
    *,
    page_text: str | None = None,
    model: Any | None = None,
    analyze_fn: Callable[[str, str | None, str | None], MeaningfulChangeAssessment]
    | None = None,
    act_fn: Callable[[str, MeaningfulChangeAssessment], ActionDecision] | None = None,
) -> SupervisedDecision:
    """Ask the Supervisor model to invoke Analysis, then Action if needed.

    The specialist tools call the existing analysis and action functions, so
    their prompts stay the same. Malformed supervisor output falls back to
    those functions directly. Rate limits are not converted into a decision.
    """
    analyze = analyze_fn or assess_page_change
    act = act_fn or decide_action
    state: dict[str, Any] = {"order": [], "assessment": None, "action": None, "error": None}

    @tool(name="analysis_agent")
    def analysis_agent(task: str) -> str:
        """Decide whether the already-detected page change matches the user's goal.

        Args:
            task: The goal and the previous and current observations.
        """
        state["order"].append("analysis_agent")
        try:
            state["assessment"] = analyze(goal, previous_text, current_text)
        except Exception as exc:
            state["error"] = exc
            if _rate_limited(exc):
                return "The analysis model is rate limited."
            raise
        return state["assessment"].model_dump_json()

    @tool(name="action_agent")
    def action_agent(task: str) -> str:
        """Choose ignore, alert, notify, or approval from the analysis result.

        Args:
            task: The analysis result to act on.
        """
        state["order"].append("action_agent")
        assessment = state["assessment"]
        if not isinstance(assessment, MeaningfulChangeAssessment):
            return "analysis_agent has not produced a result yet."
        try:
            decision = apply_human_loop_safety(
                act(goal, assessment),
                page_text=page_text or current_text,
            )
        except Exception as exc:
            state["error"] = exc
            if _rate_limited(exc):
                return "The action model is rate limited."
            raise
        state["action"] = decision
        return decision.model_dump_json()

    supervisor = Agent(
        name="supervisor_agent",
        description="Coordinates analysis and action after a hash-detected page change.",
        model=model or create_model(),
        system_prompt=SUPERVISOR_PROMPT + "\n\n" + CHANGE_SUPERVISOR_INSTRUCTIONS,
        tools=[analysis_agent, action_agent],
        hooks=[
            _StopWhenSpecialistsFinish(
                state,
                page_text=page_text,
                current_text=current_text,
            )
        ],
        callback_handler=None,
        retry_strategy=None,
    )
    prompt = (
        "The page was already fetched. The normalized text changed. "
        "analysis_agent already has both observations.\n\n"
        f"User monitoring goal:\n{goal.strip()}\n\n"
        "Call analysis_agent once. Call action_agent afterward only if "
        "meaningful_change is true. Do not paste the page text."
    )
    try:
        result = supervisor(prompt, limits={"turns": 4})
        record_model_call(
            "supervisor_agent",
            configured_model_name(),
            "success",
            provider_usage(result),
        )
    except AgentConfigError:
        raise
    except Exception as exc:
        record_model_call(
            "supervisor_agent",
            configured_model_name(),
            failure_outcome(exc),
            None,
        )
        _raise_preserved_rate_limit(exc, state)
        logger.info("Supervisor model failed before a usable specialist result.")
        return _direct_specialists(
            goal,
            previous_text,
            current_text,
            page_text=page_text,
            analyze_fn=analyze,
            act_fn=act,
        )

    error = state["error"]
    if isinstance(error, BaseException):
        _raise_preserved_rate_limit(error, state)
        logger.info("A specialist called by the supervisor failed.")
        return _direct_specialists(
            goal,
            previous_text,
            current_text,
            page_text=page_text,
            analyze_fn=analyze,
            act_fn=act,
        )

    order = tuple(state["order"])
    assessment = state["assessment"]
    action = state["action"]
    blocked = detect_human_loop_block(page_text=page_text or current_text)
    needs_action = (
        isinstance(assessment, MeaningfulChangeAssessment)
        and (assessment.meaningful_change or blocked is not None)
    )
    valid_order = order == ("analysis_agent",) or order == ("analysis_agent", "action_agent")
    if (
        not valid_order
        or not isinstance(assessment, MeaningfulChangeAssessment)
        or (needs_action and not isinstance(action, ActionDecision))
        or (not needs_action and action is not None)
    ):
        logger.info("Supervisor tool order was not usable. Calling specialists directly.")
        return _direct_specialists(
            goal,
            previous_text,
            current_text,
            page_text=page_text,
            analyze_fn=analyze,
            act_fn=act,
        )
    return SupervisedDecision(
        assessment=assessment,
        action=action if needs_action else None,
        invoked=order,
        fallback=False,
    )


def observation_from_sentinel_result(result: SentinelResult) -> MonitoringObservation:
    return MonitoringObservation(
        source_type="webpage",
        url=result.url,
        summary=result.summary,
        content_hash=result.content_hash,
        tool_used=result.tool_used,
        tool_error=result.tool_error,
        page_text=result.page_text,
        relevant_excerpt=result.relevant_excerpt,
        observed_facts=list(result.observed_facts),
        observed_fact_records=list(result.observed_fact_records),
        fetch_method=result.fetch_method,
        status=result.observation_status,
        title=result.title,
    )


def parse_supervisor_json(text: str) -> dict:
    return parse_structured_payload(
        text,
        "Sentinel did not return a structured supervisor result.",
    )
