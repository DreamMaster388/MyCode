"""按工作区构造 agent：工具基准与 Bash 工作目录都取该目录。"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..agent.code_agent import CodeAgent
from ..core.app_config import Config
from ..core.llm import HelloAgentsLLM
from ..core.llm_factory import build_llm
from ..security import AccessPolicy
from ..tools.builtin import (
    BashTool,
    EditTool,
    GlobTool,
    GrepTool,
    ReadTool,
    WriteTool,
)
from .context import AgentContext
from ..tools.registry import ToolRegistry


def build_agent(
    workspace: Path | str,
    context: Optional[AgentContext] = None,
    config: Optional[Config] = None,
) -> CodeAgent:
    """在工作区根上构造一次 agent；切换工作区时整体重建。"""
    root = str(Path(workspace).resolve())
    config = config or Config(trace={"enabled": True})
    ask_tool = context.ask_tool if context is not None else None
    security = context.security if context is not None else None
    approval = context.approval if context is not None else None
    policy_provider = (
        (lambda: security.policy(root)) if security is not None else None
    )
    allow_all = lambda: AccessPolicy(
        workspace=root,
        read_all=True,
        write_roots=("/",),
        write_allowed=True,
        approval_allowed=False,
    )
    file_policy_provider = (
        policy_provider if config.security.path_guard.enabled else allow_all
    )
    file_approval = approval if config.security.path_guard.enabled else None

    registry = ToolRegistry()
    if ask_tool is not None and config.tools.AskUser.enabled:
        registry.register_tool(ask_tool)
    tool_factories = {
        "Read": lambda: ReadTool(project_root=root, working_dir=root,
                                 policy_provider=file_policy_provider, approval=file_approval),
        "Write": lambda: WriteTool(project_root=root, working_dir=root,
                                   policy_provider=file_policy_provider, approval=file_approval),
        "Edit": lambda: EditTool(project_root=root, working_dir=root,
                                 policy_provider=file_policy_provider, approval=file_approval),
        "Bash": lambda: BashTool(
            project_root=root,
            policy_provider=policy_provider,
            sandbox_backend=config.security.kernel_sandbox.backend,
            kernel_sandbox=config.security.kernel_sandbox.enabled,
        ),
        "Grep": lambda: GrepTool(project_root=root, working_dir=root,
                                 policy_provider=file_policy_provider, approval=file_approval),
        "Glob": lambda: GlobTool(project_root=root, working_dir=root,
                                 policy_provider=file_policy_provider, approval=file_approval),
    }
    for name, factory in tool_factories.items():
        if getattr(config.tools, name).enabled:
            registry.register_tool(factory())

    return CodeAgent(
        name="CodingAgent",
        llm=build_llm(config, llm_cls=HelloAgentsLLM),
        tool_registry=registry,
        system_prompt=config.agent.prompt,
        config=config,
        max_steps=config.agent.max_steps,
        max_run_tokens=config.agent.max_run_tokens,
    )
