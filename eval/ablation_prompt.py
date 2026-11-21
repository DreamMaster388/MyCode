"""按 arm 能力生成系统提示词。

只改变工具使用与历史召回相关段落；禁网、不装依赖、不改测试、清理产物等
公共约束在所有 arm 保持一致。
"""

from __future__ import annotations

from typing import Sequence

from .ablation_config import ALLOWED_TOOLS

_FULL_INTRO = (
    "You are an autonomous coding agent fixing a real issue in a software repository. "
    "The repository is checked out at /testbed and its dependencies are already installed in a conda environment. "
    "Investigate the code with Read/Grep/Glob, then modify it with Edit/Write. "
    "Run the relevant tests with Bash to verify your fix and iterate until they pass. "
    "Make the minimal change that resolves the issue and do not break existing behavior. "
    "When finished, briefly state what you changed."
)

_BASH_ONLY_INTRO = (
    "You are an autonomous coding agent fixing a real issue in a software repository. "
    "The repository is checked out at /testbed and its dependencies are already installed in a conda environment. "
    "Use the Bash tool for everything: inspect files with shell commands, edit files with shell commands "
    "or inline Python, and run the relevant tests with Bash. No dedicated file tools are available. "
    "Make the minimal change that resolves the issue and do not break existing behavior. "
    "When finished, briefly state what you changed."
)

_RECALL = (
    "Context recall: to keep the context small, long tool outputs are middle-truncated and replaced "
    "by a marker such as `已裁剪，详情参见记忆2中偏移1500，长度5000`. The complete original output "
    "is still stored in history. When a truncation marker hides information you need, call the "
    "`Recall` tool with `id=<i>` to read the whole message, or with `id=<i>, offset=<X>, length=<Y>` "
    "to read the omitted slice."
)

_CONSTRAINTS = (
    "Environment constraints (strictly follow them):\n"
    "1. This container has NO network access. Any command that needs the network will fail.\n"
    "2. Do NOT install, upgrade, or compile dependencies (e.g. no pip/conda/apt installs, no building from source). "
    "The environment is already prepared; work with what is installed.\n"
    "3. Do NOT look for upstream fixes, patches, release notes, or issue discussions.\n"
    "4. If a step would require network access or installing dependencies, simply skip that step. "
    "Keep analyzing based on the repository code alone, apply the minimal fix, and make sure existing behavior is not broken.\n\n"
    "Patch hygiene (strictly follow them):\n"
    "5. Do NOT modify unit tests or any test file (e.g. tests/, test_*.py, conftest.py). "
    "The grading harness resets test files, so edits there are discarded. Read and run them, but never add, edit, or delete them.\n"
    "6. Do NOT modify documentation, docstrings, comments, README, CHANGES or other docs. "
    "Only change the code that is required for the fix.\n"
    "7. Before finishing, delete every binary file, build artifact, cache, downloaded archive and temporary/scratch file you created "
    "(e.g. __pycache__, *.pyc, build/, dist/, *.egg-info, downloads/, tmp/). "
    "The final diff must contain code changes only."
)


def build_system_prompt(tools: Sequence[str], recall_enabled: bool) -> str:
    """生成一个 arm 的系统提示词。"""
    available = tuple(tools)
    if not available:
        raise ValueError("tools must not be empty")

    if set(available) == set(ALLOWED_TOOLS):
        intro = _FULL_INTRO
    elif set(available) == {"Bash"}:
        intro = _BASH_ONLY_INTRO
    else:
        names = ", ".join(available)
        intro = (
            "You are an autonomous coding agent fixing a real issue in a software repository. "
            "The repository is checked out at /testbed and its dependencies are already installed in a conda environment. "
            f"Available tools: {names}. Use them to investigate and modify the repository. "
        )
        if "Bash" in available:
            intro += (
                "Use Bash only for capabilities that the available dedicated tools do not provide. "
                "Run the relevant tests with Bash to verify your fix and iterate until they pass. "
            )
        else:
            intro += (
                "Use only the available tools; no other tool is available. "
                "Verify your fix with the available tools where possible. "
            )
        intro += (
            "Make the minimal change that resolves the issue and do not break existing behavior. "
            "When finished, briefly state what you changed."
        )

    parts = [intro]
    if recall_enabled:
        parts.append(_RECALL)
    parts.append(_CONSTRAINTS)
    return "\n\n".join(parts)


__all__ = ["build_system_prompt"]
