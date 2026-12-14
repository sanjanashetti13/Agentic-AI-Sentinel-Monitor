from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import threading
from collections.abc import Callable
from urllib.parse import urlparse

from app.scheduling import SCHEDULER_TICK_SECONDS, is_due

from app.agent.action_agent import decide_action
from app.agent.supervisor import RateLimitedAfterAssessment, supervise_website_change
from app.agent.human_loop import apply_human_loop_safety, detect_human_loop_block
from app.agent.sentinel_agent import (
    UNCHANGED_SUMMARY,
    AgentConfigError,
    assess_page_change,
    clip_page_text,
)
from app.models.schemas import (
    DEFAULT_WEBSITE_GOAL,
    ActionDecision,
    ItemLink,
    AgentTraceEntry,
    MeaningfulChangeAssessment,
    MonitorCheckResponse,
    SentinelResult,
    SystemStatusResponse,
)
from app.agent.scope import (
    accept_scope,
    enforce_scope,
    link_in_scope,
    llm_scope,
    load_scope,
    scope_json,
    section_overview,
    section_titles,
)
from app.services import browser_sessions
from app.services.notifications import deliver_alert
from app.tools.item_links import (
    TextIndex,
    feed_entry_links,
    ground_item_links,
    item_identity,
    links_in_text,
)
from app.services.usage_log import usage_scope
from app.security import UnsafeUrl, check_target_url
from app.agent.monitoring_plan import (
    MonitoringPlan,
    capability_plan,
    llm_planner,
    plan_from_choice,
)
from app.tools.source_capabilities import (
    FEED,
    WEB_BROWSER,
    CAPABILITIES,
    WEB_HTTP,
    http_get_text,
    linked_evidence,
    probe_source,
    read_feed,
    _LINK,
)
from app.storage.database import GMAIL_MONITOR_URL, MonitorStore, derive_monitor_name
from app.tools.content_diff import (
    assessment_payloads,
    extract_goal_match,
    observation_texts_equivalent,
    summarize_text_change,
)
from app.tools.web_monitor import (
    WebpageToolError,
    hash_content,
    validate_url,
)
from app.tools.errors import is_blocking_error_code

logger = logging.getLogger("sentinel.website_monitor")

SCHEDULER_INTERVAL_SECONDS = 10
SCHEDULER_INTERVAL_MINUTES = 0
SCHEDULER_STALE_SECONDS = 45
ANALYSIS_RETRY_SECONDS = 180
MAX_ASSESSMENT_ATTEMPTS = 5
MAX_LIVE_MODEL_CALLS_PER_CHECK = 1
_TERMINAL_WORK = frozenset(
    {"assessed_relevant", "assessed_irrelevant", "failed", "superseded"}
)
# A queue of unfinished judgments this long, or this old, describes page
# versions nobody needs any more. It is closed and the stored snapshot is
# compared with the current page instead. One check produces at most about
# 14 units (two 24,000-character pages in 3,500-character batches), so a
# single large change never reaches this limit.
MAX_OPEN_UNITS = 24
SESSION_CHECK_INTERVAL_SECONDS = 900
# A check with a saved sign-in that ends on one of these means the sign-in
# stopped working. A CAPTCHA is not in the list: it is a security check,
# reported as blocked, not proof that the session expired.
SESSION_EXPIRY_CODES = frozenset(
    {"login_required", "authentication_required", "access_denied"}
)
STALE_WORK_AGE = timedelta(hours=24)

_check_locks_guard = threading.Lock()
_check_locks: dict[str, threading.Lock] = {}


class MonitoringCheckError(Exception):
    """Structured failure from a monitor check. Safe for API consumers."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int | None = None,
        http_status: int = 502,
    ) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        self.http_status = http_status
        super().__init__(message)

    def to_dict(self) -> dict[str, str | int | None]:
        return {
            "error": self.code,
            "message": self.message,
            "status_code": self.status_code,
        }


def _lock_for(monitor_id: str) -> threading.Lock:
    with _check_locks_guard:
        lock = _check_locks.get(monitor_id)
        if lock is None:
            lock = threading.Lock()
            _check_locks[monitor_id] = lock
        return lock


def is_being_checked(monitor_id: str) -> bool:
    with _check_locks_guard:
        lock = _check_locks.get(monitor_id)
    return lock is not None and lock.locked()


def _log(event: str, **fields: object) -> None:
    parts = [event]
    for key, value in fields.items():
        if value is None:
            continue
        text = str(value)
        if len(text) > 240:
            text = text[:239] + "…"
        parts.append(f"{key}={text}")
    logger.info(" ".join(parts))


def relevant_observation_text(result: SentinelResult) -> str | None:
    """Normalized page text used for snapshots. LLM facts are never hashed."""
    return clip_page_text(result.page_text) or clip_page_text(result.relevant_excerpt)


def comparison_hash(result: SentinelResult) -> str | None:
    """SHA-256 of the webpage tool's normalized content, not model output."""
    return result.content_hash


def _is_model_rate_limit(exc: BaseException) -> bool:
    current: BaseException | None = exc
    seen = 0
    while current is not None and seen < 5:
        text = f"{type(current).__name__} {current}".lower().replace("_", "")
        if any(
            marker in text
            for marker in (
                "modelthrottled",
                "rate limit",
                "ratelimit",
                "tokens per day",
                "tokensperday",
                "tokens per minute",
                "tokensperminute",
                "too many tokens",
                "context length",
                "contextlength",
                "request too large",
                "payload too large",
                "quota",
            )
        ):
            return True
        current = current.__cause__ or current.__context__
        seen += 1
    return False


def _rate_limit_kind(exc: BaseException) -> str:
    """Classify a rate-limit error without logging the provider message."""
    current: BaseException | None = exc
    seen = 0
    while current is not None and seen < 5:
        text = f"{type(current).__name__} {current}".lower()
        if "tokens per day" in text or "tpd" in text:
            return "tokens_per_day"
        if "tokens per minute" in text or "tpm" in text:
            return "tokens_per_minute"
        if "requests per day" in text or "requests per minute" in text or "rpm" in text:
            return "requests"
        current = current.__cause__ or current.__context__
        seen += 1
    return "throttled"


def _result_from_page(goal: str, observation) -> SentinelResult:
    text = observation.text or ""
    return SentinelResult(
        goal=goal,
        url=observation.final_url or observation.url,
        summary=clip_page_text(text, 240) or observation.title or "Page observed.",
        tool_used=True,
        model="page-tool",
        content_hash=observation.content_hash,
        page_text=text,
        title=observation.title,
        fetch_method=observation.fetch_method,
        observation_status="ok",
        relevant_excerpt=clip_page_text(text, 400),
        source_links=list(getattr(observation, "source_links", None) or []),
        link_sections=dict(getattr(observation, "link_sections", None) or {}),
    )


def _result_from_text(
    goal: str,
    url: str,
    text: str,
    retrieval_method: str,
    *,
    title: str | None = None,
) -> SentinelResult:
    from app.tools.page_extract import hash_content

    normalized = text.strip()
    return SentinelResult(
        goal=goal,
        url=url,
        summary=clip_page_text(normalized, 240) or title or "Source observed.",
        tool_used=True,
        model="source-capability",
        content_hash=hash_content(normalized),
        page_text=normalized,
        title=title,
        fetch_method="http",
        retrieval_method=retrieval_method,
        observation_status="ok",
        relevant_excerpt=clip_page_text(normalized, 400),
        observed_facts=[f"retrieval_method={retrieval_method}"],
        source_links=feed_entry_links(normalized),
    )


def _stored_plan(monitor: dict) -> MonitoringPlan | None:
    """The saved plan, or None when it is missing, unreadable, or names a
    retrieval method that no longer exists (for example the retired
    site-specific "youtube_feed"). A None plan is re-planned generically."""
    raw = monitor.get("monitoring_plan")
    if not raw:
        return None
    try:
        plan = MonitoringPlan.model_validate_json(raw)
    except Exception:
        return None
    if plan.retrieval_method not in CAPABILITIES:
        return None
    if plan.fallback_method and plan.fallback_method not in CAPABILITIES:
        plan.fallback_method = None
    return plan


