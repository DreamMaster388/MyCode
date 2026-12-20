"""worker 单实例 run_task：任务/结果契约与安全开关。"""

from types import SimpleNamespace
from typing import Any

import pytest
from helpers import stream_chunks

from agents.agent.code_agent import CodeAgent
from agents.agent.event import AgentFinished, ToolCallFinished
from agents.agent.run import RunResult, RunStatus, RunUsage
from agents.core.app_config import Config, ConfigError
from agents.core.llm_response import ToolCall
from agents.tools.base import Tool, ToolParameter
from agents.tools.response import ToolResponse, ToolStatus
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


class _ImageUnavailableSandbox(_FakeSandbox):
    def ensure_image(self, pull_timeout=0):
        return SimpleNamespace(ok=False, out="", err="image missing")


class _StartFailedSandbox(_FakeSandbox):
    def start(self):
        return SimpleNamespace(ok=False, out="", err="start failed")


def _finish_event(tool_name, result, call_id="c1", step=1):
    return ToolCallFinished(
        run_index=1,
        step=step,
        timestamp=0.0,
        tool_call_id=call_id,
        tool_name=tool_name,
        result=result,
    )


class _FakeAgent:
    """只实现 run_task 依赖的入口：装配监听者后产出事件，run 返回运行结果。"""

    def __init__(self, result: RunResult, events=()):
        self._result = result
        self._events = list(events)
        self.prompts = []
        self.listeners = []

    def attach(self, listeners):
        self.listeners = list(listeners or [])

    def run(self, text):
        self.prompts.append(text)
        for event in self._events:
            for listener in self.listeners:
                listener(event)
        for listener in self.listeners:
            listener(
                AgentFinished(
                    run_index=1,
                    step=self._result.steps,
                    timestamp=0.0,
                    result=self._result,
                )
            )
        return self._result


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


