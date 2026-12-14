"""Provider-reported model usage. Prompts, keys, and page text are not stored."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator
import logging

logger = logging.getLogger("sentinel.model_usage")

_scope: ContextVar[dict[str, Any] | None] = ContextVar("sentinel_usage_scope", default=None)


@contextmanager
def usage_scope(store: Any, monitor_id: str, unit_id: str | None) -> Iterator[None]:
    token = _scope.set({"store": store, "monitor_id": monitor_id, "unit_id": unit_id})
    try:
        yield
    finally:
        _scope.reset(token)


def provider_usage(result: Any) -> dict[str, int] | None:
    """Return provider-reported token counts, or None when the response has none.

    A zero total is not treated as a measurement. Visible response length is
    never converted into a token estimate.
    """
    metrics = getattr(result, "metrics", None)
    usage = getattr(metrics, "accumulated_usage", None) if metrics is not None else None
    if not isinstance(usage, dict):
        return None
    prompt = usage.get("inputTokens")
    completion = usage.get("outputTokens")
    total = usage.get("totalTokens")
    numbers = [value for value in (prompt, completion, total) if isinstance(value, int)]
    if not numbers or not any(value > 0 for value in numbers):
        return None
    measured: dict[str, int] = {}
    if isinstance(prompt, int):
        measured["prompt_tokens"] = prompt
    if isinstance(completion, int):
        measured["completion_tokens"] = completion
    if isinstance(total, int):
        measured["total_tokens"] = total
    return measured


def configured_model_name() -> str:
    try:
        from app.config import get_settings

        settings = get_settings()
    except Exception:
        return "unknown"
    if settings.model_provider.strip().lower() == "ollama":
        return settings.ollama_model or "ollama"
    return settings.groq_model or "groq"


def failure_outcome(exc: BaseException) -> str:
    text = f"{type(exc).__name__} {exc}".lower().replace("_", " ")
    if any(
        marker in text
        for marker in ("rate limit", "429", "tokens per day", "tokens per minute", "quota", "throttl")
    ):
        return "rate_limited"
    return "error"


def record_model_call(
    agent_name: str,
    model_name: str,
    outcome: str,
    usage: dict[str, int] | None,
) -> None:
    """Log and, when a monitor check is active, persist one provider call."""
    source = "provider" if usage else "unavailable"
    prompt = usage.get("prompt_tokens") if usage else None
    completion = usage.get("completion_tokens") if usage else None
    total = usage.get("total_tokens") if usage else None
    scope = _scope.get()
    monitor_id = scope.get("monitor_id") if scope else None
    unit_id = scope.get("unit_id") if scope else None
    logger.info(
        "[MODEL USAGE] monitor_id=%s unit=%s agent=%s model=%s outcome=%s "
        "source=%s prompt_tokens=%s completion_tokens=%s total_tokens=%s",
        monitor_id or "(none)",
        (unit_id or "(none)")[:12],
        agent_name,
        model_name,
        outcome,
        source,
        prompt if prompt is not None else "unavailable",
        completion if completion is not None else "unavailable",
        total if total is not None else "unavailable",
    )
    store = scope.get("store") if scope else None
    if store is None or not monitor_id:
        return
    store.add_model_usage(
        monitor_id,
        unit_id=unit_id,
        agent_name=agent_name,
        model_name=model_name,
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        outcome=outcome,
        usage_source=source,
    )