def ensure_monitoring_plan(
    store: MonitorStore,
    monitor: dict,
    planner=None,
    fetch_text=None,
    report=None,
) -> MonitoringPlan:
    """Reuse a saved plan. Create one only when the monitor does not have one."""
    existing = _stored_plan(monitor)
    if existing is not None:
        return existing
    if report is None:
        report = probe_source(monitor["url"], fetch_text)
    try:
        plan = plan_from_choice(monitor["goal"], report, planner)
    except Exception:
        plan = capability_plan(monitor["goal"], report)
        plan.reason = "The planner was unavailable. " + plan.reason
        plan.planner = "capability"
    store.save_monitoring_plan(monitor["id"], plan.model_dump_json())
    monitor["monitoring_plan"] = plan.model_dump_json()
    return plan


def _retrieve_method(goal: str, url: str, plan: MonitoringPlan, method: str, fetch_text) -> SentinelResult:
    if method == WEB_BROWSER:
        result = _observe_page(goal, url, "browser")
    elif method == FEED:
        found = read_feed(url, fetch_text, plan.feed_url)
        result = _result_from_text(goal, found.final_url, found.text, FEED, title=found.title)
    else:
        result = _observe_page(goal, url, "http")
    result.retrieval_method = method if method in CAPABILITIES else result.retrieval_method
    return result


def retrieve_with_plan(
    goal: str,
    url: str,
    plan: MonitoringPlan,
    fetch_text=None,
    on_switch: Callable[[MonitoringPlan], None] | None = None,
) -> SentinelResult:
    """Run the planned capability, then one fallback if that capability fails.

    When the fallback works and the planned method did not, the two are
    swapped and the swap is reported through ``on_switch`` so it can be
    saved. The monitor then stays on the working method instead of flapping
    between a feed and a page on every check.
    """
    fetch = fetch_text or http_get_text
    try:
        return _retrieve_method(goal, url, plan, plan.retrieval_method, fetch)
    except WebpageToolError as primary_error:
        if not plan.fallback_method or plan.fallback_method == plan.retrieval_method:
            raise
        result = _retrieve_method(goal, url, plan, plan.fallback_method, fetch)
        swapped = plan.model_copy(
            update={
                "retrieval_method": plan.fallback_method,
                "fallback_method": plan.retrieval_method,
                "reason": (
                    f"{plan.retrieval_method} failed ({primary_error.code}); "
                    f"switched to {plan.fallback_method}. " + plan.reason
                )[:500],
            }
        )
        _log(
            "[Monitor] Planned retrieval failed; using the fallback from now on",
            failed=plan.retrieval_method,
            code=primary_error.code,
            now=plan.fallback_method,
        )
        if on_switch is not None:
            on_switch(swapped)
        return result


class EvidenceUnavailable(Exception):
    """More evidence was required and could not be retrieved."""


def _ensure_scope(
    store: MonitorStore,
    monitor: dict,
    source_links: list[str] | None,
    link_sections: dict[str, list[str]] | None,
):
    """The saved answer to "which sections is this goal about?", asked once.

    Only pages with two or more sections have anything to choose between.
    If the model is unavailable the monitor simply runs without narrowing
    this time and asks again at its next judgment.
    """
    existing = load_scope(monitor.get("scope_json"))
    if existing is not None:
        return existing
    titles = section_titles(link_sections)
    if len(titles) < 2:
        return None
    try:
        raw = llm_scope(monitor["goal"], section_overview(source_links, link_sections or {}))
        scope = accept_scope(raw, titles)
    except Exception as exc:  # noqa: BLE001 - a missing scope never blocks a check
        logger.info("[Scope] Could not plan the watched sections (%s)", type(exc).__name__)
        return None
    store.save_monitor_scope(monitor["id"], scope_json(scope))
    monitor["scope_json"] = scope_json(scope)
    _log(
        "[Scope] Planned the sections this goal is about",
        monitor_id=monitor["id"],
        sections=", ".join(scope.relevant_sections) or "(all)",
        reason=scope.reason or None,
    )
    return scope


def _grouped_links(matched: list[str], link_sections: dict[str, list[str]] | None) -> tuple[str, bool]:
    """Catalog lines, grouped under the page section each link appears in.

    A page of shelves (uploads, clips, recommendations) lets the agent see
    which shelf an item came from. Pages without sections stay a flat list.
    """
    if not link_sections:
        return "\n".join(matched), False
    groups: dict[str, list[str]] = {}
    for item in matched:
        url = item.rpartition("|")[2].strip() if "|" in item else item.strip()
        key = " / ".join(link_sections.get(url) or [])
        groups.setdefault(key, []).append(item)
    if not any(groups):
        return "\n".join(matched), False
    lines: list[str] = []
    for key, items in groups.items():
        lines.append(f"[Section: {key}]" if key else "[Not under a section heading]")
        lines.extend(items)
    return "\n".join(lines), True


def _analysis_text(
    text: str | None,
    source_links: list[str] | None,
    previous_text: str | None = None,
    link_sections: dict[str, list[str]] | None = None,
    relevant_sections: list[str] | None = None,
) -> str | None:
    """Show only the links that belong to this change, not the whole page.

    The text may be a word-token diff, so labels are matched both as raw
    text and as token sequences. With the previous text, short labels of
    newly added items (a video called "Test1321") are included too. When the
    page has several sections, links are grouped under their section heading.
    """
    if not source_links:
        return text
    matched = links_in_text(source_links, text, limit=40, previous_text=previous_text)
    if not matched:
        return text
    lines, grouped = _grouped_links(matched, link_sections)
    title = "SOURCE LINKS" if not grouped else (
        "SOURCE LINKS (grouped by the page section each link appears in"
        + (f"; the user's goal is about: {', '.join(relevant_sections)}" if relevant_sections else "")
        + ")"
    )
    body = text or ""
    return f"{body}\n\n{title}\n{lines}".strip()


def _evidence_target(
    current_text: str | None,
    source_links: list[str] | None,
    requested: str | None,
) -> str | None:
    """Choose one accessible link. The model may select it; otherwise match its label."""
    catalog: list[tuple[str, str]] = []
    for item in source_links or []:
        label, _, url = item.rpartition("|")
        url = (url or item).strip()
        label = label.strip()
        if url.lower().startswith(("http://", "https://")):
            catalog.append((label, url))
    allowed = {url for _, url in catalog}
    chosen = (requested or "").strip()
    if chosen in allowed:
        return chosen
    index = TextIndex(current_text)
    best: tuple[str, str] | None = None
    for label, url in catalog:
        if index.contains(label):
            if best is None or len(label) > len(best[0]):
                best = (label, url)
    if best is not None:
        return best[1]
    for match in _LINK.finditer(current_text or ""):
        return match.group(0).rstrip(").,]")
    return None


def _default_linked_evidence(text: str) -> str:
    return linked_evidence(text, http_get_text)


def _observe_page(goal: str, url: str, method: str | None) -> SentinelResult:
    """Read a page with the tool already chosen, without calling the model."""
    from app.tools.web_monitor import check_webpage, render_webpage

    if method == "browser":
        observation = render_webpage(url)
    else:
        observation = check_webpage(url)
    return _result_from_page(goal, observation)


def _one_line(value: str) -> str:
    return " ".join(value.split())


def _preview(value: str | None, limit: int = 180) -> str:
    text = _one_line(value or "")
    if not text:
        return "(none)"
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _fallback_alert_action(assessment: MeaningfulChangeAssessment) -> ActionDecision:
    return ActionDecision(
        action_type="create_alert",
        human_loop_state="notification",
        summary=assessment.summary,
        reason=assessment.reason,
        user_notification=assessment.summary,
        requires_approval=False,
    )


def _alert_user_notification(
    *,
    url: str,
    previous: str | None,
    current: str | None,
    assessment: MeaningfulChangeAssessment,
) -> str:
    diff = summarize_text_change(previous, current)
    summary = _one_line(assessment.summary) or diff or "Monitored information changed."
    parts = [summary]
    if assessment.new_item_links:
        # A listing page: name the new items and their links instead of
        # repeating the whole previous and current page text.
        items = "; ".join(
            f"{_one_line(link.title) or link.url} — {link.url}"
            for link in assessment.new_item_links
        )
        parts.append(f"New: {items}")
        parts.append(f"Source: {url}")
        return " · ".join(parts)
    if previous:
        parts.append(f"Previous: {_one_line(previous)}")
    if current:
        parts.append(f"Current: {_one_line(current)}")
    parts.append(f"Source: {url}")
    return " · ".join(parts)


