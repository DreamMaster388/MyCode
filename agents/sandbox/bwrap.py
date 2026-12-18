"""bubblewrap 后端(可选, 降级方案)。

bwrap 隔离更强(挂载命名空间 + PID 命名空间), 但依赖非特权 user namespace。
在禁用 userns 的环境(如 AppArmor 的 apparmor_restrict_unprivileged_userns=1)
里探测会失败。

**读围栏说明**: bwrap 仍 `--ro-bind / /` 挂载整盘, 只能提供写围栏,
**不能限制读范围**; 只有 Landlock 后端会按 read_roots 收窄读范围。
provider 降级到本后端时, 读限制不可用。
对 trusted(read_all) 而言, 这种"全盘只读 + 写根 bind"的组合正好符合
"读全盘、写仍限项目/批准目录"的语义。
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Sequence

from .base import ConfinedCommand, SandboxRoots, SandboxUnavailableError, write_roots_for

_available_cache: bool | None = None


class BwrapBackend:
    """bubblewrap 后端。"""

    name = "bwrap"

    def available(self) -> bool:
        global _available_cache
        if _available_cache is None:
            _available_cache = self._probe()
        return _available_cache

    def _probe(self) -> bool:
        if shutil.which("bwrap") is None:
            return False
        probe = [
            "bwrap",
            "--ro-bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--unshare-pid",
            "--die-with-parent",
            "--",
            "/bin/true",
        ]
        try:
            result = subprocess.run(
                probe,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return result.returncode == 0

    def confine(self, argv: Sequence[str], roots: SandboxRoots) -> ConfinedCommand:
        if not self.available():
            raise SandboxUnavailableError(
                "bwrap 不可用(缺少 bwrap 或 user namespace 被禁用), 已按 fail-closed 拒绝执行。"
            )
        # --ro-bind / / 始终提供全盘只读; 读围栏由 Landlock 负责。
        # 写范围只由下面的 write_roots_for bind 决定; 没有写根即只读。
        wrapped = [
            "bwrap",
            "--ro-bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--unshare-pid",
            "--die-with-parent",
        ]
        writes = write_roots_for(roots)
        if writes:
            wrapped += ["--tmpfs", "/tmp"]
            for root in writes:
                if root == "/tmp":
                    continue
                wrapped += ["--bind", root, root]
        wrapped += ["--", *[str(arg) for arg in argv]]
        return ConfinedCommand(
            argv=tuple(wrapped),
            backend=self.name,
            env_overrides={"LC_ALL": "C"},
        )
