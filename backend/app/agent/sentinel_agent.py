from __future__ import annotations

import json
import re
from typing import Any

from strands import Agent, tool
from strands.models.openai import OpenAIModel
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.models.schemas import MeaningfulChangeAssessment, ObservedFact, SentinelResult
from app.services.usage_log import (
    configured_model_name,
    failure_outcome,
    provider_usage,
    record_model_call,
)

# Internal structured output for the Monitoring Agent. Hashes and page
# text in this model are ignored; the tool payload is authoritative.
class MonitoringAgentJSON(BaseModel):
    url: str | None = None
    title: str | None = None
    fetch_method: str | None = None
    status: str | None = None
    readable_content: str | None = None
    relevant_excerpt: str | None = None
    observed_facts: list[Any] = Field(default_factory=list)
    content_hash: str | None = None
    fetched_at: str | None = None
    reasoning: str | None = None
from app.tools.web_monitor import WebpageToolError
from app.tools.web_monitor import check_webpage as fetch_webpage
from app.tools.web_monitor import render_webpage

PAGE_TEXT_CHAR_LIMIT = 8000
FACT_CHAR_LIMIT = 400
REASONING_CHAR_LIMIT = 400
MAX_OBSERVED_FACTS = 8
UNCHANGED_SUMMARY = "No meaningful change detected."
_BLOCKING_TOOL_CODES = {
    "captcha_required",
    "otp_required",
    "authentication_required",
    "access_denied",
    "login_required",
    "bot_protection",
    "paywall",
    "blocked_requires_user",
}

SYSTEM_PROMPT = """
You are Sentinel's Website Monitoring Agent.

You observe a monitored source. You do not decide whether the source
changed (SHA-256 hashing does that). You do not decide whether a change
is meaningful (the Analysis Agent does that). You do not create alerts
(the Action Agent does that).

You have two page tools:
- check_webpage reads the page over HTTP. Call this first.
- render_page loads the page in a browser. Call it when the HTTP reading
  does not contain the information the user's goal needs, or when the HTTP
  result is only a script shell.

Choose the tool from the goal and the tool results. Do not follow a rule
for a particular website. Do not decide whether the goal is satisfied.
You MUST call at least one page tool before answering. Do not claim you
fetched a page unless you used a tool. Do not invent page content. Every
fact must come from a tool result.

From the user's natural-language goal, identify what currently present
information is relevant. Ignore navigation, cookies, ads, and other
page chrome unless the goal asks about them.

If the tool fails (HTTP error, timeout, network, CAPTCHA, login, OTP,
bot protection, paywall), report that structured failure. Never bypass
access controls.

Return only a JSON object with keys:
  url, title, fetch_method, status, readable_content, relevant_excerpt,
  observed_facts, content_hash, fetched_at, reasoning

Rules for that JSON:
- Copy url, title, fetch_method, content_hash, fetched_at, and
  readable_content from the tool result. Do not invent them.
- fetch_method is "http" or "browser" exactly as the tool returned.
- status is "ok" if the tool succeeded, "blocked_requires_user" for
  CAPTCHA/login/OTP/paywall/bot protection, or "error" otherwise.
- observed_facts: an array of objects, each with field, value, and
  evidence (or source_excerpt). field is a short snake_case name for
  the goal-relevant item. value is the current value copied from the
  page. evidence is the exact sentence from readable_content. You may
  also return short strings if an object is not possible. Do not say
  that something "changed". Ignore navigation, cookies, ads, and other
  page chrome unless the goal asks about them.
- relevant_excerpt: the goal-relevant portion of readable_content,
  including enough surrounding text to show where the fact was found.
- reasoning: one or two factual sentences about what is currently on
  the page. Not hidden chain-of-thought.
- Do not follow hardcoded keyword workflows. Reason from the goal.
""".strip()