def create_monitor_record(
    store: MonitorStore,
    goal: str,
    url: str | None = None,
    user_id: str | None = None,
    *,
    kind: str = "website",
    check_interval_seconds: int | None = None,
    session_id: str | None = None,
) -> dict:
    if kind == "gmail":
        return store.create_monitor(
            goal,
            GMAIL_MONITOR_URL,
            user_id=user_id,
            kind="gmail",
            name=derive_monitor_name(goal),
        )
    validated = validate_url(url or "")
    try:
        check_target_url(validated)
    except UnsafeUrl as exc:
        raise WebpageToolError("blocked_url", str(exc)) from None
    name = derive_monitor_name(goal)
    if goal.strip() == DEFAULT_WEBSITE_GOAL:
        # A link-only monitor is named after its page, not the generic goal.
        parsed = urlparse(validated)
        name = (parsed.hostname or validated) + (parsed.path.rstrip("/") or "")
        name = name[:80]
    if session_id and check_interval_seconds is None:
        # Signed-in pages are personal and often rate limited.
        check_interval_seconds = SESSION_CHECK_INTERVAL_SECONDS
    return store.create_monitor(
        goal,
        validated,
        user_id=user_id,
        kind="website",
        name=name,
        check_interval_seconds=check_interval_seconds,
        session_id=session_id,
    )


def due_website_monitors(store: MonitorStore, now: datetime | None = None) -> list[dict]:
    """Enabled website monitors whose own interval has elapsed."""
    current = now or datetime.now(timezone.utc)
    due: list[dict] = []
    for item in store.list_monitors():
        if (item.get("kind") or "website") == "gmail" or not item.get("enabled", True):
            continue
        if not is_due(item.get("last_checked_at"), int(item["check_interval_seconds"]), current):
            continue
        if is_being_checked(str(item["id"])):
            # A slow check (a browser render plus the agents) can outlast one
            # scheduler tick; asking again would only be refused.
            continue
        if item.get("session_id"):
            # Paused until the person signs in again: checking would only
            # hit the sign-in page.
            session = store.get_browser_session(item["session_id"])
            if session is None or session["status"] != browser_sessions.ACTIVE:
                continue
        due.append(item)
    return due


_last_scheduler_poll: datetime | None = None


def note_scheduler_poll() -> None:
    """Remember that n8n asked for due monitors, even if none were due."""
    global _last_scheduler_poll
    _last_scheduler_poll = datetime.now(timezone.utc)


def _should_create_alert(
    change_status: str,
    assessment: MeaningfulChangeAssessment | None,
    action: ActionDecision | None,
    *,
    previous: str | None = None,
    current: str | None = None,
) -> bool:
    if change_status != "changed" or assessment is None or action is None:
        return False
    if observation_texts_equivalent(previous, current):
        return False
    if not assessment.meaningful_change:
        return False
    if not assessment.action_required:
        return False
    if action.action_type == "ignore":
        return False
    if action.human_loop_state == "no_action":
        action.human_loop_state = (
            "approval_required"
            if action.action_type == "request_approval"
            else "notification"
        )
    return action.action_type in {
        "create_alert",
        "notify_user",
        "request_approval",
    }


def _result_status(
    change_status: str,
    meaningful_change: bool | None,
) -> str:
    if change_status == "changed" and meaningful_change:
        return "meaningful_change"
    return change_status


def _tool_status(change_status: str) -> str:
    if change_status == "baseline":
        return "initialized"
    return change_status


def _monitoring_trace_summary(result: SentinelResult) -> str:
    if not result.tool_used:
        return "Did not fetch a source observation."
    if result.observed_facts:
        return "Fetched the source. Observed: " + "; ".join(result.observed_facts[:4])
    return "Fetched the source."


def _check_summary(
    *,
    change_status: str,
    result: SentinelResult,
    assessment: MeaningfulChangeAssessment | None,
    action: ActionDecision | None,
) -> str:
    if change_status == "unchanged":
        return UNCHANGED_SUMMARY
    if action is not None:
        return action.user_notification or action.summary or result.summary
    if assessment is not None:
        return assessment.summary
    if result.observed_facts:
        return "Observed: " + "; ".join(result.observed_facts)
    return result.summary


def _content_for_analysis(result: SentinelResult) -> str | None:
    return clip_page_text(result.relevant_excerpt) or clip_page_text(result.page_text)


def build_agent_trace(
    *,
    change_status: str,
    tool_used: bool,
    assessment: MeaningfulChangeAssessment | None,
    action: ActionDecision | None,
    monitoring_summary: str | None = None,
) -> tuple[list[str], list[AgentTraceEntry]]:
    """Safe, non-reasoning summaries of which specialists participated."""
    traces: list[AgentTraceEntry] = [
        AgentTraceEntry(
            agent="monitoring",
            role="source observation",
            summary=(
                monitoring_summary
                if monitoring_summary
                else (
                    "Fetched the source."
                    if tool_used
                    else "Did not fetch a source observation."
                )
            ),
        )
    ]
    agents = ["supervisor", "monitoring"]
    if change_status == "changed" and assessment is not None:
        agents.append("analysis")
        traces.append(
            AgentTraceEntry(
                agent="analysis",
                role="goal-aware relevance",
                summary=assessment.summary,
            )
        )
    if change_status == "changed" and action is not None:
        agents.append("action")
        traces.append(
            AgentTraceEntry(
                agent="action",
                role="action decision",
                summary=action.action_type,
            )
        )
    if change_status in {"baseline", "unchanged"}:
        supervisor_summary = (
            "Coordinated the workflow. Analysis and Action were skipped because "
            f"the check is {change_status}."
        )
    elif change_status == "blocked":
        supervisor_summary = (
            "Coordinated the workflow. The source is blocked and requires the user. "
            "Analysis and Action were not used to bypass it."
        )
    elif change_status == "error":
        supervisor_summary = (
            "Coordinated the workflow. The source could not be fetched."
        )
    elif action is None:
        supervisor_summary = (
            "Coordinated the workflow. Action was skipped because the change "
            "was not meaningful and no human-loop block was present."
        )
    else:
        supervisor_summary = (
            "Coordinated the workflow and returned the final decision."
        )
    traces.append(
        AgentTraceEntry(
            agent="supervisor",
            role="coordinator",
            summary=supervisor_summary,
        )
    )
    return agents, traces


def system_status(store: MonitorStore) -> SystemStatusResponse:
    monitors = [
        item for item in store.list_monitors() if item.get("kind", "website") != "gmail"
    ]
    enabled = [item for item in monitors if item.get("enabled")]
    last_checked = None
    for item in enabled:
        checked = item.get("last_checked_at")
        if checked is not None and (last_checked is None or checked > last_checked):
            last_checked = checked
    shortest = min(
        (int(item.get("check_interval_seconds") or SCHEDULER_TICK_SECONDS) for item in enabled),
        default=SCHEDULER_TICK_SECONDS,
    )
    cadence = (
        f"n8n polls every {SCHEDULER_INTERVAL_SECONDS} seconds; each monitor runs "
        "on its own interval"
    )
    now = datetime.now(timezone.utc)
    poll_age = (
        (now - _last_scheduler_poll).total_seconds()
        if _last_scheduler_poll is not None
        else None
    )
    if not enabled:
        scheduler: str = "idle"
        message = "Scheduler idle. No enabled website monitors."
    elif poll_age is not None and poll_age <= SCHEDULER_STALE_SECONDS:
        scheduler = "ok"
        if last_checked is None:
            message = f"Scheduler running ({cadence}). No website check has run yet."
        else:
            checked_at = last_checked
            if checked_at.tzinfo is None:
                checked_at = checked_at.replace(tzinfo=timezone.utc)
            age = max(int((now - checked_at).total_seconds()), 0)
            message = (
                f"Scheduler running. Last website check {age} second(s) ago ({cadence})."
            )
    elif last_checked is None:
        scheduler = "never"
        message = (
            "Scheduler not confirmed. n8n has not checked an enabled website "
            f"monitor yet (expected every {SCHEDULER_INTERVAL_SECONDS} seconds). "
            "Open http://localhost:5678 and confirm the workflow is Active."
        )
    else:
        checked_at = last_checked
        if checked_at.tzinfo is None:
            checked_at = checked_at.replace(tzinfo=timezone.utc)
        age = (now - checked_at).total_seconds()
        if poll_age is None and age <= shortest + SCHEDULER_STALE_SECONDS:
            scheduler = "ok"
            message = (
                f"Scheduler running. Last website check {max(int(age), 0)} "
                f"second(s) ago ({cadence})."
            )
        else:
            scheduler = "stale"
            message = (
                "Scheduler not running. n8n has not checked recently. "
                "Confirm the workflow is Active and can reach "
                "http://host.docker.internal:8000 from Docker."
            )
    return SystemStatusResponse(
        enabled_monitors=len(enabled),
        total_monitors=len(monitors),
        last_checked_at=last_checked,
        scheduler_interval_seconds=SCHEDULER_INTERVAL_SECONDS,
        scheduler_interval_minutes=SCHEDULER_INTERVAL_MINUTES,
        scheduler=scheduler,  # type: ignore[arg-type]
        message=message,
    )


