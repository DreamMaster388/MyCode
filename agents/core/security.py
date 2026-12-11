"""安全组件工厂：按配置分别装配路径校验层与内核沙箱层。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from ..fs import SandboxMode, SandboxPolicy, build_policy
from .app_config import Config
from .approval import ApprovalHandler
from .mode import AgentMode, ModeGuard


@dataclass(frozen=True)
class SecurityComponents:
    mode_guard: ModeGuard
    file_policy: SandboxPolicy
    file_policy_provider: Optional[Callable[[], SandboxPolicy]]
    file_access_guard: Optional[ModeGuard]
    bash_policy: SandboxPolicy
    bash_policy_provider: Optional[Callable[[], SandboxPolicy]]
    sandbox_backend: str


def build_security(
    config: Config,
    project_root: str,
    approval_handler: Optional[ApprovalHandler] = None,
) -> SecurityComponents:
    """路径校验与内核沙箱各自按开关装配；关闭即不接对应层。"""
    mode = AgentMode(config.security.mode)
    guard = ModeGuard(
        mode,
        project_root=project_root,
        approval_handler=approval_handler,
    )

    if config.security.path_guard.enabled:
        file_policy = guard.policy
        file_policy_provider = guard.sandbox_policy
        file_access_guard = guard
    else:
        file_policy = build_policy(SandboxMode.DANGER_FULL_ACCESS, project_root)
        file_policy_provider = None
        file_access_guard = None

    if config.security.kernel_sandbox.enabled:
        bash_policy = guard.policy
        bash_policy_provider = guard.sandbox_policy
    else:
        bash_policy = build_policy(SandboxMode.DANGER_FULL_ACCESS, project_root)
        bash_policy_provider = None

    return SecurityComponents(
        mode_guard=guard,
        file_policy=file_policy,
        file_policy_provider=file_policy_provider,
        file_access_guard=file_access_guard,
        bash_policy=bash_policy,
        bash_policy_provider=bash_policy_provider,
        sandbox_backend=config.security.kernel_sandbox.backend,
    )


__all__ = ["SecurityComponents", "build_security"]