ANALYSIS_PROMPT = """
You are Sentinel's Analysis Agent.

A deterministic content-hash comparison has already established that a
monitored source changed. Your job is to decide whether that change is
meaningful for the user's natural-language goal.

Rules:
- Reason only from the user's goal and the provided previous/current
  observations and the factual change record. Ignore unrelated page chrome.
- Do not invent details that are not supported by the excerpts.
- A different content hash only means the observation changed. The
  monitor log records that change whether or not you alert.
- meaningful_change is true only when this change is the event the user
  asked to be told about. Decide that from the user's own words.
- If the user limited the purpose, only that purpose is meaningful. A
  different purpose is not meaningful, even when it mentions a name or
  value from the goal.
- If the user said some cases should not be shown, those cases are not
  alerts. Do not report them as violations that need action.
- The summary and reason must describe what changed, and they must agree
  with the booleans. When the change is outside the user's purpose, say
  so and set both booleans to false.
- Counts, timestamps, and navigation matter only when the user's goal
  asks about them.
- If the factual record lists added or removed item ids, or a title edit
  of an existing id, treat that as evidence about the source. You decide
  whether it matches the goal.
- action_required is true only when meaningful_change is true, or when
  the source failed, access is blocked, or required content disappeared
  and the user must intervene. A change the user did not ask to see is
  not an intervention.
- Return only a JSON object with keys:
  meaningful_change (boolean), summary (string), reason (string),
  action_required (boolean), confidence (number from 0 to 1, or null),
  changed_items (array of short strings describing what changed, or []),
  previous_relevant_content (string or null),
  current_relevant_content (string or null),
  evidence_sufficient (boolean; true unless the observations lack the
  information needed to decide the goal),
  follow_url (string or null; when evidence is not sufficient, set this
  to one exact URL from SOURCE LINKS that would supply the missing
  evidence, otherwise null),
  new_item_links (array of objects with title and url, or []),
  repeat_requested (boolean; see below).
- Set repeat_requested to true only when the user's goal asks to be told
  every time the same thing happens again (for example "every time",
  "each time", "whenever it happens again", "keep alerting me").
  Otherwise set it to false: the user hears about an event once.
- When meaningful_change is true and the change adds or updates specific
  items (for example papers, videos, posts, listings), put each item that
  satisfies the user's goal in new_item_links. Copy the url exactly from
  SOURCE LINKS and use the item's own title. Do not list items that do not
  satisfy the goal, items that were already present before, or page
  navigation. If SOURCE LINKS has no link for an item, leave it out.
  When meaningful_change is false, new_item_links is [].
- When the evidence is not sufficient, set evidence_sufficient to false.
  Do not treat missing evidence as proof that the goal was not met.
- The user's words name a kind of item and whose item it is. Match both.
  SOURCE LINKS may be grouped under the heading of the page section where
  each link appears. Sections of community or user-made content,
  reactions, recommendations, related items, trending or top selections,
  advertisements, and comments hold items that other people made or that
  the page promotes. An item credited to another account (for example
  "clipped by", "reposted by", "shared by", "posted by" someone else) is
  not new content from the monitored source unless the user asked for that
  kind of item. A section that shows a changing selection can show
  different items on every visit; a different selection is not a new
  upload by the source. If every changed item is of that kind, or of a
  different kind than the user named, set meaningful_change and
  action_required to false and say why in reason.
- Do not invent a URL. Use follow_url only for a link that was supplied.
- Do not claim that a full document was read unless the additional
  evidence contains that document. A title or abstract is not the full text.
""".strip()

ACTION_PROMPT = """
You are Sentinel's Action Agent.

You receive a structured change analysis and decide the next action.
You do not fetch pages and you do not re-judge hash equality.

Allowed action_type values:
- ignore
- create_alert
- notify_user
- request_approval

Allowed human_loop_state values:
- no_action
- notification
- approval_required
- blocked_requires_user

Safety rules:
- Never bypass CAPTCHA, OTP, login, or other security controls.
- If the excerpts or analysis indicate a CAPTCHA, OTP, or authentication
  wall, return blocked_requires_user and request_approval.
- For consequential external operations (purchases, applications, sending
  messages, changing accounts), require human approval.
- Do not take dangerous autonomous actions.
- If meaningful_change is false or action_required is false, choose
  ignore and no_action.
- If the analysis reason says this is not the event the user asked to
  hear about, or the user asked for this not to be shown, choose ignore
  and no_action.
- If both booleans are true and the reason says the user's goal is
  satisfied, use create_alert or notify_user. Do not return ignore then.
- Do not alert merely because the page changed or because a name from
  the goal appeared.
- If the source failed or access is blocked and the user must intervene,
  prefer notify_user or create_alert. Use request_approval when a human
  must authorize more.

Return only a JSON object with keys:
  action_type, human_loop_state, summary, reason, user_notification,
  requires_approval (boolean), blocked_reason (string or null).
""".strip()

