"""worker 单实例运行基线。"""

from types import SimpleNamespace

from agents.agent.run import RunResult, RunStatus, RunUsage
from agents.core.app_config import Config
from agents.core.streaming import StreamEvent, StreamEventType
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


class _FakeAgent:
    def __init__(self):
        result = RunResult(
            final_text="done",
            status=RunStatus.SUCCESS,
            steps=0,
            duration_seconds=0.0,
            usage=RunUsage(),
            context_usage={"categories": {}, "tools": {}, "summary_calls": 0},
        )
        self._events = [
            StreamEvent.create(StreamEventType.AGENT_FINISH, "WorkerAgent", result=result)
        ]

    def stream_run(self, text, **kwargs):
        yield from self._events


def test_worker_entry_runs_single_instance(monkeypatch):
    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    monkeypatch.setattr(
        container_runner, "build_worker_agent", lambda config, sandbox: _FakeAgent()
    )
    config = Config(trace={"enabled": False})
    task = {
        "instance_id": "demo__1",
        "image": "demo:latest",
        "problem_statement": "fix it",
        "eval_script": "cd /testbed\n",
        "test_patch": "",
        "test_files": [],
    }

    record = container_runner.run_task(config, task)

    assert record["status"] == "ok"
    assert record["instance_id"] == "demo__1"
    assert record["model_patch"] == "diff --git a/x b/x\n"
    assert record["error"] == ""
