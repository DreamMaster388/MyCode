"""进程级静默：启动横幅之后丢弃 stdout/stderr 的所有写入。"""
from __future__ import annotations

import io
import sys


class NullStream(io.TextIOBase):
    """丢弃一切写入的标准流替身。"""

    encoding = "utf-8"
    errors = "replace"

    def write(self, text):
        return len(text)

    def flush(self):
        return None

    def isatty(self):
        return False

    def writable(self):
        return True


def silence_process_output() -> None:
    """把进程的 stdout/stderr 换成丢弃流，且不再恢复。

    调用方必须在启动横幅打印完毕、flush 之后调用；此后任何 print 都不会
    到达终端。
    """
    sys.stdout = sys.stderr = NullStream()


def output_is_silenced() -> bool:
    return isinstance(sys.stdout, NullStream) and isinstance(sys.stderr, NullStream)
