from typing import Any

from ..base import Tool, ToolParameter
from ..errors import ToolErrorCode
from ..response import ToolResponse
from .fs_paths import PathTool


class GlobTool(Tool, PathTool):
    def __init__(
        self,
        project_root: str = ".",
        working_dir: str | None = None,
        policy_provider=None,
        approval=None,
    ):
        super().__init__(
            name="Glob",
            description="Search for files matching a pattern in the working directory and return the names of the files found.",  # noqa: E501
        )
        self._init_paths(project_root, working_dir, policy_provider, approval)

    def get_parameters(self) -> list[ToolParameter]:
        return [
            ToolParameter(
                name="pattern",
                description="Glob pattern to match (e.g. '**/*.py'). This is NOT a regex; use the grep tool for regex searches.",  # noqa: E501
                type="string",
                required=True,
            ),
            ToolParameter(
                name="path",
                description="The starting directory to search in (relative to project root). Defaults to the current directory.",  # noqa: E501
                type="string",
                required=False,
            ),
        ]

    def run(self, parameters: dict[str, Any]) -> ToolResponse:
        pattern = parameters.get("pattern")

        if not pattern:
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM, message="Missing required parameters: 'pattern'."
            )

        target_path = parameters.get("path") or "."
        target_full = self._resolve(target_path)
        err = self._check_access("read", target_full)
        if err:
            return err

        import os
        import subprocess

        cmd = [
            "rg",  # 优先使用 rg，若没有则回退到 find
            "--files",  # 只列出文件名
            "--glob",
            pattern,  # 重要！防止 pattern 以 "-" 开头被误认为参数
            "--sort",
            "path",
        ]

        # 设置目标路径
        cmd.append(target_path)

        try:
            result = subprocess.run(
                cmd,
                check=True,
                capture_output=True,
                text=True,
                timeout=30,  # 必须设置超时，防止搜索大型 node_modules 卡死
                env=os.environ,  # 继承环境变量以便找到 rg 二进制
                cwd=str(self.working_dir),  # 相对路径按 working_dir 解析
            )
            # ripgrep 退出码：0=有匹配，1=无匹配，>1=错误
            if result.returncode == 0:
                return ToolResponse.success(text=result.stdout)
            elif result.returncode == 1:
                return ToolResponse.success(text="")  # 无匹配返回空字符串
            else:
                return ToolResponse.error(
                    code=ToolErrorCode.EXECUTION_ERROR,
                    message=f"Command failed with exit code {result.returncode}: {result.stderr}",
                )
        except subprocess.CalledProcessError as e:
            return ToolResponse.error(
                code=ToolErrorCode.EXECUTION_ERROR,
                message=f"Command failed with exit code {e.returncode}: {e.stderr}",
            )
