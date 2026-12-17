"""两条入口的运行基线：web 起服务、worker 跑通单实例。

这两条冒烟只依赖入口的稳定契约，不引用安全模型内部类型，因此删除/重建
安全模型时不需要重写；批次 1 与批次 2 结束时都要继续通过。
"""
from types import SimpleNamespace

from fastapi.testclient import TestClient

from agents.core.app_config import Config
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession
from eval import container_runner


def test_web_entry_serves_index(tmp_path):
    startup = tmp_path / "startup"
    startup.mkdir()
    session = WebSession(startup, BindConfig())

    response = TestClient(create_app(session)).get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "工作区" in response.text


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
        self._session_metadata = {}
        self.diagnostics = {
            "tool_calls": {},
            "bash_calls": 0,
            "test_runs": 0,
            "unknown_tools": 0,
            "tool_errors": 0,
            "edited_files": set(),
        }

    def run(self, text):
        return "done"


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