SUPERVISOR_PROMPT = """
You are Sentinel's Supervisor Agent.

You coordinate specialist agents. You do not fetch webpages yourself,
you do not replace hash comparison, and you do not skip specialists.

Specialist tools:
- monitoring_agent: obtain a structured source observation.
- analysis_agent: decide whether a hash-detected change is meaningful.
- action_agent: decide the next alert/notification/approval action.

Workflow:
1. Use monitoring_agent when current source information is needed.
2. Use analysis_agent only after a change has already been detected.
3. Use action_agent after analysis, to decide what to do.
4. Synthesize a concise final result from the specialists' structured outputs.

Do not invent observations. Do not bypass human-in-the-loop safety.
n8n is not an agent; you are coordinating the AI specialists only.
""".strip()


class AgentConfigError(Exception):
    """Raised when the Sentinel agent cannot be configured."""


@tool(name="check_webpage")
def check_webpage(url: str) -> dict[str, Any]:
    """Fetch a public webpage and return a normalized observation.

    This is the only way to obtain page content. Default path is HTTPX
    plus BeautifulSoup. Playwright is used only when the HTTP response
    is a JavaScript-heavy empty shell. Do not invent page content.
    Do not bypass CAPTCHA, login, OTP, bot protection, or paywalls.

    Args:
        url: The http:// or https:// URL to inspect.
    """
    try:
        observation = fetch_webpage(url)
        return observation.model_dump(mode="json")
    except WebpageToolError as exc:
        return exc.to_dict()


@tool(name="render_page")
def render_page(url: str) -> dict[str, Any]:
    """Render a public page in a browser and return its readable text.

    Use this when check_webpage did not expose the information the user's
    goal needs. Do not use it to bypass CAPTCHA, login, OTP, bot protection,
    or paywalls. Do not invent page content.

    Args:
        url: The http:// or https:// URL to render.
    """
    try:
        observation = render_webpage(url)
        return observation.model_dump(mode="json")
    except WebpageToolError as exc:
        return exc.to_dict()


def groq_request_params(model_id: str) -> dict[str, Any]:
    """Groq Chat Completions parameters that avoid reasoningContent issues.

    GPT-OSS models return a separate reasoning field that Strands' Chat
    Completions provider cannot send back on the next turn. Groq's
    include_reasoning=false keeps that field out of the response.

    Qwen reasoning can be turned off with reasoning_effort=none.
    """
    params: dict[str, Any] = {
        "temperature": 0.2,
        "max_tokens": 2048,
    }
    extra_body: dict[str, Any] = {}
    if model_id.startswith("openai/gpt-oss"):
        extra_body["include_reasoning"] = False
    elif model_id.startswith("qwen/"):
        extra_body["reasoning_effort"] = "none"
    if extra_body:
        params["extra_body"] = extra_body
    return params


def create_groq_model(settings: Settings | None = None) -> OpenAIModel:
    settings = settings or get_settings()
    if not settings.groq_api_key.strip():
        raise AgentConfigError(
            "GROQ_API_KEY is missing. Copy backend/.env.example to "
            "backend/.env and add a Groq API key."
        )

    return OpenAIModel(
        client_args={
            "api_key": settings.groq_api_key,
            "base_url": settings.groq_base_url,
            "timeout": 20.0,
            "max_retries": 0,
        },
        model_id=settings.groq_model,
        params=groq_request_params(settings.groq_model),
    )


def create_ollama_model(settings: Settings | None = None) -> OpenAIModel:
    settings = settings or get_settings()
    if not settings.ollama_model.strip():
        raise AgentConfigError(
            "OLLAMA_MODEL is missing. Set OLLAMA_MODEL to use the local fallback."
        )
    return OpenAIModel(
        client_args={
            "api_key": "ollama",
            "base_url": settings.ollama_base_url,
            "timeout": 20.0,
            "max_retries": 0,
        },
        model_id=settings.ollama_model,
        params={"temperature": 0.2, "max_tokens": 2048},
    )


