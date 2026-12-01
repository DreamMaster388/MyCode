"""应用输出捕获：把 stdout/stderr 的写入收进浏览器输出缓冲。

启动横幅之后终端不再产生任何运行期输出：命令、agent、工具与审批说明都只进缓冲。
服务自身的日志（uvicorn）由启动参数关掉，不经过这里。
"""
from __future__ import annotations

import io
import sys
import threading
from contextlib import contextmanager
from typing import Iterator


class OutputBuffer:
    """线程安全的输出缓冲：按块追加、按序号取增量、清空时推进 epoch。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._chunks: list[str] = []
        self._epoch = 0

    def append(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self._chunks.append(text)

    def snapshot(self) -> str:
        with self._lock:
            return "".join(self._chunks)

    @property
    def seq(self) -> int:
        """已写入的块数，作为增量游标。"""
        with self._lock:
            return len(self._chunks)

    @property
    def epoch(self) -> int:
        """清空次数；变化表示缓冲被重置，读方应重新取全量。"""
        with self._lock:
            return self._epoch

    def since(self, seq: int, epoch: int):
        """返回 (文本, 最新序号, 当前 epoch)。

        epoch 变化时返回全量文本；否则只返回 seq 之后的新块。
        """
        with self._lock:
            if epoch != self._epoch:
                return "".join(self._chunks), len(self._chunks), self._epoch
            if seq >= len(self._chunks):
                return "", len(self._chunks), self._epoch
            return "".join(self._chunks[seq:]), len(self._chunks), self._epoch

    def snapshot_with_cursor(self):
        """持锁一次取回 (全量文本, seq, epoch)，快照与游标必须来自同一临界区。"""
        with self._lock:
            return "".join(self._chunks), len(self._chunks), self._epoch

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._epoch += 1


class BufferStream(io.TextIOBase):
    """只把写入内容交给缓冲、不落到终端的标准流替身。"""

    def __init__(self, sink) -> None:
        self._sink = sink

    @property
    def encoding(self):
        return "utf-8"

    @property
    def errors(self):
        return "replace"

    def write(self, text):
        self._sink(text)
        return len(text)

    def flush(self):
        return None

    def isatty(self):
        return False

    def writable(self):
        return True


class NullStream(io.TextIOBase):
    """丢弃一切写入：用于把噪声（如工具注册提示）挡在终端之外。"""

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


@contextmanager
def suppress_output() -> Iterator[None]:
    """在 with 块内让 stdout/stderr 什么都收不到（终端与浏览器都不出现）。"""
    originals = (sys.stdout, sys.stderr)
    sys.stdout = sys.stderr = NullStream()
    try:
        yield
    finally:
        sys.stdout, sys.stderr = originals


@contextmanager
def capture_output(buffer: OutputBuffer) -> Iterator[None]:
    """在 with 块内把 stdout/stderr 接到缓冲，终端不再收到任何写入。"""
    originals = (sys.stdout, sys.stderr)
    sys.stdout = BufferStream(buffer.append)
    sys.stderr = BufferStream(buffer.append)
    try:
        yield
    finally:
        sys.stdout, sys.stderr = originals
