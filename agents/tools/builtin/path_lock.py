"""按目标文件路径的进程内互斥。

写与编辑工具在同一张锁表上按目标实路径加锁, 让同一文件的写入串行执行,
不同文件互不影响。锁对象不回收: 每个被写过的路径只留一个小对象。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Dict

_locks: Dict[str, threading.Lock] = {}
_registry_guard = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _registry_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _locks[key] = lock
        return lock


@contextmanager
def path_lock(target_key: str):
    """在 target_key 上持有互斥锁直到退出; 等不到就一直等。"""
    lock = _lock_for(target_key)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
