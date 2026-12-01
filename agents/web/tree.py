"""启动目录下的目录树：只列子目录，带深度上限与固定跳过规则。"""
from __future__ import annotations

import os
from pathlib import Path

MAX_DEPTH = 6
SKIP_NAMES = frozenset({".git", "__pycache__", "node_modules"})


def build_tree(root: str | Path, max_depth: int = MAX_DEPTH) -> dict:
    """返回以启动目录为根的目录树；根自身不可选，只有其下子目录可选。"""
    root_path = Path(root).resolve()
    return {
        "name": root_path.name or str(root_path),
        "path": str(root_path),
        "hidden": root_path.name.startswith("."),
        "truncated": False,
        "children": _list_children(root_path, depth=1, max_depth=max_depth),
    }


def _list_children(directory: Path, depth: int, max_depth: int) -> list[dict]:
    nodes: list[dict] = []
    for name, path in _scandir_dirs(directory):
        node = {
            "name": name,
            "path": str(path),
            "hidden": name.startswith("."),
            "truncated": False,
            "children": [],
        }
        if depth < max_depth:
            node["children"] = _list_children(path, depth + 1, max_depth)
        else:
            node["truncated"] = _has_listable_child(path)
        nodes.append(node)
    return nodes


def _has_listable_child(directory: Path) -> bool:
    return any(True for _ in _scandir_dirs(directory))


def _scandir_dirs(directory: Path):
    """按名字排序产出 (名称, 路径)，跳过固定名、符号链接、非目录与无权限项。"""
    try:
        entries = sorted(os.scandir(directory), key=lambda entry: entry.name.lower())
    except OSError:
        return
    for entry in entries:
        if entry.name in SKIP_NAMES or entry.is_symlink():
            continue
        try:
            if not entry.is_dir():
                continue
        except OSError:
            continue
        yield entry.name, Path(entry.path)
