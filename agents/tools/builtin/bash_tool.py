import os
from pathlib import Path
from typing import Dict, Any, List, Optional, TYPE_CHECKING

from ..base import Tool, ToolParameter
from ..response import ToolResponse
from ..errors import ToolErrorCode
from ...security import AccessPolicy
from ...sandbox import SandboxProvider, SandboxRoots, SandboxUnavailableError

if TYPE_CHECKING:
    from ..registry import ToolRegistry


class BashTool(Tool):
    def __init__(self,
                 registry: Optional['ToolRegistry'] = None,
                 project_root: str = ".",
                 working_dir: Optional[str] = None,
                 policy_provider=None,
                 sandbox_backend: str = "auto",
                 kernel_sandbox: bool = True):
        super().__init__(name="Bash",
                         description="Execute a shell command in the project's " \
                         "working directory and return its output. Use this to run build/test/lint commands, " \
                         "install dependencies, inspect the environment, and automate any task operable from the terminal.")
        self.registry = registry
        self.workdir = str(Path(working_dir or project_root).resolve())
        self._policy_provider = policy_provider
        self._sandbox_backend = sandbox_backend
        self._kernel_sandbox = kernel_sandbox

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(name="command",
                          description="The full Shell command to execute. It's recommended to use && to chain dependent commands and | to build pipelines.",
                          type="string",
                          required=True),
            ToolParameter(name="description",
                            description="A brief description of what the command does.",
                            type="string",
                            required=False),
            ToolParameter(name="timeout",
                        description="The maximum time (in seconds) to wait for the command to complete.",
                        type="integer",
                        required=False)
        ]

    def _current_policy(self) -> AccessPolicy:
        if self._policy_provider is not None:
            try:
                return self._policy_provider()
            except Exception:
                pass
        return AccessPolicy(workspace=self.workdir)

    @staticmethod
    def _sandbox_roots(policy: AccessPolicy) -> SandboxRoots:
        write_roots: tuple[str, ...] = ()
        if policy.write_allowed:
            write_roots = (policy.workspace, *policy.write_roots)
        return SandboxRoots(
            read_roots=(policy.workspace, *policy.read_roots),
            write_roots=write_roots,
            read_all=policy.read_all,
        )

    def run(self, parameters: Dict[str, Any]) -> ToolResponse:
        command = parameters.get("command")
        if not command:
            return ToolResponse.error(code=ToolErrorCode.INVALID_PARAM,
                                        message="Missing required parameter: 'command'.")

        import subprocess

        argv = ["bash", "-c", command]
        env = dict(os.environ)
        confined = None
        if self._kernel_sandbox:
            policy = self._current_policy()
            try:
                confined = SandboxProvider(backend=self._sandbox_backend).wrap(
                    argv, self._sandbox_roots(policy)
                )
            except SandboxUnavailableError as exc:
                # fail-closed: 没有内核围栏就不执行, 绝不退回无围栏执行。
                return ToolResponse.error(
                    code=ToolErrorCode.PERMISSION_DENIED,
                    message=f"沙箱不可用, 已拒绝执行 bash(fail-closed): {exc}")
            argv = list(confined.argv)
            env.update(confined.env_overrides)

        try:
            result = subprocess.run(
                argv, shell=False, close_fds=True, cwd=self.workdir,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=parameters.get("timeout", 30), env=env,
            )
        except subprocess.TimeoutExpired:
            return ToolResponse.error(
                code=ToolErrorCode.TIMEOUT,
                message=f"Command timed out after {parameters.get('timeout', 30)}s.")
        except OSError as exc:
            return ToolResponse.error(
                code=ToolErrorCode.EXECUTION_ERROR,
                message=f"Command failed to start: {exc}")

        if result.returncode == 0:
            return ToolResponse.success(text=result.stdout)

        if confined is not None and confined.looks_like_denial(
            result.returncode, result.stderr
        ):
            return ToolResponse.error(
                code=ToolErrorCode.PERMISSION_DENIED,
                message=(
                    "[sandbox: file access denied] "
                    "这是一次策略拒绝, 不是命令本身的问题; 不要换写法绕过。\n"
                    f"{result.stderr.strip()}"
                ))
        return ToolResponse.error(
            code=ToolErrorCode.EXECUTION_ERROR,
            message=f"Command failed with exit code {result.returncode}: {result.stderr}")
