"""按工作区构造 agent：沙箱根、工具基准与 bash 工作目录都取该目录。"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..agent.code_agent import CodeAgent
from ..core.approval import ApprovalHandler
from ..core.config import Config
from ..core.llm import HelloAgentsLLM
from ..core.mode import AgentMode, ModeGuard
from ..fs import SandboxMode, build_policy
from ..tools.builtin import (
    BashTool,
    EditTool,
    GlobTool,
    GrepTool,
    ReadTool,
    WriteTool,
)
from ..tools.registry import ToolRegistry

SYSTEM_PROMPT = """You are a coding assistant operating in the user's local working directory. You accomplish tasks by calling tools. Follow this three-tier tool-calling hierarchy:

1. Dedicated tools (STRONGLY PREFERRED): use Read, Write, Edit, Grep, and Glob whenever possible. They are purpose-built, safer, and return structured results.
   - Read files/directories with Read.
   - Create new files with Write; modify existing files with Edit (prefer Edit over Write).
   - Search file contents with Grep; find files with Glob.
   - Always Read the relevant files before making changes; never guess code.

2. General-purpose tool - Bash (USE ONLY WHEN NECESSARY): invoke Bash solely for what the dedicated tools cannot do, such as running build/test/lint commands, installing dependencies, or inspecting the environment. Provide the full command in `command` and a short `description`. Do NOT pass file paths as a separate parameter - embed them directly in the command string.

3. Discouraged pattern (AVOID): do not reimplement dedicated-tool behavior inside Bash. Using shell commands such as `cat`/`head` to read files, `sed`/`awk` to edit, or `grep`/`find` to search is discouraged - use the dedicated Read/Edit/Grep/Glob tools instead. Bash is for execution, not for reading, searching, or editing files.

4. Asking the user - AskUser: when you need the user to choose between concrete options, or to supply a short value you cannot infer, call AskUser instead of asking in prose. Gather every open question into one call; do not ask them one by one. If a question offers options, put your recommended option first and append "(Recommended)" to its label. Do not use AskUser to confirm routine steps. If the user cancels, continue with a sensible default or explain what you need, and do not ask the same question again in this run.

Keep responses concise: state conclusions directly and include only the necessary code snippets.
"""


def build_agent(workspace: Path | str, approval_handler: Optional[ApprovalHandler] = None) -> CodeAgent:
    """在工作区根上构造一次 agent；切换工作区时整体重建。"""
    root = str(Path(workspace).resolve())
    policy = build_policy(SandboxMode.WORKSPACE_WRITE, root)
    guard = ModeGuard(
        AgentMode.BUILD,
        project_root=root,
        policy=policy,
        approval_handler=approval_handler,
    )

    registry = ToolRegistry()
    ask_tool = getattr(approval_handler, "ask_tool", None)
    if ask_tool is not None:
        registry.register_tool(ask_tool)
    for tool in (
        ReadTool(project_root=root, working_dir=root, policy=policy,
                 policy_provider=guard.sandbox_policy, access_guard=guard),
        WriteTool(project_root=root, working_dir=root, policy=policy,
                  policy_provider=guard.sandbox_policy, access_guard=guard),
        EditTool(project_root=root, working_dir=root, policy=policy,
                 policy_provider=guard.sandbox_policy, access_guard=guard),
        BashTool(project_root=root, policy=policy, policy_provider=guard.sandbox_policy),
        GrepTool(project_root=root, working_dir=root, policy=policy,
                 policy_provider=guard.sandbox_policy, access_guard=guard),
        GlobTool(project_root=root, working_dir=root, policy=policy,
                 policy_provider=guard.sandbox_policy, access_guard=guard),
    ):
        registry.register_tool(tool)

    config = Config(
        trace_enabled=True,
        devlog_enabled=False,
        todowrite_enabled=False,
        subagent_enabled=False,
    )
    return CodeAgent(
        name="CodingAgent",
        llm=HelloAgentsLLM(),
        tool_registry=registry,
        mode_guard=guard,
        system_prompt=SYSTEM_PROMPT,
        config=config,
        max_steps=25,
        max_run_tokens=0,
    )
