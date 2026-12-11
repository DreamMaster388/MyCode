"""按工作区构造 agent：沙箱根、工具基准与 bash 工作目录都取该目录。"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..agent.code_agent import CodeAgent
from ..core.approval import ApprovalHandler
from ..core.app_config import Config
from ..core.llm import HelloAgentsLLM
from ..core.llm_factory import build_llm
from ..core.security import build_security
from ..tools.builtin import (
    BashTool,
    EditTool,
    GlobTool,
    GrepTool,
    ReadTool,
    WriteTool,
)
from ..tools.registry import ToolRegistry


def build_agent(
    workspace: Path | str,
    approval_handler: Optional[ApprovalHandler] = None,
    config: Optional[Config] = None,
) -> CodeAgent:
    """在工作区根上构造一次 agent；切换工作区时整体重建。"""
    root = str(Path(workspace).resolve())
    config = config or Config(trace={"enabled": True})
    security = build_security(config, root, approval_handler)
    guard = security.mode_guard

    registry = ToolRegistry()
    ask_tool = getattr(approval_handler, "ask_tool", None)
    if ask_tool is not None and config.tools.AskUser.enabled:
        registry.register_tool(ask_tool)
    tool_factories = {
        "Read": lambda: ReadTool(
            project_root=root, working_dir=root, policy=security.file_policy,
            policy_provider=security.file_policy_provider,
            access_guard=security.file_access_guard,
        ),
        "Write": lambda: WriteTool(
            project_root=root, working_dir=root, policy=security.file_policy,
            policy_provider=security.file_policy_provider,
            access_guard=security.file_access_guard,
        ),
        "Edit": lambda: EditTool(
            project_root=root, working_dir=root, policy=security.file_policy,
            policy_provider=security.file_policy_provider,
            access_guard=security.file_access_guard,
        ),
        "Bash": lambda: BashTool(
            project_root=root, policy=security.bash_policy,
            policy_provider=security.bash_policy_provider,
            sandbox_backend=security.sandbox_backend,
        ),
        "Grep": lambda: GrepTool(
            project_root=root, working_dir=root, policy=security.file_policy,
            policy_provider=security.file_policy_provider,
            access_guard=security.file_access_guard,
        ),
        "Glob": lambda: GlobTool(
            project_root=root, working_dir=root, policy=security.file_policy,
            policy_provider=security.file_policy_provider,
            access_guard=security.file_access_guard,
        ),
    }
    for name, factory in tool_factories.items():
        if getattr(config.tools, name).enabled:
            registry.register_tool(factory())

    return CodeAgent(
        name="CodingAgent",
        llm=build_llm(config, llm_cls=HelloAgentsLLM),
        tool_registry=registry,
        mode_guard=guard,
        system_prompt=config.agent.prompt,
        config=config,
        max_steps=config.agent.max_steps,
        max_run_tokens=config.agent.max_run_tokens,
    )
