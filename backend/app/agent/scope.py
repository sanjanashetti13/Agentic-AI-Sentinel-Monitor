"""Which sections of a page does the user's goal care about?

A page of shelves (uploads, clips, recommendations, shorts) mixes what the
user asked about with things they did not. The model that judges changes
cannot be trusted to ignore the wrong shelf every time, so the question is
asked once, in a much simpler form, and the answer is saved:

    "Given this goal and these sections, which sections hold what the goal
     is about?"

The planner (a model) decides. Python only checks the answer against the
page's real section titles and then enforces it: an alert is never raised
when every new item sits in a section the goal is not about. Nothing here
names a site; it works from the page's own headings.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from app.models.schemas import MeaningfulChangeAssessment
from app.tools.item_links import newly_present_links, parse_catalog

SAMPLES_PER_SECTION = 4
MAX_RELEVANT_SECTIONS = 6
MIN_SECTIONS_TO_PLAN = 2

SCOPE_SYSTEM_PROMPT = (
    "You decide which parts of a web page a monitoring goal is about. "
    "Return one JSON object and no other text."
)


class MonitorScope(BaseModel):
    """The saved answer: sections the goal is about, and the sections seen."""

    relevant_sections: list[str] = Field(default_factory=list)
    sections_seen: list[str] = Field(default_factory=list)
    reason: str = ""


def load_scope(raw: str | None) -> MonitorScope | None:
    if not raw:
        return None
    try:
        return MonitorScope.model_validate_json(raw)
    except Exception:
        return None


def section_titles(link_sections: dict[str, list[str]] | None) -> list[str]:
    seen: list[str] = []
    for titles in (link_sections or {}).values():
        for title in titles:
            if title not in seen:
                seen.append(title)
    return seen


def section_overview(source_links: list[str] | None, link_sections: dict[str, list[str]]) -> str:
    """Each section with a few sample items: title and the link's path kind."""
    catalog = parse_catalog(source_links)
    lines: list[str] = []
    for title in section_titles(link_sections):
        samples: list[str] = []
        for label, url in catalog:
            if title in link_sections.get(url, []) and len(samples) < SAMPLES_PER_SECTION:
                path = urlparse(url).path.strip("/").split("/")[0]
                shown = " ".join((label or url).split())[:70]
                samples.append(f"{shown} (/{path})" if path else shown)
        lines.append(f"- {title}: " + ("; ".join(samples) if samples else "(no titled items)"))
    return "\n".join(lines)


def scope_prompt(goal: str, overview: str) -> str:
    return (
        f"User goal:\n{goal.strip()}\n\n"
        "The page is divided into sections. Each section lists a few sample "
        "items (title and link path):\n"
        f"{overview}\n\n"
        "Choose the section titles that hold the items the goal is about. "
        "The goal is about items the monitored source itself publishes, of "
        "the kind the user named. Sections of viewer-made or community "
        "content, other people's clips or reposts, recommendations, related "
        "or promoted items, advertisements, and comments are not what the "
        "goal is about unless the user asked for them. If the goal is about "
        "the whole page, or you cannot tell, list every section.\n"
        "Copy section titles exactly. Return only JSON with keys "
        "relevant_sections (array of section titles) and reason (one sentence)."
    )


def llm_scope(goal: str, overview: str) -> dict[str, Any]:
    """Ask the configured model once. The caller validates the answer."""
    from strands import Agent

    from app.agent.sentinel_agent import _final_text, create_model, parse_structured_payload
    from app.services.usage_log import (
        configured_model_name,
        failure_outcome,
        provider_usage,
        record_model_call,
    )

    agent = Agent(
        name="scope_agent",
        model=create_model(),
        system_prompt=SCOPE_SYSTEM_PROMPT,
        tools=[],
        callback_handler=None,
        retry_strategy=None,
    )
    try:
        result = agent(scope_prompt(goal, overview))
    except Exception as exc:
        record_model_call("scope_agent", configured_model_name(), failure_outcome(exc), None)
        raise
    record_model_call("scope_agent", configured_model_name(), "success", provider_usage(result))
    return parse_structured_payload(str(_final_text(result)), "The scope planner did not return JSON.")


def accept_scope(raw: Any, titles: list[str]) -> MonitorScope:
    """Keep only section titles the page really has. An unusable answer
    means "no narrowing", never a guess."""
    if not isinstance(raw, dict):
        return MonitorScope(sections_seen=titles, reason="The scope planner gave no usable answer.")
    by_fold = {title.casefold(): title for title in titles}
    chosen: list[str] = []
    requested = raw.get("relevant_sections")
    if isinstance(requested, str):
        requested = [requested]
    for item in requested if isinstance(requested, list) else []:
        title = by_fold.get(" ".join(str(item).split()).casefold())
        if title and title not in chosen:
            chosen.append(title)
    reason = " ".join(str(raw.get("reason") or "").split())[:300]
    return MonitorScope(
        relevant_sections=chosen[:MAX_RELEVANT_SECTIONS],
        sections_seen=titles,
        reason=reason,
    )


def link_in_scope(url: str, link_sections: dict[str, list[str]] | None, scope: MonitorScope | None) -> bool:
    """False only when the link is known to sit solely in sections the goal
    is not about. Links with no section, or in a section the planner never
    saw, are never ruled out."""
    if scope is None or not scope.relevant_sections or not link_sections:
        return True
    titles = link_sections.get(url)
    if not titles:
        return True
    known = set(scope.sections_seen)
    relevant = set(scope.relevant_sections)
    for title in titles:
        if title in relevant or title not in known:
            return True
    return False


def enforce_scope(
    assessment: MeaningfulChangeAssessment,
    action: Any,
    *,
    previous_text: str | None,
    current_text: str | None,
    source_links: list[str] | None,
    link_sections: dict[str, list[str]] | None,
    scope: MonitorScope | None,
) -> tuple[MeaningfulChangeAssessment, Any, bool]:
    """Withdraw an alert whose new items all sit outside the goal's sections.

    Applies only when the model judged the change meaningful, at least one
    new item can be found, and every one of them is in a section the planner
    saw and ruled out. Anything uncertain keeps the model's judgment.
    """
    if (
        not assessment.meaningful_change
        or scope is None
        or not scope.relevant_sections
        or not link_sections
    ):
        return assessment, action, False
    fresh = newly_present_links(source_links, previous_text, current_text)
    if not fresh:
        return assessment, action, False
    outside: list[str] = []
    for _label, url in fresh:
        if link_in_scope(url, link_sections, scope):
            return assessment, action, False
        for title in link_sections.get(url, []):
            if title not in outside:
                outside.append(title)
    withdrawn = assessment.model_copy(
        update={
            "meaningful_change": False,
            "action_required": False,
            "summary": "No new item from the sections the goal is about.",
            "reason": (
                f"Every new item appears under {', '.join(repr(t) for t in outside)}, "
                f"which the goal is not about. The goal is about: "
                f"{', '.join(repr(t) for t in scope.relevant_sections)}."
            ),
            "changed_items": [],
            "new_item_links": [],
        }
    )
    return withdrawn, None, True


def scope_json(scope: MonitorScope) -> str:
    return json.dumps(scope.model_dump(), ensure_ascii=False)