def _record_failed_check(
    store: MonitorStore,
    monitor: dict,
    *,
    code: str,
    message: str,
    tool_used: bool,
) -> MonitorCheckResponse:
    change_status = "blocked" if is_blocking_error_code(code) else "error"
    human_loop = "blocked_requires_user" if change_status == "blocked" else None
    failure_hash = hash_content(f"{code}:{message}")
    monitoring_summary = (
        "Source requires user intervention."
        if change_status == "blocked"
        else "Could not fetch the source."
    )
    agents, agent_trace = build_agent_trace(
        change_status=change_status,
        tool_used=tool_used,
        assessment=None,
        action=None,
        monitoring_summary=f"{monitoring_summary} {message}",
    )
    observation = store.add_observation(
        monitor["id"],
        content_hash=failure_hash,
        summary=message,
        change_status=change_status,
        agents=agents,
        agent_trace=[item.model_dump() for item in agent_trace],
    )
    store.update_after_check(
        monitor["id"],
        previous_content=monitor.get("previous_content"),
        previous_content_hash=monitor.get("previous_content_hash"),
        last_change=change_status,
        status=change_status,
    )
    _log(
        "[Monitor] Blocked" if change_status == "blocked" else "[Monitor] Fetch failed",
        code=code,
        error=message,
    )
    return MonitorCheckResponse(
        monitor_id=monitor["id"],
        goal=monitor["goal"],
        url=monitor["url"],
        status=_tool_status(change_status),  # type: ignore[arg-type]
        changed=False,
        change_status=change_status,  # type: ignore[arg-type]
        hash_changed=False,
        summary=message,
        message=message,
        previous_checked_at=None,
        checked_at=observation["checked_at"],
        tool_used=tool_used,
        content_hash=failure_hash,
        human_loop_state=human_loop,  # type: ignore[arg-type]
        agents=agents,
        agent_trace=agent_trace,
        result_status="blocked" if change_status == "blocked" else "fetch_error",
    )


def fetch_monitor_page(goal: str, url: str) -> SentinelResult:
    """Let the Monitoring Agent choose a page tool and return its observation."""
    from app.agent.sentinel_agent import run_sentinel

    return run_sentinel(goal, url)


def _backoff_seconds(attempts: int) -> int:
    return min(3600, ANALYSIS_RETRY_SECONDS * (2 ** max(attempts - 1, 0)))


def _work_due(row: dict, now: datetime) -> bool:
    if row.get("status") in _TERMINAL_WORK:
        return False
    retry_at = row.get("next_retry_at")
    return retry_at is None or retry_at <= now


def _dump_judgment(
    assessment: MeaningfulChangeAssessment,
    action: ActionDecision | None,
) -> str:
    return json.dumps(
        {
            "assessment": assessment.model_dump(),
            "action": action.model_dump() if action is not None else None,
        }
    )


def _load_judgment(
    raw: str | None,
) -> tuple[MeaningfulChangeAssessment | None, ActionDecision | None]:
    if not raw:
        return None, None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None, None
    if not isinstance(payload, dict) or "assessment" not in payload:
        return None, None
    try:
        assessment = MeaningfulChangeAssessment.model_validate(payload["assessment"])
    except Exception:
        return None, None
    action = None
    if payload.get("action"):
        try:
            action = ActionDecision.model_validate(payload["action"])
        except Exception:
            action = None
    return assessment, action


def _defer_work(
    store: MonitorStore,
    row: dict,
    exc: BaseException,
    *,
    assessment_json: str | None = None,
) -> None:
    attempts = int(row.get("attempts") or 0) + 1
    kind = _rate_limit_kind(exc) if _is_model_rate_limit(exc) else "provider_error"
    kept_assessment = (
        assessment_json if assessment_json is not None else row.get("assessment_json")
    )
    if attempts >= MAX_ASSESSMENT_ATTEMPTS:
        store.save_assessment_work(
            row["monitor_id"],
            row["unit_id"],
            status="failed",
            attempts=attempts,
            next_retry_at=None,
            last_error=kind,
            assessment_json=kept_assessment,
        )
        return
    store.save_assessment_work(
        row["monitor_id"],
        row["unit_id"],
        status="pending",
        attempts=attempts,
        next_retry_at=datetime.now(timezone.utc) + timedelta(seconds=_backoff_seconds(attempts)),
        last_error=kind,
        assessment_json=kept_assessment,
    )


def _align_unattempted_units(
    store: MonitorStore,
    rows: list[dict],
    *,
    now: datetime,
) -> list[dict]:
    """Keep a new unit until an existing provider backoff expires.

    The row is stored immediately. Its attempt count stays at zero because
    the provider was not called.
    """
    holds = [
        row["next_retry_at"]
        for row in rows
        if row.get("status") == "pending"
        and int(row.get("attempts") or 0) > 0
        and row.get("next_retry_at") is not None
        and row["next_retry_at"] > now
    ]
    if not holds:
        return rows
    hold_until = max(holds)
    changed = False
    for row in rows:
        if row.get("status") != "pending" or int(row.get("attempts") or 0) > 0:
            continue
        current = row.get("next_retry_at")
        if current is not None and current >= hold_until:
            continue
        store.save_assessment_work(
            row["monitor_id"],
            row["unit_id"],
            status="pending",
            attempts=0,
            next_retry_at=hold_until,
            last_error=row.get("last_error"),
            assessment_json=row.get("assessment_json"),
        )
        changed = True
    if not changed:
        return rows
    return store.list_assessment_work(rows[0]["monitor_id"])


def _pause_other_due_work(
    store: MonitorStore,
    rows: list[dict],
    *,
    now: datetime,
    skip_ids: set[str],
) -> None:
    """Hold sibling units after a provider limit so the next tick does not call again."""
    pause_until = now + timedelta(seconds=ANALYSIS_RETRY_SECONDS)
    for row in rows:
        if row["unit_id"] in skip_ids or not _work_due(row, now):
            continue
        current = row.get("next_retry_at")
        if current is not None and current >= pause_until:
            continue
        store.save_assessment_work(
            row["monitor_id"],
            row["unit_id"],
            status="pending",
            attempts=int(row.get("attempts") or 0),
            next_retry_at=pause_until,
            last_error=row.get("last_error") or "throttled",
            assessment_json=row.get("assessment_json"),
        )


def _merge_assessments(
    assessments: list[MeaningfulChangeAssessment],
) -> MeaningfulChangeAssessment:
    meaningful = [item for item in assessments if item.meaningful_change]
    chosen = meaningful or assessments
    summary = " ".join(item.summary.strip() for item in chosen if item.summary.strip())
    reason = " ".join(item.reason.strip() for item in chosen if item.reason.strip())
    return MeaningfulChangeAssessment(
        meaningful_change=bool(meaningful),
        summary=(summary or "Assessment completed.")[:1000],
        reason=(reason or "Assessment completed.")[:1000],
        action_required=any(item.action_required for item in meaningful),
        previous_relevant_content=next(
            (item.previous_relevant_content for item in chosen if item.previous_relevant_content),
            None,
        ),
        current_relevant_content=next(
            (item.current_relevant_content for item in chosen if item.current_relevant_content),
            None,
        ),
        changed_items=[
            changed
            for item in chosen
            for changed in item.changed_items
        ][:12],
        new_item_links=_unique_links(
            link for item in meaningful for link in item.new_item_links
        ),
        repeat_requested=any(item.repeat_requested for item in assessments),
    )


def _unique_links(links) -> list[ItemLink]:
    unique: list[ItemLink] = []
    seen: set[str] = set()
    for link in links:
        if link.url in seen:
            continue
        seen.add(link.url)
        unique.append(link)
    return unique


