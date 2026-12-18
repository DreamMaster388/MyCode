"""心跳线程只续租，并在终态错误时停止。"""

from __future__ import annotations

import threading
import time

from worker.heartbeat import Heartbeat
from worker.protocol import AgentLabLeaseLost, AgentLabUnavailable


class _FakeClient:
    def __init__(self, errors=()):
        self.calls = 0
        self.errors = list(errors)
        self.lock = threading.Lock()

    def heartbeat(self, task_id, worker_id):
        with self.lock:
            self.calls += 1
            if self.errors:
                raise self.errors.pop(0)
        return {"lease_seconds": 60}


def _wait_until(predicate, timeout=1.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


def test_heartbeat_renews_until_stopped():
    client = _FakeClient()
    beat = Heartbeat(client, "w1", "t1", interval=0.01)
    beat.start()
    try:
        assert _wait_until(lambda: client.calls >= 2)
    finally:
        beat.stop()
    count = client.calls
    time.sleep(0.03)
    assert client.calls == count


def test_lease_lost_stops_heartbeat():
    client = _FakeClient([AgentLabLeaseLost("gone"), AgentLabLeaseLost("gone")])
    beat = Heartbeat(client, "w1", "t1", interval=0.01)
    beat.start()
    try:
        assert _wait_until(lambda: beat.lost.is_set())
    finally:
        beat.stop()
    assert client.calls == 1


def test_transient_error_keeps_renewing():
    client = _FakeClient([AgentLabUnavailable("connect")])
    beat = Heartbeat(client, "w1", "t1", interval=0.01)
    beat.start()
    try:
        assert _wait_until(lambda: client.calls >= 2)
    finally:
        beat.stop()
    assert not beat.lost.is_set()
