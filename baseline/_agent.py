"""基线子进程：按当前实现装配 agent 并运行一个场景任务。"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

from agents.agent.code_agent import CodeAgent
from agents.context.factory import build_context_builder
from agents.context.history import HistoryManager
from agents.core.app_config import Config
from agents.core.llm_factory import build_llm
from agents.observability.trace_logger import TraceLogger
from agents.observability.trace_recorder import TraceRecorder
from agents.security import AccessPolicy, SecurityState
from agents.tools.builtin import (
    BashTool,
    EditTool,
    GlobTool,
    GrepTool,
    ReadTool,
    WriteTool,
)
from agents.tools.builtin.recall_tool import RecallTool
from agents.tools.registry import ToolRegistry
from agents.tools.runtime import ToolRuntime


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("用法: python -m baseline._agent <agent.json>", file=sys.stderr)
        return 2
    payload = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    config = Config.model_validate(payload["config"])
    workspace = str(payload["workspace"])

    state = SecurityState(config.security.mode)
    for path in payload.get("read_grants", []):
        state.add_read_grant(path)
    for path in payload.get("write_grants", []):
        state.add_write_grant(path)

    decisions = list(payload.get("approvals", []))
    approval: Callable[[str, str, str], bool] | None = None
    if config.security.path_guard.enabled:

        def approval(kind: str, path: str, tool_name: str) -> bool:
            if not decisions:
                return False
            return decisions.pop(0) == "allow"

    policy_provider = None
    if config.security.path_guard.enabled:

        def policy_provider():
            return state.policy(workspace)

    def allow_all() -> AccessPolicy:
        return AccessPolicy(
            workspace=workspace,
            read_all=True,
            write_roots=("/",),
            write_allowed=True,
            approval_allowed=False,
        )

    file_policy_provider = policy_provider if config.security.path_guard.enabled else allow_all
    file_approval = approval if config.security.path_guard.enabled else None

    def tool_for(name: str):
        common = {
            "project_root": workspace,
            "working_dir": workspace,
            "policy_provider": file_policy_provider,
            "approval": file_approval,
        }
        if name == "Read":
            return ReadTool(**common)
        if name == "Write":
            return WriteTool(**common)
        if name == "Edit":
            return EditTool(**common)
        if name == "Grep":
            return GrepTool(**common)
        if name == "Glob":
            return GlobTool(**common)
        if name == "Bash":
            return BashTool(
                project_root=workspace,
                working_dir=workspace,
                policy_provider=policy_provider,
                kernel_sandbox=False,
            )
        raise ValueError(f"未知工具: {name}")

    registry = ToolRegistry()
    for name in ("Read", "Write", "Edit", "Bash", "Grep", "Glob"):
        if getattr(config.tools, name).enabled:
            registry.register_tool(tool_for(name))

    history = HistoryManager()
    if config.context.recall.enabled:
        registry.register_tool(RecallTool(history))

    llm = build_llm(config)
    context_builder = build_context_builder(config, history, llm)

    trace_logger = None
    if config.trace.enabled:
        trace_logger = TraceLogger(
            output_dir=config.trace.dir,
            sanitize=config.trace.sanitize,
            html_include_raw_response=config.trace.html_include_raw_response,
        )
        trace_logger.log_event(
            "session_start",
            {
                "agent_name": "BaselineAgent",
                "agent_type": CodeAgent.__name__,
                "config": config.model_dump(),
            },
        )

    agent = CodeAgent(
        name="BaselineAgent",
        llm=llm,
        system_prompt=config.agent.prompt,
        context_builder=context_builder,
        tool_runtime=ToolRuntime(registry),
        listeners=[TraceRecorder(trace_logger)] if trace_logger else None,
        max_steps=config.agent.max_steps,
        max_run_tokens=config.agent.max_run_tokens,
    )
    agent.run(payload["task"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
