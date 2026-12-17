"""启动目录下的目录浏览：每次只列一层，用于按需展开。

只列目录、不列文件；固定跳过 `.git`/`__pycache__`/`node_modules`，不跟随符号链接，
无权限的目录直接跳过。选择器每次展开一个目录就只扫这一层，避免一次性递归。
"""
from __future__ import annotations

import os
from pathlib import Path

SKIP_NAMES = frozenset({".git", "__pycache__", "node_modules"})


class TreeError(ValueError):
    """请求的目录超出启动目录，或不是已存在的目录。"""


def list_directories(path: str | None, root: str | Path) -> dict:
    """返回指定目录的直接子目录列表；path 为空时从启动目录开始。"""
    base = Path(root).resolve()
    raw = (path or "").strip()
    target = base if not raw else _resolve_within(raw, base)
    if not target.is_dir():
        raise TreeError(f"不是已存在的目录: {raw or str(base)}")
    return {
        "name": target.name or str(target),
        "path": str(target),
        "hidden": target.name.startswith("."),
        "children": _children(target),
    }


def _resolve_within(raw: str, base: Path) -> Path:
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = base / candidate
    try:
        target = candidate.resolve()
    except OSError as exc:
        raise TreeError(f"无法解析路径: {exc}") from exc
    if target != base and base not in target.parents:
        raise TreeError("只能浏览启动目录之内的目录")
    return target


def _children(directory: Path) -> list[dict]:
    """按名字排序产出本层子目录，跳过固定名、符号链接、非目录与无权限项。"""
    try:
        entries = sorted(os.scandir(directory), key=lambda entry: entry.name.lower())
    except OSError:
        return []
    nodes: list[dict] = []
    for entry in entries:
        if entry.name in SKIP_NAMES or entry.is_symlink():
            continue
        try:
            if not entry.is_dir():
                continue
        except OSError:
            continue
        nodes.append({
            "name": entry.name,
            "path": str(Path(entry.path)),
            "hidden": entry.name.startswith("."),
        })
    return nodes