def _pending_judgment_response(
    store: MonitorStore,
    monitor: dict,
    *,
    result: SentinelResult,
    previous_observation: str | None,
    current_observation: str,
    current_hash: str,
    previous_checked_at: datetime | None,
    record_observation: bool,
    dedupe_hash: str | None = None,
) -> MonitorCheckResponse:
    message = (
        "The page text changed. "
        f"Previous: {_preview(previous_observation)} "
        f"Current: {_preview(current_observation)} "
        "The model provider could not judge this change yet, so no alert was created. "
        "This is not a relevance result. Sentinel will retry the same assessment. "
        "The saved snapshot was not replaced."
    )
    stored_hash = dedupe_hash or current_hash
    latest = store.get_latest_observation(monitor["id"])
    already_logged = (
        latest is not None
        and latest.get("change_status") == "pending"
        and latest.get("content_hash") in {current_hash, stored_hash}
    )
    store.note_pending_change(
        monitor["id"],
        mark_changed=record_observation and not already_logged,
    )
    checked_at = datetime.now(timezone.utc)
    if record_observation and not already_logged:
        observation = store.add_observation(
            monitor["id"],
            content_hash=stored_hash,
            summary=message,
            change_status="pending",
            fetch_method=result.fetch_method,
            source_url=result.url,
            title=result.title,
            relevant_excerpt=result.relevant_excerpt,
        )
        checked_at = observation["checked_at"]
    return MonitorCheckResponse(
        monitor_id=monitor["id"],
        goal=monitor["goal"],
        url=monitor["url"],
        status="changed",
        changed=True,
        change_status="pending",
        hash_changed=True,
        summary=message,
        message=message,
        old_content=previous_observation,
        new_content=current_observation,
        previous_checked_at=previous_checked_at,
        checked_at=checked_at,
        tool_used=result.tool_used,
        content_hash=current_hash,
        fetch_method=result.fetch_method,
        title=result.title,
        previous_observation=previous_observation,
        current_observation=current_observation,
        result_status="pending",
    )


def _collapse_stale_work(
    store: MonitorStore,
    monitor_id: str,
    now: datetime | None = None,
) -> int:
    """Close an oversized or day-old queue of unfinished judgments.

    The stored snapshot is the last state that was actually judged, so the
    next comparison (snapshot against the current page) still covers every
    change since then. Only the intermediate versions are dropped.
    """
    open_rows = [
        row
        for row in store.list_assessment_work(monitor_id)
        if row.get("status") not in _TERMINAL_WORK
    ]
    if not open_rows:
        return 0
    current = now or datetime.now(timezone.utc)
    created = [row["created_at"] for row in open_rows if row.get("created_at")]
    oldest = min(created) if created else None
    if oldest is not None and oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=timezone.utc)
    stale = oldest is not None and current - oldest > STALE_WORK_AGE
    if len(open_rows) <= MAX_OPEN_UNITS and not stale:
        return 0
    closed = store.supersede_open_assessment_work(monitor_id)
    _log(
        "[Analysis] Closed an outdated queue of page versions; comparing the "
        "stored snapshot with the current page instead",
        monitor_id=monitor_id,
        superseded=closed,
        oldest=oldest.isoformat() if oldest else None,
    )
    return closed


def _open_assessment_work(store: MonitorStore, monitor_id: str) -> bool:
    return any(
        row.get("status") not in _TERMINAL_WORK
        for row in store.list_assessment_work(monitor_id)
    )


def _comparison_baseline(store: MonitorStore, monitor: dict, snapshot: str | None) -> str | None:
    """Choose the text a new page is diffed against.

    The assessed snapshot stays in place while work is pending. Further
    page versions are diffed against the latest fetched text so the same
    baseline drift is not stored again as a new unit.
    """
    if _open_assessment_work(store, monitor["id"]) and monitor.get("latest_seen_content"):
        return monitor["latest_seen_content"]
    return snapshot


def _fill_excerpts(
    assessment: MeaningfulChangeAssessment,
    goal_match,
) -> None:
    if not assessment.previous_relevant_content:
        assessment.previous_relevant_content = goal_match.previous_excerpt or None
    if not assessment.current_relevant_content:
        assessment.current_relevant_content = goal_match.current_excerpt or None


