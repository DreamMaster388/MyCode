"""把场景装配到当前实现上：创建夹具、启动假模型、运行 agent 子进程。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .errors import BaselineError
from .fake_model import FakeModelServer
from .normalize import normalize_requests
from .scenario import Scenario, TOOL_NAMES

REPO_ROOT = Path(__file__).resolve().parent.parent
AGENT_TIMEOUT_SECONDS = 60


def execute_scenario(scenario: Scenario) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="mycode-baseline-") as temp:
        temp_dir = Path(temp)
        root = temp_dir / "scenario"
        workspace = root / "workspace"
        workspace.mkdir(parents=True)

        _materialize(scenario, root)
        config_path = temp_dir / "agent.json"

        server = FakeModelServer(scenario.llm.responses)
        base_url = server.start()
        try:
            config = _build_agent_payload(scenario, root, workspace, base_url)
            config_path.write_text(
                json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            completed = subprocess.run(
                [sys.executable, "-m", "baseline._agent", str(config_path)],
                cwd=str(REPO_ROOT),
                env=_child_env(),
                capture_output=True,
                text=True,
                timeout=AGENT_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            server.stop()
            raise BaselineError(
                f"agent 子进程超过 {AGENT_TIMEOUT_SECONDS}s 未结束"
            ) from exc
        except Exception:
            server.stop()
            raise
        server.stop()

        if completed.returncode != 0:
            detail = "\n".join(
                part
                for part in (
                    completed.stdout.strip(),
                    completed.stderr.strip(),
                )
                if part
            )
            raise BaselineError(
                f"agent 子进程退出码 {completed.returncode}:\n{detail[-4000:]}"
            )

        requests = normalize_requests(
            server.requests,
            root=os.path.realpath(root),
            workspace=os.path.realpath(workspace),
        )
        return {"requests": requests}


def _materialize(scenario: Scenario, root: Path) -> None:
    for relative, content in scenario.files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    for relative, link_target in scenario.links.items():
        link_path = root / relative
        link_path.parent.mkdir(parents=True, exist_ok=True)
        target = root / link_target
        relative_target = os.path.relpath(target, start=link_path.parent)
        link_path.symlink_to(relative_target, target_is_directory=target.is_dir())


def _build_agent_payload(
    scenario: Scenario,
    root: Path,
    workspace: Path,
    base_url: str,
) -> dict[str, Any]:
    config: dict[str, Any] = {
        "llm": {
            "model": scenario.llm.model,
            "base_url": base_url,
            "temperature": scenario.llm.temperature,
            "max_tokens": scenario.llm.max_tokens,
            "timeout": 20,
            "retry": {
                "max_retries": 0,
                "base_delay": 0.0,
                "max_delay": 0.0,
                "backoff_factor": 1.0,
                "jitter": False,
            },
        },
        "agent": {
            "max_steps": scenario.agent.max_steps,
            "max_run_tokens": scenario.agent.max_run_tokens,
        },
        "tools": {
            name: {"enabled": name in scenario.tools} for name in TOOL_NAMES
        },
        "context": {
            "window": scenario.context.window,
            "compression_threshold": scenario.context.compression_threshold,
            "truncation": scenario.context.truncation.model_dump(),
            "summary": scenario.context.summary.model_dump(),
            "recall": scenario.context.recall.model_dump(),
        },
        "security": {
            "mode": scenario.security.mode,
            "path_guard": {"enabled": scenario.security.path_guard},
            "kernel_sandbox": {"enabled": False},
        },
        "trace": {"enabled": False},
    }
    if scenario.agent.prompt is not None:
        config["agent"]["prompt"] = scenario.agent.prompt

    return {
        "config": config,
        "task": scenario.task,
        "workspace": os.path.realpath(workspace),
        "read_grants": [
            os.path.realpath(root / path) for path in scenario.security.read_grants
        ],
        "write_grants": [
            os.path.realpath(root / path) for path in scenario.security.write_grants
        ],
        "approvals": list(scenario.security.approvals),
    }


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        str(REPO_ROOT) if not pythonpath else f"{REPO_ROOT}{os.pathsep}{pythonpath}"
    )
    env["LLM_API_KEY"] = "baseline-key"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env["TZ"] = "UTC"
    env["LC_ALL"] = "C.UTF-8"
    env["LANG"] = "C.UTF-8"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"
    return env


__all__ = ["execute_scenario"]
