"""A persisted monitoring plan. Python validates it; the planner chooses it."""

from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel, Field

from app.tools.source_capabilities import (
    CAPABILITIES,
    FEED,
    WEB_BROWSER,
    WEB_HTTP,
    CapabilityReport,
)

Planner = Callable[[str, CapabilityReport], dict[str, Any]]


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes"}
    return False


class MonitoringPlan(BaseModel):
    objective: str
    relevance_criteria: str
    retrieval_method: str
    fallback_method: str | None = None
    feed_url: str | None = None
    extract_fields: list[str] = Field(default_factory=list)
    change_detection: str = "material_text"
    alert_requires: str
    deeper_retrieval: bool = False
    reason: str
    planner: str = "capability"


def _advertised_only(report: CapabilityReport) -> bool:
    """The page links a feed but is not itself that feed.

    Many sites advertise one site-wide feed on every page, so the feed may
    not describe the page the user linked.
    """
    return (
        FEED in report.candidates
        and WEB_HTTP in report.candidates
        and bool(report.feed_url)
        and report.feed_url != report.url
    )


def _specific_method(report: CapabilityReport) -> str:
    if _advertised_only(report):
        return WEB_HTTP
    for method in (FEED, WEB_HTTP, WEB_BROWSER):
        if method in report.candidates:
            return method
    return report.candidates[0]


def capability_plan(goal: str, report: CapabilityReport) -> MonitoringPlan:
    """Use the available source when a planner result is missing or invalid."""
    method = _specific_method(report)
    fallback = None
    for candidate in report.candidates:
        if candidate != method:
            fallback = candidate
            break
    extracts = ["text"]
    detection = "material_text"
    if method == FEED:
        extracts = ["id", "title", "link", "published", "summary"]
        detection = "entry_identity"
    return MonitoringPlan(
        objective=goal.strip(),
        relevance_criteria=goal.strip(),
        retrieval_method=method,
        fallback_method=fallback,
        feed_url=report.feed_url,
        extract_fields=extracts,
        change_detection=detection,
        alert_requires="The retrieved evidence must show the goal event. A failed retrieval is not a match.",
        deeper_retrieval=method == WEB_HTTP,
        reason=" ".join(report.notes) or "Selected the available source capability.",
        planner="capability",
    )


def accept_plan(goal: str, report: CapabilityReport, raw: dict[str, Any]) -> MonitoringPlan:
    """Keep a planner choice only when this source actually supports it."""
    requested = str(raw.get("retrieval_method") or "").strip()
    if requested not in report.candidates or requested not in CAPABILITIES:
        plan = capability_plan(goal, report)
        plan.reason = (
            "The planner requested a capability this source does not offer. "
            + plan.reason
        )
        plan.planner = "rejected"
        return plan
    fallback = raw.get("fallback_method")
    if fallback not in report.candidates or fallback == requested:
        fallback = next((item for item in report.candidates if item != requested), None)
    extracts = raw.get("extract_fields")
    if not isinstance(extracts, list) or not extracts:
        extracts = ["id", "title", "link", "summary"] if requested == FEED else ["text"]
    detection = str(raw.get("change_detection") or "").strip()
    if detection not in {"material_text", "entry_identity"}:
        detection = "entry_identity" if requested == FEED else "material_text"
    criteria = str(raw.get("relevance_criteria") or goal).strip() or goal.strip()
    return MonitoringPlan(
        objective=goal.strip(),
        relevance_criteria=criteria,
        retrieval_method=requested,
        fallback_method=fallback,
        feed_url=report.feed_url,
        extract_fields=[str(item) for item in extracts][:8],
        change_detection=detection,
        alert_requires=str(
            raw.get("alert_requires")
            or "Alert only when the retrieved evidence supports the goal."
        ).strip(),
        deeper_retrieval=_as_bool(raw.get("deeper_retrieval")),
        reason=str(raw.get("reason") or "The planner selected this capability.").strip(),
        planner="agent",
    )


def plan_prompt(goal: str, report: CapabilityReport) -> str:
    candidates = ", ".join(report.candidates)
    notes = " ".join(report.notes) or "No extra source notes."
    feed = report.feed_url or "(none)"
    return (
        "Choose how Sentinel should monitor this source. "
        "Use only the capabilities listed. Do not assume a capability from words in the goal "
        "when it is not listed.\n\n"
        f"User goal:\n{goal.strip()}\n\n"
        f"Source URL:\n{report.url}\n"
        f"Available capabilities: {candidates}\n"
        f"Feed URL: {feed}\n"
        f"Source notes: {notes}\n\n"
        "Return only JSON with keys retrieval_method, fallback_method, relevance_criteria, "
        "extract_fields, change_detection (material_text or entry_identity), alert_requires, "
        "deeper_retrieval (true only when a linked document may be required to decide the goal), "
        "and reason."
    )


def plan_from_choice(
    goal: str,
    report: CapabilityReport,
    planner: Planner | None,
) -> MonitoringPlan:
    if planner is None or len(report.candidates) == 1:
        return capability_plan(goal, report)
    raw = planner(goal, report)
    if not isinstance(raw, dict):
        return capability_plan(goal, report)
    return accept_plan(goal, report, raw)


def llm_planner(goal: str, report: CapabilityReport) -> dict[str, Any]:
    """Ask the configured model once. The caller validates the choice."""
    from app.agent.sentinel_agent import _final_text, create_model, parse_structured_payload
    from app.services.usage_log import (
        configured_model_name,
        failure_outcome,
        provider_usage,
        record_model_call,
    )
    from strands import Agent

    agent = Agent(
        name="planning_agent",
        model=create_model(),
        system_prompt=(
            "You plan source monitoring. Choose only an available capability. "
            "Return one JSON object and no other text."
        ),
        tools=[],
        callback_handler=None,
        retry_strategy=None,
    )
    try:
        result = agent(plan_prompt(goal, report))
    except Exception as exc:
        record_model_call("planning_agent", configured_model_name(), failure_outcome(exc), None)
        raise
    record_model_call(
        "planning_agent",
        configured_model_name(),
        "success",
        provider_usage(result),
    )
    return parse_structured_payload(str(_final_text(result)), "The planner did not return JSON.")
