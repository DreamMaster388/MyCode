"""输入框命令识别。

当前没有内置命令；保留识别与未知命令提示，避免 `/xxx` 被当成对话发给模型。
"""
from __future__ import annotations

import re
from typing import Optional


class CommandRegistry:
    @staticmethod
    def is_command(text: str) -> bool:
        """文本是否会按命令处理（含未注册的命令名）。"""
        return bool(re.fullmatch(r"/\w+(?:\s.*)?", (text or "").strip()))

    def check_command(self, text: str, guard=None) -> Optional[str]:
        """已注册命令执行并返回文本；当前没有命令，形如命令的文本一律提示未知。"""
        if self.is_command(text):
            return "未知命令"
        return None