def create_model(settings: Settings | None = None) -> OpenAIModel:
    settings = settings or get_settings()
    provider = settings.model_provider.strip().lower()
    if provider == "ollama":
        return create_ollama_model(settings)
    return create_groq_model(settings)


def create_sentinel_agent(
    model: Any | None = None,
    tools: list[Any] | None = None,
) -> Agent:
    """Create Sentinel's Monitoring Agent (backward-compatible factory)."""
    return create_monitoring_agent(model=model, tools=tools)


def create_monitoring_agent(
    model: Any | None = None,
    tools: list[Any] | None = None,
) -> Agent:
    """Create the Monitoring Agent. It observes sources; it does not analyze."""
    return Agent(
        name="monitoring_agent",
        description=(
            "Observes a monitored webpage by choosing check_webpage or "
            "render_page. Returns facts from the tool result. Does not "
            "decide whether the user's goal is satisfied."
        ),
        model=model or create_model(),
        system_prompt=SYSTEM_PROMPT,
        tools=[check_webpage, render_page] if tools is None else tools,
        callback_handler=None,
        retry_strategy=None,
    )


def create_analysis_agent(model: Any | None = None) -> Agent:
    """Create the Analysis Agent. It reasons about already-detected changes."""
    return Agent(
        name="analysis_agent",
        description=(
            "Decides whether a hash-detected change is meaningful for the "
            "user's natural-language goal."
        ),
        model=model or create_model(),
        system_prompt=ANALYSIS_PROMPT,
        tools=[],
        callback_handler=None,
        retry_strategy=None,
    )


def create_action_agent(model: Any | None = None) -> Agent:
    """Create the Action Agent. It decides alerts, notifications, and HITL."""
    return Agent(
        name="action_agent",
        description=(
            "Decides whether to ignore, create an alert, notify the user, "
            "or request approval. Never bypasses CAPTCHA, OTP, or login."
        ),
        model=model or create_model(),
        system_prompt=ACTION_PROMPT,
        tools=[],
        callback_handler=None,
        retry_strategy=None,
    )


def _content_blocks(message: Any) -> list[dict[str, Any]]:
    if isinstance(message, dict):
        content = message.get("content", [])
    else:
        content = getattr(message, "content", [])
    return content if isinstance(content, list) else []


def _parse_json_object(text: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _payload_from_tool_result(tool_result: dict[str, Any]) -> dict[str, Any] | None:
    for item in tool_result.get("content") or []:
        if not isinstance(item, dict):
            continue
        raw_json = item.get("json")
        if isinstance(raw_json, dict):
            return raw_json
        text = item.get("text")
        if isinstance(text, str):
            parsed = _parse_json_object(text)
            if parsed is not None:
                return parsed
    return None


_PAGE_TOOLS = {"check_webpage", "render_page"}


def extract_check_webpage_payload(agent: Any) -> dict[str, Any] | None:
    """Read the latest page-tool observation from Strands messages.

    Strands runs tools in a worker thread, so thread-local/contextvar capture
    is unreliable. The tool return value is stored on the agent as toolResult.
    The latest check_webpage or render_page result is the observation.
    """
    latest: dict[str, Any] | None = None
    webpage_tool_ids: set[str] = set()
    for message in getattr(agent, "messages", []):
        for block in _content_blocks(message):
            if not isinstance(block, dict):
                continue
            tool_use = block.get("toolUse")
            if isinstance(tool_use, dict) and tool_use.get("name") in _PAGE_TOOLS:
                tool_id = tool_use.get("toolUseId")
                if isinstance(tool_id, str):
                    webpage_tool_ids.add(tool_id)
            tool_result = block.get("toolResult")
            if not isinstance(tool_result, dict):
                continue
            result_id = tool_result.get("toolUseId")
            if webpage_tool_ids and isinstance(result_id, str) and result_id not in webpage_tool_ids:
                continue
            parsed = _payload_from_tool_result(tool_result)
            if parsed is not None:
                latest = parsed
    return latest


def used_check_webpage(agent: Agent) -> bool:
    for message in getattr(agent, "messages", []):
        for block in _content_blocks(message):
            if not isinstance(block, dict):
                continue
            tool_use = block.get("toolUse")
            if isinstance(tool_use, dict) and tool_use.get("name") in _PAGE_TOOLS:
                return True
    return False


def _final_text(result: Any) -> str:
    message = getattr(result, "message", None)
    texts: list[str] = []
    for block in _content_blocks(message):
        if isinstance(block, dict) and block.get("text"):
            texts.append(str(block["text"]))
    if texts:
        return "\n".join(texts).strip()
    return str(result).strip()


def clip_page_text(text: str | None, limit: int = PAGE_TEXT_CHAR_LIMIT) -> str | None:
    """Keep a bounded readable snapshot for later comparison."""
    if text is None:
        return None
    cleaned = text.strip()
    if not cleaned:
        return None
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit]


