"""生产装配方契约（Seam B）：组件在调用方装配、session_start 由调用方写。"""

from agents.core.app_config import Config
from eval import container_runner


class _Recorder:
    def __init__(self):
        self.events = []
        self.finalized = 0

    def log_event(self, event, payload, step=None):
        self.events.append((event, payload, step))

    def finalize(self):
        self.finalized += 1


def _worker_config(**overrides) -> Config:
    values = {
        "trace": {"enabled": False},
        "llm": {"model": "worker-model"},
    }
    values.update(overrides)
    return Config(**values)


def test_worker_agent_uses_caller_built_builder_and_recall_shares_history(monkeypatch):
    monkeypatch.setattr(container_runner, "build_llm", lambda config: object())
    config = _worker_config(context={"recall": {"enabled": True}})

    agent = container_runner.build_worker_agent(config, object())

    assert agent.context_builder is not None
    assert agent.context_builder.pruner is None
    assert agent.context_builder.summarizer is None
    recall = agent.tool_runtime.registry.get_tool("Recall")
    assert recall is not None
    assert recall.history is agent.context_builder.history


def test_worker_agent_assembles_tools_into_runtime(monkeypatch):
    monkeypatch.setattr(container_runner, "build_llm", lambda config: object())

    agent = container_runner.build_worker_agent(_worker_config(), object())

    names = {tool.name for tool in agent.tool_runtime.registry.get_all_tools()}
    assert "Read" in names


def test_worker_still_rejects_trace_enabled():
    import pytest

    from agents.core.app_config import ConfigError

    with pytest.raises(ConfigError):
        container_runner.build_worker_agent(_worker_config(trace={"enabled": True}), object())


def test_baseline_assembly_writes_session_start_before_agent(monkeypatch, tmp_path):
    from baseline import _agent as baseline_agent

    events: list[tuple[str, dict]] = []

    class _FakeLogger:
        def __init__(self, output_dir, sanitize, html_include_raw_response):
            events.append(("__init__", {}))

        def log_event(self, event, payload, step=None):
            events.append((event, payload))

        def finalize(self):
            events.append(("finalize", {}))

    config = {
        "llm": {
            "model": "fake",
            "base_url": "http://localhost",
            "timeout": 20,
            "retry": {
                "max_retries": 0,
                "base_delay": 0.0,
                "max_delay": 0.0,
                "backoff_factor": 1.0,
                "jitter": False,
            },
        },
        "trace": {"enabled": True, "dir": str(tmp_path)},
        "tools": {
            name: {"enabled": False} for name in ("Read", "Write", "Edit", "Bash", "Grep", "Glob")
        },
    }
    import json

    payload = {
        "config": config,
        "task": "hi",
        "workspace": str(tmp_path),
    }
    path = tmp_path / "agent.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(baseline_agent, "TraceLogger", _FakeLogger, raising=False)
    monkeypatch.setattr(baseline_agent, "build_llm", lambda cfg: object())

    class _OneShot:
        model = "fake"

        def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
            from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType

            yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="ok")
            yield LLMStreamChunk(type=LLMStreamChunkType.DONE, usage={"total_tokens": 1})

        def invoke(self, *a, **k):
            raise AssertionError("not used")

    monkeypatch.setattr(baseline_agent, "build_llm", lambda cfg: _OneShot())

    assert baseline_agent.main([str(path)]) == 0

    names = [name for name, _ in events]
    assert "session_start" in names
    start_index = names.index("session_start")
    assert "__init__" in names and names.index("__init__") < start_index
    payload_keys = {"agent_name", "agent_type", "config"}
    assert set(events[start_index][1]) == payload_keys
