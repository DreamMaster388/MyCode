"""worker 单实例 run_task：任务/结果契约与安全开关。"""

from types import SimpleNamespace

import pytest

from agents.agent.code_agent import CodeAgent
from agents.agent.run import RunResult, RunStatus, RunUsage
from agents.core.app_config import Config, ConfigError
from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType, ToolCall
from agents.core.streaming import StreamEvent, StreamEventType
from agents.tools.response import ToolStatus
from agents.tools.result import ToolCallResult
from eval import container_runner


class _FakeSandbox:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def ensure_image(self, pull_timeout=0):
        return SimpleNamespace(ok=True, out="", err="")

    def start(self):
        return SimpleNamespace(ok=True, out="", err="")

    def model_patch(self, exclude_paths=None):
        return SimpleNamespace(ok=True, out="diff --git a/x b/x\n", err="")

    def stop(self):
        pass


def _finish_event(tool_name, result, call_id="c1", step=1):
    return StreamEvent.create(
        StreamEventType.TOOL_CALL_FINISH,
        "WorkerAgent",
        tool_call_id=call_id,
        tool_name=tool_name,
        result=result,
        step=step,
    )


class _FakeAgent:
    """只实现 run_task 依赖的公开事件入口。"""

    def __init__(self, result: RunResult, events=()):
        self._result = result
        self._events = list(events)
        self.prompts = []

    def stream_run(self, text, **kwargs):
        self.prompts.append(text)
        yield from self._events
        yield StreamEvent.create(StreamEventType.AGENT_FINISH, "WorkerAgent", result=self._result)


def _agent_result(
    *,
    steps=3,
    input_tokens=10,
    output_tokens=2,
    cached_tokens=0,
    cache_hit_available=True,
    duration_seconds=1.0,
    context_usage=None,
    status=RunStatus.SUCCESS,
    final_text="done",
):
    usage = RunUsage()
    usage.record(
        {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "cache_hit_tokens": cached_tokens,
            "cache_hit_available": cache_hit_available,
        }
    )
    return RunResult(
        final_text=final_text,
        status=status,
        steps=steps,
        duration_seconds=duration_seconds,
        usage=usage,
        context_usage=context_usage
        or {"categories": {"system": 1}, "tools": {}, "summary_calls": 0},
    )


def _config(**overrides) -> Config:
    values = {
        "trace": {"enabled": False},
        "llm": {"model": "worker-model"},
        "worker": {
            "container": {
                "network": "none",
                "pull_timeout": 123,
                "workdir": "/testbed",
            },
            "task_timeout": 60,
        },
    }
    values.update(overrides)
    return Config(**values)


def _task():
    return {
        "instance_id": "demo__1",
        "image": "demo:latest",
        "problem_statement": "fix it",
        "eval_script": "source /opt/miniconda3/bin/activate\nconda activate testbed\ncd /testbed\n",
        "test_patch": "",
        "test_files": [],
    }


def test_run_task_returns_single_instance_result(monkeypatch):
    captured = {}
    fake_agent = _FakeAgent(
        _agent_result(
            steps=3,
            input_tokens=10,
            output_tokens=2,
            cached_tokens=0,
            cache_hit_available=True,
            duration_seconds=1.0,
            context_usage={
                "categories": {"system": 1},
                "tools": {},
                "summary_calls": 0,
            },
        ),
        events=[
            _finish_event("Read", ToolCallResult(ToolStatus.SUCCESS, "ok")),
        ],
    )

    def fake_build_agent(config, sandbox):
        captured["config"] = config
        captured["sandbox"] = sandbox
        return fake_agent

    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    monkeypatch.setattr(container_runner, "build_worker_agent", fake_build_agent)

    record = container_runner.run_task(_config(), _task())

    assert record["status"] == "ok"
    assert record["instance_id"] == "demo__1"
    assert record["model_patch"] == "diff --git a/x b/x\n"
    assert record["model_name_or_path"] == "worker-model"
    assert "resolved" not in record
    assert record["steps"] == 3
    assert record["tokens"] == 12
    assert record["context_usage"]["categories"]["system"] == 1
    diag = record["diagnostics"]
    assert diag["tool_calls"] == {"Read": 1}
    assert diag["bash_calls"] == 0
    assert diag["unknown_tools"] == 0
    assert diag["tool_errors"] == 0
    assert "test_runs" not in diag
    assert "edited_files" not in diag
    assert diag["cache_hit_available"] is True
    assert "path_guard" not in diag
    assert "path_guard_denials" not in diag
    assert captured["sandbox"].kwargs["network"] == "none"
    assert fake_agent.prompts == ["fix it"]