def _judge_material_change(
    store: MonitorStore,
    monitor: dict,
    *,
    previous_observation: str | None,
    current_observation: str | None,
    page_text: str | None,
    goal_match,
    assess_fn: Callable[
        [str, str | None, str | None], MeaningfulChangeAssessment
    ]
    | None,
    action_fn: Callable[[str, MeaningfulChangeAssessment], ActionDecision] | None,
    evidence_fn: Callable[[str], str] | None,
    source_links: list[str] | None = None,
    link_sections: dict[str, list[str]] | None = None,
) -> tuple[MeaningfulChangeAssessment | None, ActionDecision | None, str, str]:
    """Assess material changes through the Supervisor and Analysis Agent.

    Returns assessment, action, outcome, and a stable id for pending dedupe.
    Outcome is "ready", "pending", or "failed". Provider failures stay pending.
    They are not stored as irrelevant results.
    """
    monitor_id = monitor["id"]
    payloads = assessment_payloads(previous_observation, current_observation)
    for payload in payloads:
        store.ensure_assessment_work(
            monitor_id,
            payload.unit_id,
            previous_text=payload.previous_text,
            current_text=payload.current_text,
        )
    now = datetime.now(timezone.utc)
    rows = _align_unattempted_units(
        store,
        store.list_assessment_work(monitor_id),
        now=now,
    )
    open_ids = [
        row["unit_id"] for row in rows if row.get("status") not in _TERMINAL_WORK
    ]
    dedupe = hash_content(",".join(sorted(open_ids)))
    due = [row for row in rows if _work_due(row, now)]
    logger.info(
        "[ANALYSIS PAYLOAD] monitor_id=%s units=%s due=%s chars=%s",
        monitor_id,
        len(rows),
        len(due),
        sum(len(row["previous_text"]) + len(row["current_text"]) for row in due),
    )
    wanted = {payload.unit_id for payload in payloads}
    use_direct = assess_fn is not None or action_fn is not None
    assess = assess_fn or assess_page_change
    act = action_fn or decide_action
    saved_ids: set[str] = set()
    model_calls = 0

    def _store_judgment(
        row: dict,
        assessment: MeaningfulChangeAssessment,
        action: ActionDecision | None,
    ) -> None:
        status = (
            "assessed_relevant" if assessment.meaningful_change else "assessed_irrelevant"
        )
        store.save_assessment_work(
            monitor_id,
            row["unit_id"],
            status=status,
            attempts=int(row.get("attempts") or 0) + 1,
            next_retry_at=None,
            last_error=None,
            assessment_json=_dump_judgment(assessment, action),
        )
        saved_ids.add(row["unit_id"])
        logger.info(
            "[ANALYSIS] unit=%s meaningful_change=%s action_required=%s chars=%s",
            row["unit_id"][:12],
            str(assessment.meaningful_change).lower(),
            str(assessment.action_required).lower(),
            len(row["previous_text"]) + len(row["current_text"]),
        )

    def _consider_deeper(row: dict, assessment: MeaningfulChangeAssessment) -> MeaningfulChangeAssessment:
        if assessment.evidence_sufficient:
            return assessment
        plan = _stored_plan(monitor)
        if plan is None or not plan.deeper_retrieval:
            raise EvidenceUnavailable("The retrieved evidence is not sufficient to decide the goal.")
        target = _evidence_target(row["current_text"], source_links, assessment.follow_url)
        if not target:
            raise EvidenceUnavailable("The observation has no link that could provide more evidence.")
        fetcher = evidence_fn or _default_linked_evidence
        try:
            extra = fetcher(target)
        except Exception as exc:
            raise EvidenceUnavailable(str(exc)) from exc
        if not extra or not str(extra).strip():
            raise EvidenceUnavailable("No additional evidence was returned.")
        revised = assess(
            monitor["goal"],
            row["previous_text"],
            row["current_text"] + "\n\nADDITIONAL EVIDENCE\n" + str(extra).strip(),
        )
        if revised.evidence_sufficient:
            return revised
        raise EvidenceUnavailable("Additional evidence still does not decide the goal.")

    def _hold_for_rate_limit(row: dict, exc: BaseException, kept: str | None) -> tuple:
        store.mark_checked(monitor_id)
        logger.warning(
            "[Analysis] Model rate limit kind=%s exception=%s. The page change is saved for a later judgment.",
            _rate_limit_kind(exc),
            type(exc).__name__,
        )
        _defer_work(store, row, exc, assessment_json=kept)
        _pause_other_due_work(
            store,
            due,
            now=now,
            skip_ids=saved_ids | {row["unit_id"]},
        )
        return None, None, "pending", dedupe

    scope = _ensure_scope(store, monitor, source_links, link_sections) if (due and link_sections) else None
    watched = list(scope.relevant_sections) if scope is not None else None

    def _apply_scope(row: dict, assessment, action):
        enforced, new_action, applied = enforce_scope(
            assessment,
            action,
            previous_text=row["previous_text"],
            current_text=row["current_text"],
            source_links=source_links,
            link_sections=link_sections,
            scope=scope,
        )
        if applied:
            _log(
                "[Scope] Withdrew an alert: every new item is outside the goal's sections",
                monitor_id=monitor_id,
                watched=", ".join(watched or []),
            )
        return enforced, new_action

    for row in due:
        if not use_direct and model_calls >= MAX_LIVE_MODEL_CALLS_PER_CHECK:
            break
        cached_assessment, cached_action = _load_judgment(row.get("assessment_json"))
        if not use_direct and cached_assessment is not None:
            assessment = cached_assessment
            action = cached_action
            _fill_excerpts(assessment, goal_match)
            if not assessment.evidence_sufficient:
                try:
                    assessment = _consider_deeper(row, assessment)
                except EvidenceUnavailable as exc:
                    _defer_work(
                        store,
                        row,
                        exc,
                        assessment_json=_dump_judgment(assessment, None),
                    )
                    return None, None, "pending", dedupe
            if assessment.meaningful_change and action is None:
                try:
                    with usage_scope(store, monitor_id, row["unit_id"]):
                        action = apply_human_loop_safety(
                            act(monitor["goal"], assessment),
                            page_text=page_text or row["current_text"],
                        )
                    model_calls += 1
                except AgentConfigError as exc:
                    raise MonitoringCheckError(
                        "agent_config",
                        str(exc),
                        http_status=503,
                    ) from exc
                except Exception as exc:
                    kept = row.get("assessment_json")
                    if not _is_model_rate_limit(exc):
                        _defer_work(store, row, exc, assessment_json=kept)
                        raise MonitoringCheckError(
                            "action_error",
                            "Sentinel could not decide what to do after a meaningful page change.",
                        ) from exc
                    return _hold_for_rate_limit(row, exc, kept)
            _store_judgment(row, assessment, action)
            continue
        try:
            if use_direct:
                assessment = assess(
                    monitor["goal"],
                    row["previous_text"],
                    _analysis_text(row["current_text"], source_links, row["previous_text"], link_sections, watched),
                )
                _fill_excerpts(assessment, goal_match)
                action = None
            else:
                with usage_scope(store, monitor_id, row["unit_id"]):
                    decision = supervise_website_change(
                        monitor["goal"],
                        row["previous_text"],
                        _analysis_text(row["current_text"], source_links, row["previous_text"], link_sections, watched),
                        page_text=page_text,
                    )
                model_calls += 1
                assessment = decision.assessment
                action = decision.action
                _fill_excerpts(assessment, goal_match)
                logger.info(
                    "[SUPERVISOR] monitor_id=%s invoked=%s fallback=%s meaningful=%s",
                    monitor_id,
                    ",".join(decision.invoked) if decision.invoked else "(none)",
                    str(decision.fallback).lower(),
                    str(assessment.meaningful_change).lower(),
                )
            assessment = _consider_deeper(row, assessment)
            assessment, action = _apply_scope(row, assessment, action)
            _store_judgment(row, assessment, action)
        except AgentConfigError as exc:
            raise MonitoringCheckError(
                "agent_config",
                str(exc),
                http_status=503,
            ) from exc
        except EvidenceUnavailable as exc:
            _defer_work(
                store,
                row,
                exc,
                assessment_json=_dump_judgment(assessment, None),
            )
            return None, None, "pending", dedupe
        except RateLimitedAfterAssessment as exc:
            return _hold_for_rate_limit(
                row,
                exc,
                _dump_judgment(exc.assessment, None),
            )
        except Exception as exc:
            store.mark_checked(monitor_id)
            if not _is_model_rate_limit(exc):
                _defer_work(store, row, exc)
                raise MonitoringCheckError(
                    "analysis_error",
                    "Sentinel could not assess whether the page change is meaningful.",
                ) from exc
            return _hold_for_rate_limit(row, exc, row.get("assessment_json"))

    rows = store.list_assessment_work(monitor_id)
    if any(row["unit_id"] in wanted and row["status"] == "pending" for row in rows):
        return None, None, "pending", dedupe
    if not saved_ids and any(row["status"] == "pending" for row in rows):
        return None, None, "pending", dedupe
    merge_ids = wanted | saved_ids
    loaded = [
        _load_judgment(row.get("assessment_json"))
        for row in rows
        if row["unit_id"] in merge_ids
    ]
    assessments = [item[0] for item in loaded if item[0] is not None]
    if not assessments:
        return None, None, "failed", dedupe
    merged = _merge_assessments(assessments)
    _fill_excerpts(merged, goal_match)
    merged.new_item_links = ground_item_links(
        merged.new_item_links,
        source_links,
        previous_text=previous_observation,
        current_text=current_observation,
        mention_text=" ".join([merged.summary, *merged.changed_items]),
        meaningful=merged.meaningful_change,
        allow=lambda url: link_in_scope(url, link_sections, scope),
    )
    if merged.new_item_links:
        logger.info(
            "[LINKS] monitor_id=%s grounded=%s",
            monitor_id,
            ", ".join(link.url for link in merged.new_item_links),
        )
    stored_action = next((item[1] for item in loaded if item[1] is not None), None)
    if not use_direct:
        action = stored_action
        if merged.meaningful_change and action is None:
            blocked = detect_human_loop_block(page_text=page_text or current_observation)
            if blocked is not None or merged.action_required:
                action = _fallback_alert_action(merged)
        return merged, action, "ready", dedupe

    blocked = detect_human_loop_block(page_text=page_text or current_observation)
    try:
        if merged.meaningful_change or blocked is not None:
            action = apply_human_loop_safety(
                act(monitor["goal"], merged),
                page_text=page_text or current_observation,
            )
        else:
            action = None
    except AgentConfigError as exc:
        raise MonitoringCheckError("agent_config", str(exc), http_status=503) from exc
    except Exception as exc:
        if merged.meaningful_change and merged.action_required:
            action = _fallback_alert_action(merged)
            logger.info(
                "[Action] Model decision failed; creating an alert from the content comparison."
            )
        else:
            store.mark_checked(monitor_id)
            raise MonitoringCheckError(
                "action_error",
                "Sentinel could not decide what to do after a meaningful page change.",
            ) from exc
    return merged, action, "ready", dedupe


def _session_expired_alert(store: MonitorStore, monitor: dict, session: dict, message: str) -> None:
    """One alert per expiry: the hash includes when the sign-in was last
    renewed, so the next expiry after a fresh sign-in alerts again."""
    renewed = session.get("last_refreshed_at") or session.get("created_at")
    marker = f"session-expired:{session['id']}:{renewed}"
    notification = (
        f"Sign-in required for \"{session['label']}\" ({session['site_origin']}). "
        f"{message} Checks that use it are paused until you sign in again on the "
        "Integrations page."
    )
    alert = store.create_alert(
        monitor["id"],
        content_hash=hash_content(marker),
        summary=f"Sign-in required for {session['label']}",
        reason=message,
        action_required=True,
        action_type="notify_user",
        human_loop_state="blocked_requires_user",
        user_notification=notification,
    )
    if alert and alert.get("alert_id"):
        deliver_alert(store, alert["alert_id"])
    _log(
        "[Sessions] Saved sign-in expired; monitors using it are paused",
        session=session["id"],
        monitor_id=monitor["id"],
    )