def _early_diagnostics() -> dict[str, Any]:
    return {
        "cache_hit_available": False,
        "context_flags": {"truncation": False, "summary": False, "recall": False},
        "tools": ["Read", "Write", "Edit", "Bash", "Grep", "Glob"],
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

    def fake_build_agent(config, sandbox, listeners=None):
        captured["config"] = config
        captured["sandbox"] = sandbox
        fake_agent.attach(listeners)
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


def test_run_task_agent_with_only_tool_events_leaves_counts_empty(monkeypatch):
    fake_agent = _FakeAgent(
        _agent_result(),
        events=[_finish_event("Read", ToolCallResult(ToolStatus.SUCCESS, "ok"))],
    )

    def fake_build_agent(config, sandbox, listeners=None):
        fake_agent.attach(listeners)
        return fake_agent

    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    monkeypatch.setattr(container_runner, "build_worker_agent", fake_build_agent)

    record = container_runner.run_task(_config(), _task())

    assert record["status"] == "ok"
    assert record["diagnostics"]["tool_calls"] == {"Read": 1}


def test_run_task_maps_events_through_worker_diagnostics(monkeypatch):
    events = [
        _finish_event("Bash", ToolCallResult(ToolStatus.SUCCESS, "ok"), call_id="c1"),
        _finish_event(
            "Missing",
            ToolCallResult(ToolStatus.ERROR, "❌ 错误：未找到工具 'Missing'", None),
            call_id="c2",
        ),
    ]
    events[1] = _finish_event("Missing", ToolCallResult.for_unknown_tool("Missing"), call_id="c2")
    events.append(
        _finish_event(
            "Echo",
            ToolCallResult.for_invalid_arguments(ValueError("bad json")),
            call_id="c3",
        )
    )
    fake_agent = _FakeAgent(_agent_result(), events=events)

    def fake_build_agent(config, sandbox, listeners=None):
        fake_agent.attach(listeners)
        return fake_agent

    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    monkeypatch.setattr(container_runner, "build_worker_agent", fake_build_agent)

    record = container_runner.run_task(_config(), _task())

    diag = record["diagnostics"]
    assert diag["tool_calls"] == {"Bash": 1, "Missing": 1}
    assert diag["bash_calls"] == 1
    assert diag["unknown_tools"] == 1
    assert diag["tool_errors"] == 1


def test_worker_trace_must_be_disabled():
    with pytest.raises(ConfigError):
        container_runner.run_task(_config(trace={"enabled": True}), _task())


@pytest.mark.parametrize("field", ["problem_statement", "instance_id", "image"])
def test_task_without_required_field_fails(monkeypatch, field):
    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    task = _task()
    task.pop(field)

    record = container_runner.run_task(_config(), task)

    assert record["status"] == "error"
    assert record["error"] == f"task 缺少 {field}"
    assert record["diagnostics"] == _early_diagnostics()


def test_run_task_image_unavailable_keeps_early_diagnostics(monkeypatch):
    monkeypatch.setattr(container_runner, "DockerSandbox", _ImageUnavailableSandbox)

    record = container_runner.run_task(_config(), _task())

    assert record["status"] == "error"
    assert record["error"].startswith("image unavailable: ")
    assert "image missing" in record["error"]
    assert record["diagnostics"] == _early_diagnostics()


def test_run_task_container_start_failure_keeps_early_diagnostics(monkeypatch):
    monkeypatch.setattr(container_runner, "DockerSandbox", _StartFailedSandbox)

    record = container_runner.run_task(_config(), _task())

    assert record["status"] == "error"
    assert record["error"].startswith("container start failed: ")
    assert "start failed" in record["error"]
    assert record["diagnostics"] == _early_diagnostics()


def test_run_task_exception_keeps_early_diagnostics(monkeypatch):
    def boom(config, sandbox, listeners=None):
        raise RuntimeError("agent boom")

    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    monkeypatch.setattr(container_runner, "build_worker_agent", boom)

    record = container_runner.run_task(_config(), _task())

    assert record["status"] == "error"
    assert record["error"] == "RuntimeError: agent boom"
    assert record["diagnostics"] == _early_diagnostics()


class _StaticTool(Tool):
    def __init__(self, name: str = "Echo", response: ToolResponse | None = None):
        super().__init__(name, "返回固定响应的测试工具")
        self._response = response if response is not None else ToolResponse.success("ok")

    def run(self, parameters: dict[str, Any]) -> ToolResponse:
        return self._response

    def get_parameters(self) -> list[ToolParameter]:
        return []


def _ok_tool() -> Tool:
    return _StaticTool("Echo")


def _not_found_response_tool() -> Tool:
    return _StaticTool("Echo", ToolResponse.error(code="NOT_FOUND", message="资源不存在"))


def _error_like_success_tool() -> Tool:
    return _StaticTool("Echo", ToolResponse.success("❌ 错误：未找到工具 'Missing' 但这是正常输出"))


def _bash_tool() -> Tool:
    return _StaticTool("Bash")


class _OneToolLLM:
    model = "fake-model"

    def __init__(self, tool_name, arguments):
        self._calls = 0
        self._tool_name = tool_name
        self._arguments = arguments

    def stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        index = self._calls
        self._calls += 1
        if index % 2 == 0:
            yield from stream_chunks(
                tool_calls=[ToolCall(id="c1", name=self._tool_name, arguments=self._arguments)]
            )
        else:
            yield from stream_chunks(text="完成")


@pytest.mark.parametrize(
    ("tool_factory", "tool_name", "arguments", "expected"),
    [
        pytest.param(
            _ok_tool,
            "Echo",
            "{bad",
            {"tool_calls": {}, "bash_calls": 0, "unknown_tools": 0, "tool_errors": 0},
            id="invalid-arguments",
        ),
        pytest.param(
            _not_found_response_tool,
            "Echo",
            "{}",
            {"tool_calls": {"Echo": 1}, "bash_calls": 0, "unknown_tools": 0, "tool_errors": 1},
            id="registry-not-found-response",
        ),
        pytest.param(
            _ok_tool,
            "Missing",
            "{}",
            {"tool_calls": {"Missing": 1}, "bash_calls": 0, "unknown_tools": 1, "tool_errors": 1},
            id="unknown-tool",
        ),
        pytest.param(
            _error_like_success_tool,
            "Echo",
            "{}",
            {"tool_calls": {"Echo": 1}, "bash_calls": 0, "unknown_tools": 0, "tool_errors": 0},
            id="error-like-success-output",
        ),
        pytest.param(
            _bash_tool,
            "Bash",
            '{"command": "ls"}',
            {"tool_calls": {"Bash": 1}, "bash_calls": 1, "unknown_tools": 0, "tool_errors": 0},
            id="bash",
        ),
    ],
)
def test_run_task_counts_real_agent_events(
    monkeypatch, tool_factory, tool_name, arguments, expected
):
    llm = _OneToolLLM(tool_name, arguments)
    tool = tool_factory()
    monkeypatch.setattr(container_runner, "build_llm", lambda config: llm)
    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    monkeypatch.setattr(container_runner, "build_container_tools", lambda sandbox, names: [tool])

    record = container_runner.run_task(_config(), _task())

    assert record["status"] == "ok"
    diag = record["diagnostics"]
    assert {key: diag[key] for key in expected} == expected


def test_build_worker_agent_returns_code_agent(monkeypatch):
    monkeypatch.setattr(container_runner, "build_llm", lambda config: object())

    agent = container_runner.build_worker_agent(_config(), object())

    assert type(agent) is CodeAgent
