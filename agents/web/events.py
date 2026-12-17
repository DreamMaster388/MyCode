"""页面事件日志：有序事件、稳定 id 与增量补丁。"""
from __future__ import annotations

import threading
from typing import Any


class EventLog:
    """一条对话的页面事件流。

    - 事件按创建顺序保存，每个事件有稳定 id；
    - 每次创建、追加文本、原地更新都产生一条补丁，供 SSE 增量下发；
    - 快照与补丁游标在同一临界区取得，避免丢事件；
    - clear 推进 epoch，读方据此重新取全量。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: list[dict[str, Any]] = []
        self._by_id: dict[str, dict[str, Any]] = {}
        self._patches: list[dict[str, Any]] = []
        self._next_id = 0
        self._epoch = 0

    @property
    def epoch(self) -> int:
        with self._lock:
            return self._epoch

    def create(self, event: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._next_id += 1
            stored = dict(event)
            stored["id"] = f"e{self._next_id}"
            self._events.append(stored)
            self._by_id[stored["id"]] = stored
            self._patches.append({"op": "create", "event": dict(stored)})
            return dict(stored)

    def append_text(self, event_id: str, text: str) -> None:
        if not text:
            return
        with self._lock:
            event = self._by_id.get(event_id)
            if event is None:
                return
            event["text"] = event.get("text", "") + text
            self._patches.append({"op": "append", "id": event_id, "text": text})

    def update(self, event_id: str, fields: dict[str, Any]) -> None:
        with self._lock:
            event = self._by_id.get(event_id)
            if event is None:
                return
            event.update(fields)
            self._patches.append({"op": "update", "event": dict(event)})

    def snapshot_with_cursor(self) -> tuple[list[dict[str, Any]], int, int]:
        with self._lock:
            return (
                [dict(event) for event in self._events],
                len(self._patches),
                self._epoch,
            )

    def since(self, seq: int, epoch: int) -> tuple[list[dict[str, Any]], int, int]:
        with self._lock:
            if epoch != self._epoch:
                return [], len(self._patches), self._epoch
            return [dict(patch) for patch in self._patches[seq:]], len(self._patches), self._epoch

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
            self._by_id.clear()
            self._patches.clear()
            self._next_id = 0
            self._epoch += 1

    def load(self, events: list[dict[str, Any]]) -> None:
        """装回已保存的事件；补丁从空开始，回放走全量快照。"""
        with self._lock:
            stored = [dict(event) for event in events if isinstance(event, dict)]
            self._events = stored
            self._by_id = {
                event["id"]: event for event in stored if isinstance(event.get("id"), str)
            }
            next_id = 0
            for event in stored:
                raw = str(event.get("id", ""))
                if raw.startswith("e") and raw[1:].isdigit():
                    next_id = max(next_id, int(raw[1:]))
            self._next_id = next_id
            self._patches.clear()
            self._epoch += 1