def _observe_with_session(store: MonitorStore, monitor: dict, goal: str, url: str) -> SentinelResult:
    """Open the page with the person's saved sign-in, in the browser.

    The Monitoring Agent's HTTP-versus-browser choice does not apply: the
    cookies and local storage only exist in a browser. Analysis and Action
    run exactly as for any other page.
    """
    from app.tools.web_monitor import render_webpage

    try:
        session, state = browser_sessions.load_active_state(store, monitor["session_id"])
    except browser_sessions.SessionError as exc:
        raise WebpageToolError("login_required", exc.message) from exc
    refreshed: dict[str, dict] = {}
    _log(f"[Monitor] Reading {url} with the saved sign-in", session=session["label"])
    try:
        observation = render_webpage(
            url,
            storage_state=state,
            on_state=lambda new_state: refreshed.__setitem__("state", new_state),
        )
    except WebpageToolError as exc:
        if exc.code in SESSION_EXPIRY_CODES:
            message = exc.message or "The site asked for sign-in again."
            if browser_sessions.mark_expired(store, session, message):
                _session_expired_alert(store, monitor, session, message)
        raise
    browser_sessions.save_refreshed_state(store, session, state, refreshed.get("state"))
    result = _result_from_page(goal, observation)
    result.retrieval_method = WEB_BROWSER
    return result


def run_monitor_check(
    store: MonitorStore,
    monitor_id: str,
    *,
    run_fn: Callable[[str, str], SentinelResult] | None = None,
    assess_fn: Callable[
        [str, str | None, str | None], MeaningfulChangeAssessment
    ]
    | None = None,
    action_fn: Callable[[str, MeaningfulChangeAssessment], ActionDecision]
    | None = None,
    evidence_fn: Callable[[str], str] | None = None,
) -> MonitorCheckResponse:
    monitor = store.get_monitor(monitor_id)
    if monitor is None:
        raise KeyError(monitor_id)
    if not monitor.get("enabled", True):
        raise MonitoringCheckError(
            "disabled",
            "This monitor is disabled. Enable it to check, or wait for n8n "
            "to skip it automatically.",
            http_status=409,
        )
    if monitor.get("kind") == "gmail":
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        return MonitorCheckResponse(
            monitor_id=monitor["id"],
            goal=monitor["goal"],
            url=monitor["url"],
            status="unchanged",
            changed=False,
            change_status="unchanged",
            hash_changed=False,
            summary="Gmail monitors are event-driven and are not checked on a schedule.",
            message="Gmail monitors are event-driven.",
            previous_checked_at=monitor.get("last_checked_at"),
            checked_at=now,
            tool_used=False,
            content_hash=monitor.get("previous_content_hash") or "",
            result_status="unchanged",
        )

    lock = _lock_for(monitor_id)
    if not lock.acquire(blocking=False):
        raise MonitoringCheckError(
            "in_progress",
            "This monitor is already being checked. The scheduler will try again.",
            http_status=409,
        )
    try:
        return _run_monitor_check_locked(
            store,
            monitor,
            run_fn=run_fn,
            assess_fn=assess_fn,
            action_fn=action_fn,
            evidence_fn=evidence_fn,
        )
    finally:
        lock.release()


