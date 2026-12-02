"""会话文件存储：工作区索引 + 每个会话一个 JSON 文件。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime
from pathlib import Path


class SessionCorrupt(RuntimeError):
    """会话文件损坏或无法解析。"""


class SessionStore:
    """把会话与工作区索引写到启动目录下的 memory/sessions。"""

    def __init__(self, startup_dir: Path) -> None:
        self.root = Path(startup_dir) / "memory" / "sessions"
        self.index_path = self.root / "workspaces.json"
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------------- 工作区索引 ----------------
    def load_index(self) -> list[str]:
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError):
            return []
        entries = raw.get("workspaces") if isinstance(raw, dict) else None
        if not isinstance(entries, list):
            return []
        paths: list[str] = []
        for entry in entries:
            if isinstance(entry, str):
                path = entry
            elif isinstance(entry, dict):
                path = entry.get("path")
            else:
                continue
            if isinstance(path, str) and path and path not in paths:
                paths.append(path)
        return paths

    def save_index(self, paths: list[str]) -> None:
        self._write(self.index_path, {
            "version": 1,
            "workspaces": [{"path": path} for path in paths],
        })

    # ---------------- 会话文件 ----------------
    def workspace_dir(self, workspace: str) -> Path:
        digest = hashlib.sha256(workspace.encode("utf-8")).hexdigest()[:16]
        return self.root / digest

    def list_sessions(self, workspace: str) -> list[dict]:
        directory = self.workspace_dir(workspace)
        if not directory.is_dir():
            return []
        metas: list[dict] = []
        for path in sorted(directory.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("会话文件不是对象")
                if data.get("session_id") != path.stem:
                    raise ValueError("会话 id 与文件名不一致")
                meta = self._meta(data, path)
            except Exception:
                meta = self._corrupt_meta(path)
            metas.append(meta)
        metas.sort(key=lambda item: item["updated_at"], reverse=True)
        return metas

    def load(self, workspace: str, session_id: str) -> dict:
        path = self.workspace_dir(workspace) / f"{session_id}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise SessionCorrupt(f"会话文件不存在: {path.name}") from exc
        except (OSError, ValueError) as exc:
            raise SessionCorrupt(f"无法读取会话文件: {path.name}") from exc
        if not isinstance(data, dict) or data.get("session_id") != session_id:
            raise SessionCorrupt(f"会话文件格式不正确: {path.name}")
        return data

    def save(self, workspace: str, data: dict) -> None:
        session_id = data.get("session_id")
        if not session_id:
            raise ValueError("会话缺少 session_id")
        path = self.workspace_dir(workspace) / f"{session_id}.json"
        self._write(path, data)

    def delete(self, workspace: str, session_id: str) -> None:
        path = self.workspace_dir(workspace) / f"{session_id}.json"
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    def delete_workspace(self, workspace: str) -> None:
        directory = self.workspace_dir(workspace)
        if directory.is_dir():
            shutil.rmtree(directory, ignore_errors=True)

    # ---------------- 内部 ----------------
    def _write(self, path: Path, data: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        try:
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
            os.replace(temp, path)
        finally:
            if temp.exists():
                try:
                    temp.unlink()
                except OSError:
                    pass

    @staticmethod
    def _meta(data: dict, path: Path) -> dict:
        updated = data.get("updated_at") or data.get("created_at") or ""
        return {
            "id": str(data.get("session_id") or path.stem),
            "title": str(data.get("title") or "新会话"),
            "created_at": str(data.get("created_at") or updated),
            "updated_at": str(updated),
            "unopenable": not (
                data.get("version") == 2
                and isinstance(data.get("events"), list)
            ),
        }

    @staticmethod
    def _corrupt_meta(path: Path) -> dict:
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime).isoformat()
        except OSError:
            mtime = ""
        return {
            "id": path.stem,
            "title": "无法读取的会话",
            "created_at": mtime,
            "updated_at": mtime,
            "unopenable": True,
        }
