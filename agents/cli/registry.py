from typing import Optional

from .base import Command
from ..core.mode import ModeGuard
import re

class CommandRegistry:
    def __init__(self):
        self._commands: dict[str, Command] = {}

    def register(self, command: Command):
        self._commands[command.name] = command

    @staticmethod
    def is_command(text: str) -> bool:
        """文本是否会按命令处理（含未注册的命令名）。"""
        return bool(re.fullmatch(r"/\w+(?:\s.*)?", (text or "").strip()))

    def check_command(self, text: str, guard: ModeGuard) -> Optional[str]:
        """执行命令并返回可展示文本；不是命令时返回 None。

        已注册命令返回其输出（可能为空串），未注册但形如命令的文本返回提示。
        """
        pattern = re.compile(r"^/(\w+)(?:\s.*)?$")
        match = pattern.fullmatch(text.strip())
        if match:
            # 只对命令名做大小写归一, 参数(尤其是路径)保持原样。
            cmd_name = match.group(1).lower()
            if cmd_name in self._commands:
                return self._commands[cmd_name].execute_command(text, guard)
            return "未知命令"
        return None