def _run_monitor_check_locked(
    store: MonitorStore,
    monitor: dict,
    *,
    run_fn: Callable[[str, str], SentinelResult] | None,
    assess_fn: Callable[
        [str, str | None, str | None], MeaningfulChangeAssessment
    ]
    | None,
    action_fn: Callable[[str, MeaningfulChangeAssessment], ActionDecision]
    | None,
    evidence_fn: Callable[[str], str] | None,
) -> MonitorCheckResponse:
    monitor_id = monitor["id"]
    previous = store.get_latest_observation(monitor_id)
    previous_hash = monitor.get("previous_content_hash")
    logger.info("[MONITOR CHECK] monitor_id=%s goal=%s url=%s", monitor_id, monitor["goal"], monitor["url"])
    logger.info("CHECK_STARTED")
    _log(f"[Scheduler] Checking monitor {monitor_id}", url=monitor["url"])

    def _default_run(goal: str, url: str) -> SentinelResult:
        if monitor.get("session_id"):
            return _observe_with_session(store, monitor, goal, url)
        plan = _stored_plan(monitor)
        if plan is None:
            # First check only: read the page once so an advertised RSS or
            # Atom feed can be found. Later checks reuse the saved plan.
            report = probe_source(url, http_get_text)
            structured = FEED in report.candidates
            try:
                plan = ensure_monitoring_plan(
                    store,
                    monitor,
                    planner=llm_planner if structured and len(report.candidates) > 1 else None,
                    report=report,
                )
            except Exception:
                plan = _stored_plan(monitor)
        if plan is not None and plan.retrieval_method == FEED:
            return retrieve_with_plan(
                goal,
                url,
                plan,
                on_switch=lambda swapped: store.save_monitoring_plan(
                    monitor_id, swapped.model_dump_json()
                ),
            )
        method = previous.get("fetch_method") if previous else None
        if method in {"http", "browser"}:
            _log(f"[Monitor] Reading {url} with the {method} tool")
            return _observe_page(goal, url, method)
        _log(f"[Monitor] Asking the monitoring agent how to read {url}")
        try:
            return fetch_monitor_page(goal, url)
        except Exception as exc:
            if not _is_model_rate_limit(exc):
                raise
            logger.warning(
                "[Monitor] Model rate limit during tool choice. Reading the page directly."
            )
            return _observe_page(goal, url, None)

    execute = run_fn or _default_run

    try:
        result = execute(monitor["goal"], monitor["url"])
    except AgentConfigError as exc:
        raise MonitoringCheckError(
            "agent_config",
            str(exc),
            http_status=503,
        ) from exc
    except Exception as exc:
        if _is_model_rate_limit(exc):
            raise MonitoringCheckError(
                "model_rate_limit",
                "Groq's token limit was reached, so this check could not use the model. "
                "Wait a few minutes and try again.",
                http_status=429,
            ) from exc
        if not isinstance(exc, WebpageToolError):
            raise
        exc_tool = exc
        return _record_failed_check(
            store,
            monitor,
            code=exc_tool.code,
            message=exc_tool.message,
            tool_used=True,
        )

    if result.tool_error or not result.content_hash:
        code = "tool_failure"
        if result.observation_status == "blocked_requires_user":
            code = "blocked_requires_user"
        return _record_failed_check(
            store,
            monitor,
            code=code,
            message=result.tool_error
            or "The webpage tool did not return a valid observation.",
            tool_used=result.tool_used,
        )

    current_hash = comparison_hash(result)
    if not current_hash:
        return _record_failed_check(
            store,
            monitor,
            code="tool_failure",
            message="The webpage tool did not return a valid observation.",
            tool_used=result.tool_used,
        )
    current_observation = (
        (result.page_text or "").strip()
        or relevant_observation_text(result)
        or _content_for_analysis(result)
    )
    previous_observation = monitor.get("previous_content")
    hash_changed = previous_hash is not None and previous_hash != current_hash
    texts_match = observation_texts_equivalent(previous_observation, current_observation)
    goal_match = extract_goal_match(
        monitor["goal"], previous_observation, current_observation
    )
    logger.info("[CHANGE] previous_hash=%s current_hash=%s hash_changed=%s", previous_hash or "(none)", current_hash, str(hash_changed and not texts_match).lower())
    logger.info(
        "[GOAL MATCH] targets=%s previous_present=%s current_present=%s previous_excerpt=%s current_excerpt=%s",
        goal_match.targets or "(none)",
        goal_match.previous_contains or "(n/a)",
        goal_match.current_contains or "(n/a)",
        _preview(goal_match.previous_excerpt),
        _preview(goal_match.current_excerpt),
    )
    logger.info("[Monitor] Previous hash: %s", previous_hash or "(none)")
    logger.info("[Monitor] Current hash: %s", current_hash)
    logger.info("[Monitor] Hash changed: %s", str(hash_changed and not texts_match).lower())
    source_kind = "feed" if result.retrieval_method == FEED else "page"
    stored_kind = monitor.get("snapshot_method")
    format_switched = bool(
        previous_hash is not None and stored_kind and stored_kind != source_kind
    )
    if format_switched:
        # Feed entries and page text are different representations of the
        # same source. Comparing them would look like "everything changed".
        closed = store.supersede_open_assessment_work(monitor_id)
        _log(
            "[Monitor] The source is now read in a different format; storing a new baseline",
            was=stored_kind,
            now=source_kind,
            superseded=closed or None,
        )
    else:
        _collapse_stale_work(store, monitor_id)
    if previous_hash is None or format_switched:
        changed = False
        change_status = "baseline"
        assessment: MeaningfulChangeAssessment | None = None
        action: ActionDecision | None = None
        _log("[Monitor] Baseline stored")
    elif (not hash_changed or texts_match) and not _open_assessment_work(
        store, monitor_id
    ):
        changed = False
        change_status = "unchanged"
        assessment = None
        action = None
        _log(
            "[Monitor] Material content unchanged"
            if hash_changed
            else "[Monitor] Hash unchanged"
        )
    else:
        changed = True
        change_status = "changed"
        comparison_base = _comparison_baseline(store, monitor, previous_observation)
        assessment, action, outcome, dedupe = _judge_material_change(
            store,
            monitor,
            previous_observation=comparison_base,
            current_observation=current_observation,
            page_text=result.page_text,
            goal_match=goal_match,
            assess_fn=assess_fn,
            action_fn=action_fn,
            evidence_fn=evidence_fn,
            source_links=list(result.source_links or []),
            link_sections=dict(result.link_sections or {}),
        )
        if outcome == "unchanged":
            changed = False
            change_status = "unchanged"
            assessment = None
            action = None
        elif outcome == "pending":
            store.mark_checked(monitor_id)
            store.note_latest_seen(
                monitor_id,
                content=current_observation,
                content_hash=current_hash,
            )
            return _pending_judgment_response(
                store,
                monitor,
                result=result,
                previous_observation=previous_observation,
                current_observation=current_observation,
                current_hash=current_hash,
                previous_checked_at=previous["checked_at"] if previous else None,
                record_observation=True,
                dedupe_hash=dedupe,
            )
        elif outcome == "failed":
            change_status = "error"
            assessment = None
            action = None
        logger.info("[Analysis] Goal: %s", _preview(monitor["goal"]))
        logger.info(
            "[Analysis] Previous relevant content: %s",
            _preview(previous_observation),
        )
        logger.info(
            "[Analysis] Current relevant content: %s",
            _preview(current_observation),
        )
        logger.info(
            "[ANALYSIS] meaningful_change=%s action_required=%s reason=%s",
            str(assessment.meaningful_change).lower() if assessment else "n/a",
            str(assessment.action_required).lower() if assessment else "n/a",
            _preview(assessment.reason) if assessment else "",
        )
        logger.info(
            "[ACTION] decision=%s",
            action.action_type if action is not None else "ignore",
        )

    summary = _check_summary(
        change_status=change_status,
        result=result,
        assessment=assessment,
        action=action,
    )
    agents, agent_trace = build_agent_trace(
        change_status=change_status,
        tool_used=result.tool_used,
        assessment=assessment,
        action=action,
        monitoring_summary=_monitoring_trace_summary(result),
    )
    observation = store.add_observation(
        monitor_id,
        content_hash=current_hash,
        summary=summary,
        meaningful_change=assessment.meaningful_change if assessment else None,
        reason=assessment.reason if assessment else None,
        action_required=assessment.action_required if assessment else None,
        change_status=change_status,
        agents=agents,
        agent_trace=[item.model_dump() for item in agent_trace],
        observed_facts=list(result.observed_facts),
        observed_fact_records=[
            item.model_dump() for item in result.observed_fact_records
        ],
        relevant_excerpt=result.relevant_excerpt,
        title=result.title,
        fetch_method=result.fetch_method,
        source_url=result.url,
    )
    stored_content = current_observation
    if stored_content is None:
        stored_content = monitor.get("previous_content")
    store.note_latest_seen(
        monitor_id,
        content=stored_content,
        content_hash=current_hash,
    )
    store.update_after_check(
        monitor_id,
        previous_content=stored_content,
        previous_content_hash=current_hash,
        last_change=change_status,
        status="monitoring",
        content_changed=change_status == "changed",
    )
    if stored_kind != source_kind:
        store.set_snapshot_method(monitor_id, source_kind)

    alert_id = None
    notification_status = None
    alert_notification = None
    # One event alerts once. When the goal asks to hear about it every time,
    # only an alert from this same occurrence (made since the page last
    # changed before this check) counts as a duplicate.
    repeat_since = None
    if assessment is not None and assessment.repeat_requested:
        last_changed = monitor.get("last_changed_at")
        if isinstance(last_changed, datetime):
            repeat_since = last_changed.isoformat()
        elif last_changed:
            repeat_since = str(last_changed)
    existing_alert = store.get_alert_by_monitor_and_hash(
        monitor_id, current_hash, since=repeat_since
    )
    # Pages re-render: a list can briefly lose an item and show it again with
    # a different fingerprint (relative times, counters). The item's own link
    # identifies it, so an item that already has an alert is not new again.
    if existing_alert is None and assessment is not None and assessment.new_item_links:
        already = store.alerted_item_urls(monitor_id, since=repeat_since)
        fresh = [
            link for link in assessment.new_item_links if item_identity(link.url) not in already
        ]
        if not fresh:
            existing_alert = {"alert_id": None}
            _log("[Alert] Every new item already has an alert; not alerting again")
        else:
            assessment.new_item_links = fresh
    if (
        _should_create_alert(
            change_status,
            assessment,
            action,
            previous=monitor.get("previous_content"),
            current=current_observation,
        )
        and assessment
        and action
        and existing_alert is None
    ):
        alert_notification = _alert_user_notification(
            url=monitor["url"],
            previous=assessment.previous_relevant_content
            or monitor.get("previous_content"),
            current=assessment.current_relevant_content or current_observation,
            assessment=assessment,
        )
        try:
            alert = store.create_alert(
                monitor_id,
                content_hash=current_hash,
                summary=summary,
                reason=assessment.reason,
                action_required=assessment.action_required,
                action_type=action.action_type,
                human_loop_state=action.human_loop_state,
                user_notification=alert_notification,
                links=[link.model_dump() for link in assessment.new_item_links],
                since=repeat_since,
            )
            if not alert or not alert.get("alert_id"):
                raise RuntimeError("Failed to persist alert.")
            alert_id = alert["alert_id"]
            delivered = deliver_alert(store, alert_id)
            notification_status = delivered.status
        except MonitoringCheckError:
            raise
        except Exception as exc:
            raise MonitoringCheckError(
                "alert_persistence_error",
                "The page change was meaningful but Sentinel could not save the alert.",
            ) from exc
    if change_status == "changed":
        logger.info(
            "[ALERT] Decision: %s Monitor ID: %s Meaningful change: %s Alert created: %s Alert ID: %s",
            action.action_type if action is not None else "ignore",
            monitor_id,
            str(assessment.meaningful_change).lower() if assessment else "n/a",
            str(alert_id is not None).lower(),
            alert_id or "(none)",
        )
        logger.info("[Alert] Alert created: %s", str(alert_id is not None).lower())
        logger.info("[Alert] Alert ID: %s", alert_id or "(none)")

    if action is not None:
        store.add_action_history(
            monitor_id,
            action_type=action.action_type,
            human_loop_state=action.human_loop_state,
            summary=action.summary,
            alert_id=alert_id,
        )

    return MonitorCheckResponse(
        monitor_id=monitor_id,
        goal=monitor["goal"],
        url=monitor["url"],
        status=_tool_status(change_status),  # type: ignore[arg-type]
        changed=changed,
        change_status=change_status,  # type: ignore[arg-type]
        hash_changed=changed,
        summary=summary,
        message=summary,
        old_content=monitor.get("previous_content") if changed else None,
        new_content=current_observation if changed else None,
        previous_checked_at=previous["checked_at"] if previous else None,
        checked_at=observation["checked_at"],
        tool_used=result.tool_used,
        content_hash=current_hash,
        meaningful_change=assessment.meaningful_change if assessment else None,
        reason=assessment.reason if assessment else None,
        action_required=assessment.action_required if assessment else None,
        alert_id=alert_id,
        action_type=action.action_type if action else None,
        human_loop_state=action.human_loop_state if action else None,
        user_notification=alert_notification
        if alert_notification
        else (action.user_notification if action else None),
        notification_status=notification_status,
        agents=agents,
        agent_trace=agent_trace,
        observed_facts=list(result.observed_facts),
        observed_fact_records=list(result.observed_fact_records),
        relevant_excerpt=result.relevant_excerpt,
        fetch_method=result.fetch_method,
        retrieval_method=result.retrieval_method,
        title=result.title,
        previous_observation=monitor.get("previous_content") if changed else None,
        current_observation=current_observation,
        result_status=_result_status(
            change_status,
            assessment.meaningful_change if assessment else None,
        ),
        new_item_links=list(assessment.new_item_links) if assessment else [],
    )
