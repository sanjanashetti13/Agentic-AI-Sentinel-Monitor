"""Provider usage is stored only when the response reports it."""

from app.services.usage_log import provider_usage, record_model_call, usage_scope
from app.storage.database import MonitorStore


class _Metrics:
    def __init__(self, usage):
        self.accumulated_usage = usage


class _Result:
    def __init__(self, usage):
        self.metrics = _Metrics(usage)


def test_zero_usage_is_unavailable() -> None:
    assert provider_usage(_Result({"inputTokens": 0, "outputTokens": 0, "totalTokens": 0})) is None
    assert provider_usage(_Result(None)) is None


def test_provider_usage_is_stored_by_monitor(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "usage.db"))
    store.initialize()
    monitor = store.create_monitor("Tell me when registration opens.", "https://example.com/register")
    measured = provider_usage(
        _Result({"inputTokens": 82, "outputTokens": 40, "totalTokens": 122})
    )
    with usage_scope(store, monitor["id"], "unit-1"):
        record_model_call("analysis_agent", "openai/gpt-oss-20b", "success", measured)
        record_model_call("supervisor_agent", "openai/gpt-oss-20b", "success", None)
    summary = store.model_usage_summary(monitor["id"])
    by_agent = {row["agent_name"]: row for row in summary}
    assert by_agent["analysis_agent"]["usage_source"] == "provider"
    assert by_agent["analysis_agent"]["prompt_tokens"] == 82
    assert by_agent["analysis_agent"]["completion_tokens"] == 40
    assert by_agent["analysis_agent"]["total_tokens"] == 122
    assert by_agent["analysis_agent"]["requests"] == 1
    assert by_agent["supervisor_agent"]["usage_source"] == "unavailable"
    assert by_agent["supervisor_agent"]["prompt_tokens"] is None
    assert by_agent["supervisor_agent"]["requests"] == 1