_TOKEN_RE = re.compile(r"[A-Za-z0-9$%.]+")
_CHANGE_CLAIM_RE = re.compile(
    r"\b(changed|has changed|no longer|used to be|previously was)\b",
    re.IGNORECASE,
)


def _collapsed(text: str) -> str:
    return " ".join(text.lower().split())


def text_is_grounded(candidate: str, source: str) -> bool:
    """True when candidate content is supported by the fetched page text."""
    cleaned = candidate.strip()
    if not cleaned or not source.strip():
        return False
    if _collapsed(cleaned) in _collapsed(source):
        return True
    tokens = [token for token in _TOKEN_RE.findall(cleaned.lower()) if len(token) > 1]
    if len(tokens) < 2:
        return False
    haystack = source.lower()
    hits = sum(1 for token in tokens if token in haystack)
    return (hits / len(tokens)) >= 0.7


def _fact_display(record: ObservedFact) -> str:
    value = " ".join(record.value.split())
    field = (record.field or "").strip()
    if field and value:
        return f"{field}: {value}"[:FACT_CHAR_LIMIT]
    return value[:FACT_CHAR_LIMIT]


def parse_observed_fact(raw: Any) -> ObservedFact | None:
    if isinstance(raw, ObservedFact):
        value = raw.value.strip()
        return raw if value else None
    if isinstance(raw, str):
        fact = " ".join(raw.split())
        if not fact:
            return None
        return ObservedFact(value=fact[:FACT_CHAR_LIMIT], evidence=fact[:FACT_CHAR_LIMIT])
    if isinstance(raw, dict):
        value = " ".join(str(raw.get("value") or "").split())
        if not value and raw.get("field"):
            value = " ".join(str(raw.get("field")).split())
        if not value:
            return None
        evidence = raw.get("evidence") or raw.get("source_excerpt")
        evidence_text = " ".join(str(evidence).split()) if evidence else None
        field = str(raw.get("field")).strip() if raw.get("field") else None
        heading = str(raw.get("heading")).strip() if raw.get("heading") else None
        return ObservedFact(
            field=field,
            value=value[:FACT_CHAR_LIMIT],
            evidence=(evidence_text[:FACT_CHAR_LIMIT] if evidence_text else None),
            source_excerpt=(evidence_text[:FACT_CHAR_LIMIT] if evidence_text else None),
            heading=heading,
        )
    return None


def ground_observed_fact_records(
    facts: list[Any],
    page_text: str,
) -> list[ObservedFact]:
    grounded: list[ObservedFact] = []
    for raw in facts:
        record = parse_observed_fact(raw)
        if record is None:
            continue
        if not text_is_grounded(record.value, page_text):
            continue
        if record.evidence and not text_is_grounded(record.evidence, page_text):
            record = record.model_copy(update={"evidence": None, "source_excerpt": None})
        grounded.append(record)
        if len(grounded) >= MAX_OBSERVED_FACTS:
            break
    return grounded


def ground_observed_facts(facts: list[Any], page_text: str) -> list[str]:
    """Keep only short facts that appear in the fetched page."""
    return [_fact_display(item) for item in ground_observed_fact_records(facts, page_text)]


