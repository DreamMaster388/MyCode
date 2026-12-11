"""worker 单实例执行：在容器内运行 Agent，产出补丁与诊断。

不加载数据集、不读写本地实验记录、不判分、不办汇总；平台负责这些编排。
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

load_dotenv()

from agents.agent.code_agent import CodeAgent
from agents.core.app_config import Config, ConfigError
from agents.core.llm_factory import build_llm
from agents.core.security import build_security
from agents.tools.registry import ToolRegistry

from .container_tools import CONTAINER_TOOL_NAMES, build_container_tools
from .docker_sandbox import CONTAINER_WORKDIR, DockerSandbox
from .swebench_io import eval_activation_prefix
from .usage_summary import empty_context_usage

_TEST_CMD_RE = re.compile(r"\b(pytest|unittest|tox|nose|py\.test)\b|manage\.py\s+test")

# 计价单价（元/百万 token，写死，不做配置化）：未命中输入 2、缓存命中 0.04、输出 8。
PRICE_INPUT_MISS_PER_M = 2.0
PRICE_CACHE_HIT_PER_M = 0.04
PRICE_OUTPUT_PER_M = 8.0


def estimate_cost(input_tokens: int, output_tokens: int, cached_tokens: int) -> float:
    """总 token 费用（元）：输入含缓存命中部分，未命中 = max(0, 输入 - 缓存)。"""
    missed = max(0, (input_tokens or 0) - (cached_tokens or 0))
    cost = (
        missed * PRICE_INPUT_MISS_PER_M
        + (cached_tokens or 0) * PRICE_CACHE_HIT_PER_M
        + (output_tokens or 0) * PRICE_OUTPUT_PER_M
    )
    return cost / 1_000_000


class InstrumentedCodeAgent(CodeAgent):
    """记录工具调用/错误/是否跑测试等诊断，供 agent 性能分析。"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.diagnostics: Dict[str, Any] = {
            "tool_calls": {},
            "bash_calls": 0,
            "test_runs": 0,
            "unknown_tools": 0,
            "tool_errors": 0,
            "edited_files": set(),
        }

    def _execute_tool_call(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        diag = self.diagnostics
        key = (tool_name or "").strip()
        diag["tool_calls"][key] = diag["tool_calls"].get(key, 0) + 1

        if key.lower() == "bash":
            diag["bash_calls"] += 1
            command = (arguments or {}).get("command", "") or ""
            if _TEST_CMD_RE.search(command):
                diag["test_runs"] += 1
        if key.lower() in ("edit", "write"):
            path = (arguments or {}).get("path")
            if path:
                diag["edited_files"].add(path)

        result = super()._execute_tool_call(tool_name, arguments)
        if "未找到工具" in result:
            diag["unknown_tools"] += 1
        if result.startswith("❌"):
            diag["tool_errors"] += 1
        return result


def _enabled_container_tools(config: Config) -> List[str]:
    names = [
        name for name in CONTAINER_TOOL_NAMES
        if getattr(config.tools, name).enabled
    ]
    if not names:
        raise ConfigError("worker 配置至少启用一个工具")
    return names


def build_worker_agent(config: Config, sandbox: DockerSandbox) -> InstrumentedCodeAgent:
    """按一份固定配置构造单实例 worker 的 agent；不读本地 trace。"""
    if config.trace.enabled:
        raise ConfigError("worker 配置必须关闭 trace")
    registry = ToolRegistry()
    for tool in build_container_tools(sandbox, _enabled_container_tools(config)):
        registry.register_tool(tool)
    security = build_security(config, CONTAINER_WORKDIR)
    return InstrumentedCodeAgent(
        name="WorkerAgent",
        llm=build_llm(config),
        tool_registry=registry,
        mode_guard=security.mode_guard,
        system_prompt=config.agent.prompt,
        config=config,
        max_steps=config.agent.max_steps,
        max_run_tokens=config.agent.max_run_tokens,
    )


def test_exclude_paths(instance: Dict) -> List[str]:
    """收集不应进入补丁的测试路径：test_patch / test_files / /dev/null 除外。"""
    paths = set()

    def _add(raw: str) -> None:
        p = (raw or "").strip()
        if p.startswith(("a/", "b/")):
            p = p[2:]
        if p and p != "/dev/null":
            paths.add(p)

    for line in (instance.get("test_patch") or "").splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            for token in parts[2:4]:
                _add(token)
        elif line.startswith(("+++ ", "--- ")):
            _add(line[4:])

    test_files = instance.get("test_files") or []
    if isinstance(test_files, str):
        test_files = [test_files]
    for item in test_files:
        _add(str(item))

    return sorted(paths)


def _worker_context_flags(config: Config) -> Dict[str, bool]:
    return {
        "truncation": config.context.truncation.enabled,
        "summary": config.context.summary.enabled,
        "recall": config.context.recall.enabled,
    }


def _worker_base_record(task: Dict[str, Any], config: Config) -> Dict[str, Any]:
    return {
        "instance_id": task.get("instance_id", ""),
        "image": task.get("image", ""),
        "model_name_or_path": config.llm.model,
        "status": "error",
        "model_patch": "",
        "patch_bytes": 0,
        "steps": 0,
        "tokens": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_tokens": 0,
        "llm_requests": 0,
        "total_cost": 0.0,
        "duration_seconds": 0.0,
        "final_text": "",
        "error": "",
        "context_usage": empty_context_usage(),
        "diagnostics": {
            "path_guard": config.security.path_guard.enabled,
            "cache_hit_available": False,
            "context_flags": _worker_context_flags(config),
            "tools": _enabled_container_tools(config),
            "path_guard_denials": 0,
        },
    }


def run_task(config: Config, task: Dict[str, Any]) -> Dict[str, Any]:
    """执行一条完整实例任务，返回单实例结果；不读写本地实验记录。"""
    if config.trace.enabled:
        raise ConfigError("worker 配置必须关闭 trace")
    base = _worker_base_record(task, config)
    problem = task.get("problem_statement")
    if not problem:
        base["error"] = "task 缺少 problem_statement"
        return base
    if not task.get("instance_id"):
        base["error"] = "task 缺少 instance_id"
        return base
    if not task.get("image"):
        base["error"] = "task 缺少 image"
        return base

    sandbox: Optional[DockerSandbox] = None
    try:
        sandbox = DockerSandbox(
            image=task["image"],
            instance_id=task["instance_id"],
            activation=eval_activation_prefix(task),
            network=config.worker.container.network,
            path_guard=config.security.path_guard.enabled,
        )
        ensure = sandbox.ensure_image(pull_timeout=config.worker.container.pull_timeout)
        if not ensure.ok:
            base["error"] = f"image unavailable: {(ensure.err or ensure.out).strip()[:500]}"
            return base

        started = sandbox.start()
        if not started.ok:
            base["error"] = f"container start failed: {(started.err or started.out).strip()[:500]}"
            return base

        t0 = time.time()
        agent = build_worker_agent(config, sandbox)
        final_text = agent.run(problem)
        patch_res = sandbox.model_patch(exclude_paths=test_exclude_paths(task))
        patch = patch_res.out if patch_res.ok else ""
        if not patch_res.ok:
            base["error"] = f"patch extraction failed: {(patch_res.err or patch_res.out).strip()[:500]}"

        meta = agent._session_metadata
        diag = dict(agent.diagnostics)
        diag["edited_files"] = sorted(diag["edited_files"])
        diag["path_guard"] = config.security.path_guard.enabled
        diag["context_flags"] = _worker_context_flags(config)
        diag["tools"] = _enabled_container_tools(config)
        diag["path_guard_denials"] = int(getattr(sandbox, "path_guard_denials", 0) or 0)
        diag["cache_hit_available"] = bool(meta.get("cache_hit_available", False))
        input_tokens = int(meta.get("input_tokens", 0) or 0)
        output_tokens = int(meta.get("output_tokens", 0) or 0)
        cached_tokens = int(meta.get("cached_tokens", 0) or 0)
        base.update(
            {
                "status": "ok",
                "model_patch": patch,
                "patch_bytes": len(patch.encode("utf-8")),
                "steps": meta.get("total_steps", 0),
                "tokens": meta.get("total_tokens", 0),
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cached_tokens": cached_tokens,
                "context_usage": meta.get("context_usage") or empty_context_usage(),
                "llm_requests": int(meta.get("total_steps", 0) or 0),
                "total_cost": round(estimate_cost(input_tokens, output_tokens, cached_tokens), 6),
                "duration_seconds": round(time.time() - t0, 3),
                "final_text": (final_text or "")[:2000],
                "diagnostics": diag,
            }
        )
    except Exception as exc:  # noqa: BLE001 - 单任务失败返回记录
        base["error"] = f"{type(exc).__name__}: {exc}"
        if sandbox is not None:
            base["diagnostics"]["path_guard_denials"] = int(
                getattr(sandbox, "path_guard_denials", 0) or 0
            )
    finally:
        if sandbox is not None:
            sandbox.stop()
    return base


__all__ = [
    "InstrumentedCodeAgent",
    "build_worker_agent",
    "estimate_cost",
    "run_task",
    "test_exclude_paths",
]