def test_run_task_without_finish_event_fails_without_counts(monkeypatch):
    class _NoFinishAgent:
        def __init__(self):
            self.prompts = []

        def stream_run(self, text, **kwargs):
            self.prompts.append(text)
            yield _finish_event("Read", ToolCallResult(ToolStatus.SUCCESS, "ok"))

    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    monkeypatch.setattr(
        container_runner, "build_worker_agent", lambda config, sandbox: _NoFinishAgent()
    )

    record = container_runner.run_task(_config(), _task())

    assert record["status"] == "error"
    assert "stream_run 未产出 AGENT_FINISH 结果" in record["error"]
    assert "tool_calls" not in record["diagnostics"]
    assert record["diagnostics"]["tools"] == ["Read", "Write", "Edit", "Bash", "Grep", "Glob"]


def test_run_task_maps_events_through_worker_diagnostics(monkeypatch):
    events = [
        _finish_event("Bash", ToolCallResult(ToolStatus.SUCCESS, "ok"), call_id="c1"),
        _finish_event(
            "Missing",
            ToolCallResult(ToolStatus.ERROR, "❌ 错误：未找到工具 'Missing'", None),
            call_id="c2",
        ),
    ]
    events[1].data["result"] = ToolCallResult.for_unknown_tool("Missing")
    events.append(
        _finish_event(
            "Echo",
            ToolCallResult.for_invalid_arguments(ValueError("bad json")),
            call_id="c3",
        )
    )
    fake_agent = _FakeAgent(_agent_result(), events=events)

    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    monkeypatch.setattr(
        container_runner, "build_worker_agent", lambda config, sandbox: fake_agent
    )

    record = container_runner.run_task(_config(), _task())

    diag = record["diagnostics"]
    assert diag["tool_calls"] == {"Bash": 1, "Missing": 1}
    assert diag["bash_calls"] == 1
    assert diag["unknown_tools"] == 1
    assert diag["tool_errors"] == 1


def test_worker_trace_must_be_disabled():
    with pytest.raises(ConfigError):
        container_runner.run_task(_config(trace={"enabled": True}), _task())


def test_task_without_problem_statement_fails(monkeypatch):
    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    task = _task()
    task.pop("problem_statement")

    record = container_runner.run_task(_config(), task)

    assert record["status"] == "error"
    assert "problem_statement" in record["error"]


class _OneToolLLM:
    model = "fake-model"

    def __init__(self, tool_name, arguments):
        self._calls = 0
        self._tool_name = tool_name
        self._arguments = arguments

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        index = self._calls
        self._calls += 1
        if index % 2 == 0:
            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                tool_calls=[
                    ToolCall(id="c1", name=self._tool_name, arguments=self._arguments)
                ],
            )
        else:
            yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="完成")
            yield LLMStreamChunk(type=LLMStreamChunkType.DONE)


def test_run_task_counts_real_agent_events(monkeypatch):
    llm = _OneToolLLM("Missing", "{}")
    monkeypatch.setattr(container_runner, "build_llm", lambda config: llm)
    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)

    record = container_runner.run_task(_config(), _task())

    assert record["status"] == "ok"
    diag = record["diagnostics"]
    assert diag["tool_calls"] == {"Missing": 1}
    assert diag["unknown_tools"] == 1
    assert diag["tool_errors"] == 1


def test_build_worker_agent_returns_code_agent(monkeypatch):
    monkeypatch.setattr(container_runner, "build_llm", lambda config: object())

    agent = container_runner.build_worker_agent(_config(), object())

    assert type(agent) is CodeAgent