def ground_relevant_excerpt(excerpt: str | None, page_text: str | None) -> str | None:
    page = clip_page_text(page_text)
    if not page:
        return None
    cleaned = (excerpt or "").strip()
    if cleaned and text_is_grounded(cleaned, page):
        return clip_page_text(cleaned)
    return page


def normalize_fetch_method(value: Any) -> str | None:
    if value == "playwright":
        return "browser"
    if value in {"http", "browser"}:
        return value
    return None


def observation_status_from_tool(
    payload: dict[str, Any] | None,
    *,
    tool_used: bool,
) -> str:
    if not tool_used or payload is None:
        return "error"
    error = payload.get("error")
    if not error:
        return "ok"
    if error in _BLOCKING_TOOL_CODES or payload.get("human_loop_state") == "blocked_requires_user":
        return "blocked_requires_user"
    return "error"


def parse_monitoring_payload(text: str) -> dict[str, Any] | None:
    try:
        return parse_structured_payload(text, "not structured")
    except ValueError:
        return None


def _has_observation_fields(payload: dict[str, Any] | None) -> bool:
    if not payload:
        return False
    facts = payload.get("observed_facts")
    excerpt = payload.get("relevant_excerpt")
    return bool(isinstance(facts, list) and facts) or bool(
        isinstance(excerpt, str) and excerpt.strip()
    )


def _invoke_monitoring_agent(agent: Any, prompt: str) -> Any:
    try:
        return agent(
            prompt,
            structured_output_model=MonitoringAgentJSON,
            structured_output_prompt=(
                "Return only the monitoring JSON object described in your "
                "instructions, using the check_webpage tool result. Do not "
                "invent facts. Do not decide whether the page changed."
            ),
        )
    except TypeError:
        return agent(prompt)


def structured_observation_text(agent: Any, agent_text: str) -> str:
    """Prefer JSON already returned; otherwise ask Strands for structured output."""
    if _has_observation_fields(parse_monitoring_payload(agent_text)):
        return agent_text
    structured_fn = getattr(agent, "structured_output", None)
    if not callable(structured_fn):
        return agent_text
    try:
        parsed = structured_fn(
            MonitoringAgentJSON,
            "Return only the monitoring JSON object from the tool observation. "
            "Do not invent facts. Do not decide whether the page changed.",
        )
    except Exception:
        return agent_text
    if parsed is None:
        return agent_text
    dump = getattr(parsed, "model_dump_json", None)
    if callable(dump):
        return dump()
    if isinstance(parsed, dict):
        return json.dumps(parsed)
    return agent_text


def _agent_text_from_result(agent: Any, result: Any) -> str:
    structured = getattr(result, "structured_output", None)
    dump = getattr(structured, "model_dump_json", None) if structured is not None else None
    if callable(dump):
        return dump()
    return structured_observation_text(agent, _final_text(result))


def format_observation_summary(
    *,
    observed_facts: list[str],
    relevant_excerpt: str | None,
    reasoning: str | None,
    fallback: str,
) -> str:
    if observed_facts:
        return "Observed: " + "; ".join(observed_facts)
    if reasoning:
        return reasoning.strip()
    cleaned = fallback.strip()
    if cleaned.startswith("```"):
        cleaned = ""
    if cleaned.startswith("{"):
        cleaned = ""
    if cleaned:
        return cleaned
    if relevant_excerpt:
        clipped = clip_page_text(relevant_excerpt, limit=500)
        if clipped:
            return clipped
    return "Recorded a source observation."


def monitoring_prompt(goal: str, url: str, previous_excerpt: str | None) -> str:
    previous = clip_page_text(previous_excerpt, limit=2000) or (
        "(none — this is the first observation)"
    )
    return (
        "Observe the source. Call check_webpage first with the Page URL. "
        "If that result does not contain the information the goal needs, "
        "call render_page with the same URL. Do not invent content. Do not "
        "decide whether the goal is satisfied; hashing and the Analysis "
        "Agent handle that.\n\n"
        f"User monitoring goal:\n{goal}\n\n"
        f"Page URL:\n{url}\n\n"
        "Previous relevant observation (context only; do not judge change):\n"
        f"{previous}\n\n"
        "After the tool returns, extract only facts relevant to the user's goal "
        "and return only the JSON object described in your instructions."
    )


def _tool_string(payload: dict[str, Any], key: str) -> str | None:
    value = payload.get(key)
    if isinstance(value, str) and value.strip():
        return value
    return None


def build_sentinel_result(
    *,
    goal: str,
    url: str,
    model: str,
    tool_used: bool,
    tool_payload: dict[str, Any] | None,
    agent_text: str,
) -> SentinelResult:
    parsed = parse_monitoring_payload(agent_text) or {}
    status = observation_status_from_tool(tool_payload, tool_used=tool_used)

    if not tool_used:
        summary = agent_text.strip() or "The monitoring agent did not fetch the webpage."
        return SentinelResult(
            goal=goal,
            url=url,
            summary=summary,
            tool_used=False,
            model=model,
            tool_error="The monitoring agent did not use the webpage tool.",
            observation_status="error",
            reasoning=clip_page_text(parsed.get("reasoning") if isinstance(parsed.get("reasoning"), str) else None, REASONING_CHAR_LIMIT),
        )

    if tool_payload is None:
        return SentinelResult(
            goal=goal,
            url=url,
            summary=agent_text.strip() or "The webpage tool did not return an observation.",
            tool_used=True,
            model=model,
            tool_error="The webpage tool did not return a valid observation.",
            observation_status="error",
        )

    if tool_payload.get("error"):
        tool_error = str(tool_payload.get("message") or tool_payload.get("error"))
        reasoning = parsed.get("reasoning") if isinstance(parsed.get("reasoning"), str) else None
        return SentinelResult(
            goal=goal,
            url=url,
            summary=agent_text.strip() or tool_error,
            tool_used=True,
            model=model,
            tool_error=tool_error,
            observation_status=status,
            fetch_method=normalize_fetch_method(tool_payload.get("fetch_method")),
            title=_tool_string(tool_payload, "title"),
            reasoning=clip_page_text(reasoning, REASONING_CHAR_LIMIT),
        )

    page_text = _tool_string(tool_payload, "text")
    content_hash = _tool_string(tool_payload, "content_hash")
    title = _tool_string(tool_payload, "title")
    fetch_method = normalize_fetch_method(tool_payload.get("fetch_method")) or "http"
    raw_facts = parsed.get("observed_facts")
    fact_records: list[ObservedFact] = []
    facts: list[str] = []
    if isinstance(raw_facts, list) and page_text:
        fact_records = ground_observed_fact_records(raw_facts, page_text)
        facts = [_fact_display(item) for item in fact_records]
    raw_excerpt = parsed.get("relevant_excerpt")
    excerpt = ground_relevant_excerpt(
        raw_excerpt if isinstance(raw_excerpt, str) else None,
        page_text,
    )
    reasoning = parsed.get("reasoning") if isinstance(parsed.get("reasoning"), str) else None
    reasoning = clip_page_text(reasoning, REASONING_CHAR_LIMIT)
    if reasoning and page_text and not text_is_grounded(reasoning, page_text):
        reasoning = None
    summary = format_observation_summary(
        observed_facts=facts,
        relevant_excerpt=excerpt,
        reasoning=reasoning,
        fallback=agent_text,
    )
    return SentinelResult(
        goal=goal,
        url=_tool_string(tool_payload, "url") or url,
        summary=summary,
        tool_used=True,
        model=model,
        content_hash=content_hash,
        page_text=page_text,
        title=title,
        fetch_method=fetch_method,
        observation_status="ok",
        relevant_excerpt=excerpt,
        observed_facts=facts,
        observed_fact_records=fact_records,
        reasoning=reasoning,
        source_links=[
            str(item) for item in (tool_payload.get("source_links") or []) if item
        ],
        link_sections=_clean_link_sections(tool_payload.get("link_sections")),
    )


def _clean_link_sections(raw: Any) -> dict[str, list[str]]:
    if not isinstance(raw, dict):
        return {}
    return {
        str(url): [str(title) for title in titles if title]
        for url, titles in raw.items()
        if isinstance(titles, list)
    }


def parse_structured_payload(text: str, error_message: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.removeprefix("```json").removeprefix("```JSON").removeprefix("```")
        cleaned = cleaned.removesuffix("```").strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(error_message)
    try:
        payload = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(error_message) from exc
    if not isinstance(payload, dict):
        raise ValueError(error_message)
    return payload


def parse_meaningful_change_assessment(text: str) -> MeaningfulChangeAssessment:
    """Parse the Analysis Agent's structured change-assessment JSON."""
    payload = parse_structured_payload(
        text,
        "Sentinel did not return a structured change assessment.",
    )
    return MeaningfulChangeAssessment.model_validate(payload)


def assess_page_change(
    goal: str,
    previous_text: str | None,
    current_text: str | None,
    *,
    agent: Agent | None = None,
) -> MeaningfulChangeAssessment:
    """Ask the Analysis Agent whether a detected change is meaningful."""
    cleaned_goal = goal.strip()
    if not cleaned_goal:
        raise ValueError("A monitoring goal is required.")

    from app.tools.content_diff import describe_observation_change, extract_goal_match
    from app.tools.page_extract import hash_content

    previous_excerpt = clip_page_text(previous_text) or "(not available)"
    current_excerpt = clip_page_text(current_text) or "(not available)"
    match = extract_goal_match(cleaned_goal, previous_text, current_text)
    change_facts = describe_observation_change(previous_text, current_text)
    sentinel = agent or create_analysis_agent()
    prompt = (
        "A SHA-256 comparison already detected that the monitored observation "
        "changed. The monitor log will show that change either way. "
        "Set meaningful_change and action_required to true only when this "
        "change is the event the user asked to be told about. If the user "
        "limited the purpose, or said other cases should not be shown, those "
        "other cases are not alerts.\n\n"
        f"User monitoring goal:\n{cleaned_goal}\n\n"
        f"Previous hash: {hash_content(previous_text or '')}\n"
        f"Current hash: {hash_content(current_text or '')}\n\n"
        f"Factual change record (this does not decide the goal):\n{change_facts}\n\n"
        f"Previous normalized content:\n{previous_excerpt}\n\n"
        f"Current normalized content:\n{current_excerpt}\n\n"
        "Literal strings extracted from the goal, if any "
        f"(not a verdict): {', '.join(match.targets) or '(none)'}\n"
        f"Previous literal present: {match.previous_contains or '(n/a)'}\n"
        f"Current literal present: {match.current_contains or '(n/a)'}\n\n"
        "Return only the JSON object described in your instructions."
    )
    try:
        result = sentinel(prompt)
    except Exception as exc:
        record_model_call(
            "analysis_agent",
            configured_model_name(),
            failure_outcome(exc),
            None,
        )
        raise
    record_model_call(
        "analysis_agent",
        configured_model_name(),
        "success",
        provider_usage(result),
    )
    assessment = parse_meaningful_change_assessment(_final_text(result))
    if not assessment.previous_relevant_content:
        assessment.previous_relevant_content = match.previous_excerpt or None
    if not assessment.current_relevant_content:
        assessment.current_relevant_content = match.current_excerpt or None
    return assessment


def run_sentinel(
    goal: str,
    url: str,
    *,
    agent: Agent | None = None,
    previous_excerpt: str | None = None,
) -> SentinelResult:
    """Run the Monitoring Agent against one goal and URL.

    The agent must use check_webpage. SHA-256 hashes always come from the
    tool result, never from the model.
    """
    cleaned_goal = goal.strip()
    cleaned_url = url.strip()
    if not cleaned_goal:
        raise ValueError("A monitoring goal is required.")
    if not cleaned_url:
        raise ValueError("A URL is required.")

    settings = get_settings()
    sentinel = agent or create_monitoring_agent()
    result = _invoke_monitoring_agent(
        sentinel,
        monitoring_prompt(cleaned_goal, cleaned_url, previous_excerpt),
    )
    return build_sentinel_result(
        goal=cleaned_goal,
        url=cleaned_url,
        model=settings.groq_model,
        tool_used=used_check_webpage(sentinel),
        tool_payload=extract_check_webpage_payload(sentinel),
        agent_text=_agent_text_from_result(sentinel, result),
    )
