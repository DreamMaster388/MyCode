"""一次服务进程内的交互状态：启动目录、工作区、会话、输出缓冲与运行状态。"""
from __future__ import annotations

import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from ..cli.registry import CommandRegistry
from ..context.history import HistoryManager
from ..core.approval import ApprovalHandler
from ..core.app_config import Config
from ..core.mode import AgentMode
from ..core.streaming import StreamEventType
from ..fs import FsTarget, PathError, is_within, resolve_path
from ..skill.loader import SkillLoader
from .approval import WebApprovalHandler
from .ask_user_tool import (
    ASK_USER_TOOL_NAME,
    AskUserAnswer,
    AskUserCancelled,
    AskUserQuestion,
    AskUserTool,
)
from .config import DEFAULT_PORT, HOST
from .events import EventLog
from .store import SessionCorrupt, SessionStore


class WorkspaceError(ValueError):
    """工作区路径非法或不在列表中。"""


class ChoiceError(ValueError):
    """选择请求的提交不合法。"""


class BusyError(RuntimeError):
    """有 run 正在执行，当前操作不允许。"""


class AgentBuildError(RuntimeError):
    """在该工作区构造 agent 失败（配置缺失、模型不可用等）。"""


class StorageError(RuntimeError):
    """会话或工作区索引写入磁盘失败。"""


@dataclass(frozen=True)
class BindConfig:
    """监听地址；主机固定为回环，端口来自启动配置。"""

    host: str = HOST
    port: int = DEFAULT_PORT


AgentBuilder = Callable[[Path, Optional[ApprovalHandler]], object]


@dataclass
class SessionRecord:
    """工作区下的一段对话；session_id 为空表示尚未落盘的草稿。"""

    workspace: Path
    session_id: Optional[str] = None
    title: str = "新会话"
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    history: Optional[dict] = None
    events: EventLog = field(default_factory=EventLog)
    agent: Any = None
    unopenable: bool = False
    # 运行态：只在本次进程内有效，不写盘。
    mode: AgentMode = AgentMode.BUILD
    read_roots: list[str] = field(default_factory=list)
    write_roots: list[str] = field(default_factory=list)

    @property
    def is_draft(self) -> bool:
        return self.session_id is None


@dataclass
class _PendingChoice:
    """一次等待页面回答的整批选择请求。"""

    event_id: str
    questions: tuple[AskUserQuestion, ...]
    result: Optional[list[AskUserAnswer]] = None
    cancelled: bool = False
    event: threading.Event = field(default_factory=threading.Event)


class WebSession:
    """进程级状态容器；同一时刻只支持一个运行。"""

    def __init__(
        self,
        startup_dir: str,
        bind: BindConfig,
        agent_builder: Optional[AgentBuilder] = None,
        config: Optional[Config] = None,
    ) -> None:
        self.startup_dir = Path(startup_dir).resolve()
        self.bind = bind
        self.config = config or Config(
            trace={"enabled": False},
            tools={"AskUser": {"enabled": True}},
        )
        self.workspaces: list[Path] = []
        self.current: Optional[Path] = None
        self._agent_builder = agent_builder
        self._running = False
        self._state_version = 0
        self._event_epoch = 0
        self._lock = threading.RLock()
        self._registry = self._build_registry()
        self._skill_loader = SkillLoader(self.startup_dir / ".agents" / "skills")
        self._sessions: dict[Path, list[SessionRecord]] = {}
        self._current_session: Optional[SessionRecord] = None
        self._pending_choices: dict[str, _PendingChoice] = {}
        self._current_step: Optional[int] = None
        self._store = SessionStore(self.startup_dir)
        self._index_paths: list[str] = []
        self._restore()

    # ---------------- 状态读取 ----------------
    @property
    def agent(self):
        with self._lock:
            session = self._current_session
            return session.agent if session is not None else None

    @property
    def mode_guard(self):
        return getattr(self.agent, "mode_guard", None)

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def state_version(self) -> int:
        with self._lock:
            return self._state_version

    @property
    def event_epoch(self) -> int:
        with self._lock:
            return self._event_epoch

    # ---------------- 页面事件流 ----------------
    def event_snapshot(self) -> tuple[list[dict], int, int]:
        """当前会话的事件全量、补丁游标与页面事件 epoch。"""
        with self._lock:
            session = self._current_session
            if session is None:
                return [], 0, self._event_epoch
            events, seq, _ = session.events.snapshot_with_cursor()
            return events, seq, self._event_epoch

    def event_patches(self, seq: int, epoch: int) -> tuple[list[dict], int, int]:
        with self._lock:
            session = self._current_session
            if session is None or epoch != self._event_epoch:
                return [], 0, self._event_epoch
            patches, new_seq, _ = session.events.since(seq, session.events.epoch)
            return patches, new_seq, self._event_epoch

    def _event_log(self) -> Optional[EventLog]:
        with self._lock:
            session = self._current_session
            return session.events if session is not None else None

    def _record_event(self, event: dict) -> None:
        log = self._event_log()
        if log is not None:
            log.create(event)

    def snapshot(self) -> dict:
        """给页面的完整状态；工作区路径展示为相对启动目录的形式。"""
        with self._lock:
            session = self._current_session
            current_session = (
                {"id": session.session_id, "title": session.title}
                if session is not None and session.session_id
                else None
            )
            mode = (
                getattr(session.mode, "value", session.mode)
                if session is not None
                else AgentMode.BUILD.value
            )
            read_roots: list[str] = []
            write_roots: list[str] = []
            if session is not None:
                guard = getattr(session.agent, "mode_guard", None)
                if guard is not None:
                    read_roots = sorted(
                        {root.display_path for root in guard.approved_read_roots}
                    )
                    write_roots = sorted(
                        {root.display_path for root in guard.approved_write_roots}
                    )
                else:
                    read_roots = sorted(session.read_roots)
                    write_roots = sorted(session.write_roots)
            return {
                "startup_dir": str(self.startup_dir),
                "workspaces": [self._label(path) for path in self.workspaces],
                "workspace_paths": [str(path) for path in self.workspaces],
                "current": self._label(self.current) if self.current else None,
                "current_path": str(self.current) if self.current else None,
                "sessions": {
                    str(path): [self._session_meta(item) for item in self._sessions_of(path)]
                    for path in self.workspaces
                },
                "current_session": current_session,
                "draft": session is not None and session.session_id is None,
                "mode": mode,
                "read_roots": read_roots,
                "write_roots": write_roots,
                "running": self._running,
                "host": self.bind.host,
                "port": self.bind.port,
                "state_version": self._state_version,
            }

    # ---------------- 持久化 ----------------
    def _restore(self) -> None:
        self._index_paths = []
        for rel in self._store.load_index():
            try:
                target = self._validate_workspace(rel)
            except WorkspaceError:
                # 失效路径保留在索引里，等目录恢复后再试。
                if rel not in self._index_paths:
                    self._index_paths.append(rel)
                continue
            label = self._label(target)
            if label not in self._index_paths:
                self._index_paths.append(label)
            if target in self.workspaces:
                continue
            self.workspaces.append(target)
            self._sessions[target] = [
                self._record_from_meta(target, meta)
                for meta in self._store.list_sessions(label)
            ]

    @staticmethod
    def _record_from_meta(workspace: Path, meta: dict) -> SessionRecord:
        created = _parse_datetime(meta.get("created_at"))
        updated = _parse_datetime(meta.get("updated_at")) or created
        return SessionRecord(
            workspace=workspace,
            session_id=str(meta.get("id") or ""),
            title=str(meta.get("title") or "新会话"),
            created_at=created or datetime.now(),
            updated_at=updated or datetime.now(),
            unopenable=bool(meta.get("unopenable")),
        )

    def _persist_session(self, session: SessionRecord) -> None:
        if session.is_draft:
            return
        self._store.save(self._label(session.workspace), self._session_payload(session))

    def _save_current(self) -> None:
        session = self._current_session
        if session is None or session.is_draft:
            return
        try:
            self._persist_session(session)
        except Exception as exc:
            self._record_event({"type": "error", "text": f"会话保存失败：{exc}"})
            self._sync_session(session)

    def _session_payload(self, session: SessionRecord) -> dict:
        events, _, _ = session.events.snapshot_with_cursor()
        return {
            "version": 2,
            "session_id": session.session_id,
            "workspace": self._label(session.workspace),
            "title": session.title,
            "created_at": session.created_at.isoformat(),
            "updated_at": session.updated_at.isoformat(),
            "history": session.history or {},
            "events": events,
        }

    def _save_index(self) -> None:
        try:
            self._store.save_index(self._index_paths)
        except Exception as exc:
            self._record_event({"type": "error", "text": f"工作区列表保存失败：{exc}"})

    def _remember_workspace(self, target: Path) -> None:
        rel = self._label(target)
        if rel not in self._index_paths:
            self._index_paths.append(rel)
        self._save_index()

    def _forget_workspace(self, target: Path) -> None:
        rel = self._label(target)
        self._index_paths = [path for path in self._index_paths if path != rel]
        self._save_index()

    # ---------------- 工作区管理 ----------------
    def add_workspace(self, path: str) -> dict:
        """校验并选中工作区，同时进入一个未落盘的草稿会话。

        agent 先构造、成功后才改状态：构造失败时列表、当前工作区与旧 agent 全部保持原样。
        """
        with self._lock:
            self._ensure_idle()
            target = self._validate_workspace(path)
            agent = self._build_agent(target)
            self._finalize_current()
            added = target not in self.workspaces
            if added:
                self.workspaces.append(target)
                if target not in self._sessions:
                    self._sessions[target] = [
                        self._record_from_meta(target, meta)
                        for meta in self._store.list_sessions(self._label(target))
                    ]
            self.current = target
            self._current_session = SessionRecord(workspace=target, agent=agent)
            self._event_epoch += 1
            self._remember_workspace(target)
            self._running = False
            self._bump_state()
            return self.snapshot()

    def remove_workspace(self, path: str) -> dict:
        """移除一个工作区；移除当前工作区后回到未选中态并清空对话。"""
        with self._lock:
            self._ensure_idle()
            target = self._locate_workspace(path)
            self.workspaces.remove(target)
            self._sessions.pop(target, None)
            if self.current == target:
                self._finalize_current()
                self._current_session = None
                self._event_epoch += 1
                self.current = None
            self._forget_workspace(target)
            self._store.delete_workspace(self._label(target))
            self._bump_state()
            return self.snapshot()

    # ---------------- 会话管理 ----------------
    def open_session(self, workspace: str, session_id: str) -> dict:
        """切换到某个历史会话：重建 agent，并装回该会话的原始记录。"""
        with self._lock:
            self._ensure_idle()
            target = self._locate_workspace(workspace)
            session = self._find_session(target, session_id)
            if session.unopenable:
                raise WorkspaceError("该会话文件损坏，无法打开")
            if session.history is None:
                data = self._load_session_data(session, target)
                session.title = str(data.get("title") or session.title)
            agent = self._build_agent(target)
            try:
                if session.history:
                    agent.history_manager.load_from_dict(session.history)
                self._apply_runtime_state(session, agent)
            except WorkspaceError:
                self._finalize_agent(agent)
                raise
            except Exception as exc:
                self._finalize_agent(agent)
                session.unopenable = True
                self._bump_state()
                raise WorkspaceError("该会话文件损坏，无法打开") from exc
            self._finalize_current()
            self.current = target
            session.agent = agent
            self._current_session = session
            self._event_epoch += 1
            self._bump_state()
            return self.snapshot()

    def rename_session(self, workspace: str, session_id: str, title: str) -> dict:
        """内联改名；空标题拒绝，改名后不再随首条消息变化。"""
        with self._lock:
            self._ensure_idle()
            text = (title or "").strip()
            if not text:
                raise WorkspaceError("会话标题不能为空")
            target = self._locate_workspace(workspace)
            session = self._find_session(target, session_id)
            if session.unopenable:
                raise WorkspaceError("该会话文件损坏，无法修改")
            if session.history is None:
                self._load_session_data(session, target)
            previous = session.title
            session.title = text
            try:
                self._persist_session(session)
            except Exception as exc:
                session.title = previous
                raise StorageError(f"会话保存失败: {exc}") from exc
            self._bump_state()
            return self.snapshot()

    def delete_session(self, workspace: str, session_id: str) -> dict:
        """删除会话；删除当前会话后回到该工作区的草稿。"""
        with self._lock:
            self._ensure_idle()
            target = self._locate_workspace(workspace)
            session = self._find_session(target, session_id)
            is_current = session is self._current_session
            agent = self._build_agent(target) if is_current else None
            try:
                self._store.delete(self._label(target), session_id)
            except OSError as exc:
                raise StorageError(f"会话删除失败: {exc}") from exc
            if is_current:
                self._finalize_current()
                self.current = target
                self._current_session = SessionRecord(workspace=target, agent=agent)
                self._event_epoch += 1
            sessions = self._sessions.get(target, [])
            if session in sessions:
                sessions.remove(session)
            self._bump_state()
            return self.snapshot()

    # ---------------- 模式与权限 ----------------
    def set_mode(self, mode: str) -> dict:
        """切换当前会话模式；无工作区或运行中拒绝。"""
        with self._lock:
            self._ensure_idle()
            session = self._current_session
            if session is None:
                raise BusyError("请先选择工作区")
            guard = getattr(session.agent, "mode_guard", None)
            if guard is None:
                raise BusyError("当前会话没有可用的模式守卫")
            raw = str(mode or "").strip().lower()
            try:
                target = AgentMode(raw)
            except ValueError as exc:
                raise WorkspaceError(f"未知的模式: {mode}") from exc
            guard.set_mode(target)
            session.mode = guard.mode
            self._bump_state()
            return self.snapshot()

    def add_permission(self, kind: str, path: str) -> dict:
        """添加一条工作区外的读/写权限路径。"""
        with self._lock:
            self._ensure_idle()
            session = self._current_session
            guard = self._require_guard(session)
            label = self._permission_kind(kind)
            if label == "write" and guard.mode is AgentMode.PLAN:
                raise WorkspaceError("plan 模式下不能添加写权限")
            target = self._existing_directory(guard, path)
            workspace = resolve_path(guard.project_root, guard.project_root)
            if is_within(workspace, target):
                raise WorkspaceError("工作区根及其子目录已包含在工作区内，无需添加")
            if label == "read":
                guard.add_read_root(target.display_path)
            else:
                guard.add_write_root(target.display_path)
            self._capture_runtime_state(session)
            self._bump_state()
            return self.snapshot()

    def remove_permission(self, kind: str, path: str) -> dict:
        """移除一条读/写权限路径；不存在时按无操作处理。"""
        with self._lock:
            self._ensure_idle()
            session = self._current_session
            guard = self._require_guard(session)
            label = self._permission_kind(kind)
            raw = str(path or "").strip()
            if not raw:
                raise WorkspaceError("路径不能为空")
            try:
                target = resolve_path(raw, guard.project_root)
            except PathError as exc:
                raise WorkspaceError(f"无法解析路径: {exc}") from exc
            if label == "read":
                guard.remove_read_root(target.display_path)
            else:
                guard.remove_write_root(target.display_path)
            self._capture_runtime_state(session)
            self._bump_state()
            return self.snapshot()

    @staticmethod
    def _permission_kind(kind: str) -> str:
        value = str(kind or "").strip().lower()
        if value not in ("read", "write"):
            raise WorkspaceError(f"未知的权限类别: {kind}")
        return value

    @staticmethod
    def _require_guard(session: Optional[SessionRecord]):
        if session is None:
            raise BusyError("请先选择工作区")
        guard = getattr(session.agent, "mode_guard", None)
        if guard is None:
            raise BusyError("当前会话没有可用的模式守卫")
        return guard

    @staticmethod
    def _existing_directory(guard, path: str) -> FsTarget:
        raw = str(path or "").strip()
        if not raw:
            raise WorkspaceError("路径不能为空")
        try:
            target = resolve_path(raw, guard.project_root)
        except PathError as exc:
            raise WorkspaceError(f"无法解析路径: {exc}") from exc
        if not os.path.isdir(target.target_key):
            raise WorkspaceError(f"目录不存在或不是目录: {target.display_path}")
        return target

    # ---------------- 对话 ----------------
    def submit(self, text: str) -> None:
        """提交一条消息：技能命令先展开，命令直接执行，否则在后台线程跑一轮 agent。"""
        raw = (text or "").strip()
        if not raw:
            raise WorkspaceError("消息不能为空")
        with self._lock:
            if self.current is None or self._current_session is None:
                raise BusyError("请先选择工作区")
            if self._running:
                raise BusyError("正在运行，请等本轮结束后再提交")
            skill, request = self._find_skill(raw)
            if skill is not None:
                run_text = _expand_skill(skill, request)
                self._ensure_session_for_chat(raw)
            else:
                run_text = raw
                is_command = self._registry.is_command(raw)
                if not is_command:
                    self._ensure_session_for_chat(raw)
            self._record_event({"type": "user", "text": raw})
            self._running = True
        self._bump_state()
        threading.Thread(target=self._run_worker, args=(run_text,), daemon=True,
                         name="web-run").start()

    def _find_skill(self, text: str):
        """解析首段 `/name`；命中返回 (skill, request)，否则 (None, "")。"""
        match = re.match(r"^/(\S+)(?:\s+(.*))?$", text, re.DOTALL)
        if match is None:
            return None, ""
        name = match.group(1)
        request = (match.group(2) or "").strip()
        try:
            self._skill_loader.reload()
            skill = self._skill_loader.get_skill(name)
        except Exception:
            skill = None
        return skill, request

    def _run_worker(self, text: str) -> None:
        """执行命令或一轮 agent，并在结束时复位运行状态。"""
        try:
            guard = self.mode_guard
            output = (
                self._registry.check_command(text, guard)
                if guard is not None else None
            )
            if output is None:
                self._run_agent(text)
            elif output:
                self._record_event({
                    "type": "command",
                    "text": output.rstrip("\n"),
                })
        except Exception as exc:
            self._record_event({"type": "error", "text": f"[错误] {exc}"})
        finally:
            with self._lock:
                self._cancel_pending_choices()
                self._current_step = None
                try:
                    self._sync_current()
                except Exception as exc:
                    self._record_event({
                        "type": "error",
                        "text": f"会话同步失败：{exc}",
                    })
                self._save_current()
                self._running = False
            self._bump_state()

    def _run_agent(self, text: str) -> None:
        agent = self.agent
        if agent is None:
            raise RuntimeError("没有可用的 agent，请重新选择工作区")
        log = self._event_log()
        last_type = None
        block_id = None
        current_step = None
        tool_events: dict[str, str] = {}
        error_recorded = False

        for event in agent.stream_run(text):
            data = event.data
            step = data.get("step")
            if step is not None and step != current_step:
                current_step = step
                self._current_step = step
                last_type = None
                block_id = None

            if event.type == StreamEventType.THINKING:
                if log is not None:
                    if last_type != "thinking":
                        block_id = log.create(
                            {"type": "thinking", "step": step, "text": ""}
                        )["id"]
                        last_type = "thinking"
                    log.append_text(block_id, data.get("text", ""))
            elif event.type == StreamEventType.LLM_CHUNK:
                if log is not None:
                    if last_type != "assistant":
                        block_id = log.create(
                            {"type": "assistant", "step": step, "text": ""}
                        )["id"]
                        last_type = "assistant"
                    log.append_text(block_id, data.get("text", ""))
            elif event.type == StreamEventType.TOOL_CALL_START:
                if self._is_ask_user(data.get("tool_name", "")):
                    # 选择卡片由工具在等待回答时创建，不生成通用工具卡片。
                    last_type = "choice"
                    block_id = None
                elif log is not None:
                    created = log.create({
                        "type": "tool",
                        "step": step,
                        "tool_call_id": data.get("tool_call_id", ""),
                        "name": data.get("tool_name", ""),
                        "args": data.get("args", {}),
                        "result": "",
                        "done": False,
                    })
                    tool_events[str(data.get("tool_call_id", ""))] = created["id"]
                    last_type = "tool"
                    block_id = None
            elif event.type == StreamEventType.TOOL_CALL_FINISH:
                if self._is_ask_user(data.get("tool_name", "")):
                    last_type = "choice"
                    block_id = None
                elif log is not None:
                    key = str(data.get("tool_call_id", ""))
                    fields = {
                        "result": data.get("result", ""),
                        "done": True,
                    }
                    event_id = tool_events.get(key)
                    if event_id is None:
                        log.create({
                            "type": "tool",
                            "step": step,
                            "tool_call_id": key,
                            "name": data.get("tool_name", ""),
                            "args": {},
                            **fields,
                        })
                    else:
                        log.update(event_id, fields)
                    last_type = "tool"
                    block_id = None
            elif event.type == StreamEventType.ERROR:
                if log is not None and not error_recorded:
                    log.create({
                        "type": "error",
                        "step": step,
                        "text": data.get("text", ""),
                    })
                    error_recorded = True
                last_type = "error"
                block_id = None
            elif event.type == StreamEventType.AGENT_FINISH:
                status = data.get("status", "")
                final_text = data.get("final_text", "")
                if log is not None:
                    self._record_finish(
                        log, status, final_text, step, error_recorded
                    )

    @staticmethod
    def _record_finish(log: EventLog, status: str, final_text: str,
                       step, error_recorded: bool) -> None:
        if status == "error":
            if not error_recorded and final_text:
                log.create({"type": "error", "step": step, "text": final_text})
            return
        if status not in ("budget", "max_steps"):
            return
        if final_text.startswith("[已达到最大步数"):
            log.create({"type": "notice", "text": final_text})
            return
        if final_text:
            log.create({"type": "assistant", "step": step, "text": final_text})
        notice = (
            "token 预算已用尽，本轮结束"
            if status == "budget" else "已达步数上限，本轮结束"
        )
        log.create({"type": "notice", "text": notice})

    # ---------------- 交互选择 ----------------
    @staticmethod
    def _is_ask_user(tool_name: object) -> bool:
        """工具注册表大小写不敏感，会话层也按同一身份识别 AskUser。"""
        return ASK_USER_TOOL_NAME.lower() == str(tool_name).strip().lower()

    def _request_choice(
        self, questions: tuple[AskUserQuestion, ...], source: str = "model"
    ) -> list[AskUserAnswer]:
        """创建待答选择卡片并阻塞等待；取消时抛给工具层转成错误。"""
        log = self._event_log()
        if log is None:
            raise ChoiceError("没有可用的会话")
        with self._lock:
            event = log.create({
                "type": "choice",
                "source": source,
                "questions": [
                    {
                        "question": item.question,
                        "options": list(item.options),
                        "allow_input": item.allow_input,
                    }
                    for item in questions
                ],
                "step": self._current_step,
                "done": False,
                "answers": [],
                "cancelled": False,
            })
            pending = _PendingChoice(
                event_id=event["id"],
                questions=tuple(questions),
            )
            self._pending_choices[event["id"]] = pending
        try:
            pending.event.wait()
            if pending.cancelled:
                raise AskUserCancelled()
            if pending.result is None:
                raise ChoiceError("选择没有结果")
            return list(pending.result)
        finally:
            with self._lock:
                self._pending_choices.pop(pending.event_id, None)

    def answer_choice(
        self, choice_id: str, action: str,
        answers: Optional[list[dict[str, Any]]] = None,
    ) -> dict:
        """提交整批答案或取消；更新卡片事件并唤醒运行线程。"""
        with self._lock:
            pending = self._pending_choices.get(choice_id)
            if pending is None:
                raise BusyError("该选择已结束或不存在")
            if action == "cancel":
                pending.cancelled = True
                fields = {"done": True, "cancelled": True, "answers": []}
            elif action == "submit":
                result = self._resolve_answers(pending, answers)
                pending.result = result
                fields = {
                    "done": True,
                    "cancelled": False,
                    "answers": [
                        {"question": item.question, "answer": item.answer}
                        for item in result
                    ],
                }
            else:
                raise ChoiceError("未知的选择动作")
            log = self._event_log()
            if log is not None:
                log.update(choice_id, fields)
            self._pending_choices.pop(choice_id, None)
            pending.event.set()
        return {"ok": True}

    @staticmethod
    def _resolve_answers(
        pending: _PendingChoice,
        answers: Optional[list[dict[str, Any]]],
    ) -> list[AskUserAnswer]:
        if not isinstance(answers, list) or len(answers) != len(pending.questions):
            raise ChoiceError("必须回答全部问题")

        by_index: dict[int, str] = {}
        for item in answers:
            if not isinstance(item, dict):
                raise ChoiceError("答案格式无效")
            index = item.get("index")
            value = item.get("answer")
            if (
                not isinstance(index, int)
                or isinstance(index, bool)
                or index < 0
                or index >= len(pending.questions)
            ):
                raise ChoiceError("答案序号无效")
            if index in by_index:
                raise ChoiceError("答案序号重复")
            if not isinstance(value, str):
                raise ChoiceError("答案必须是字符串")
            by_index[index] = value
        if len(by_index) != len(pending.questions):
            raise ChoiceError("必须回答全部问题")

        result: list[AskUserAnswer] = []
        for index, question in enumerate(pending.questions):
            raw_value = by_index[index]
            value = raw_value.strip()
            if not value:
                raise ChoiceError("答案不能为空")
            if raw_value in question.options:
                result.append(AskUserAnswer(question.question, raw_value))
            elif question.allow_input:
                result.append(AskUserAnswer(question.question, value))
            else:
                raise ChoiceError("选择的选项无效")
        return result

    def _cancel_pending_choices(self) -> None:
        """本轮结束时兜底取消仍待答的选择，避免留下永久待答卡片。"""
        with self._lock:
            pending = list(self._pending_choices.values())
            self._pending_choices.clear()
            if not pending:
                return
            log = self._event_log()
            for item in pending:
                item.cancelled = True
                if log is not None:
                    log.update(item.event_id, {
                        "done": True,
                        "cancelled": True,
                        "answers": [],
                    })
                item.event.set()

    # ---------------- 会话内部辅助 ----------------
    def _ensure_session_for_chat(self, text: str) -> None:
        """草稿在首条聊天消息时转正；已有会话只刷新最近活动时间。"""
        session = self._current_session
        if session is None:
            raise BusyError("请先选择工作区")
        now = datetime.now()
        if session.session_id is not None:
            session.updated_at = now
            return
        session.session_id = self._new_session_id()
        session.title = _make_title(text)
        session.created_at = now
        session.updated_at = now
        self._sessions.setdefault(session.workspace, []).append(session)

    def _sync_current(self) -> None:
        session = self._current_session
        if session is None:
            return
        self._sync_session(session)

    def _sync_session(self, session: SessionRecord) -> None:
        history = getattr(session.agent, "history_manager", None)
        if history is not None:
            session.history = history.to_dict()
        self._capture_runtime_state(session)

    def _finalize_current(self) -> None:
        """收尾当前会话：同步内容并关闭 trace；会话对象本身保留在列表里。"""
        session = self._current_session
        if session is None:
            return
        self._sync_session(session)
        agent = session.agent
        if agent is None:
            return
        self._finalize_agent(agent)
        session.agent = None

    @staticmethod
    def _finalize_agent(agent) -> None:
        finalize = getattr(agent, "finalize_trace", None)
        if finalize is None:
            return
        try:
            finalize()
        except Exception:
            # trace 收尾失败不影响切换会话。
            pass

    def _mark_corrupt(self, session: SessionRecord) -> None:
        session.unopenable = True
        self._bump_state()

    def _apply_runtime_state(self, session: SessionRecord, agent) -> None:
        """把会话记住的模式与批准目录装回新 agent。"""
        guard = getattr(agent, "mode_guard", None)
        if guard is None:
            return
        guard.set_mode(session.mode)
        for path in session.read_roots:
            guard.add_read_root(path)
        for path in session.write_roots:
            guard.add_write_root(path)

    @staticmethod
    def _capture_runtime_state(session: SessionRecord) -> None:
        """把当前 agent 的模式与批准目录记到会话上，供切回来时恢复。"""
        guard = getattr(session.agent, "mode_guard", None)
        if guard is None:
            return
        session.mode = guard.mode
        session.read_roots = [root.display_path for root in guard.approved_read_roots]
        session.write_roots = [root.display_path for root in guard.approved_write_roots]

    def _load_session_data(self, session: SessionRecord, target: Path) -> dict:
        """按需从磁盘装入完整记录；损坏或旧格式时标记并拒绝。"""
        try:
            data = self._store.load(self._label(target), session.session_id or "")
        except SessionCorrupt as exc:
            self._mark_corrupt(session)
            raise WorkspaceError("该会话文件损坏，无法打开") from exc
        history = data.get("history")
        events = data.get("events")
        if (
            data.get("version") != 2
            or not isinstance(history, dict)
            or not isinstance(events, list)
            or not all(
                isinstance(event, dict)
                and isinstance(event.get("id"), str)
                and isinstance(event.get("type"), str)
                for event in events
            )
        ):
            self._mark_corrupt(session)
            raise WorkspaceError("该会话文件损坏，无法打开")
        try:
            HistoryManager().load_from_dict(history)
            session.events.load(events)
        except Exception as exc:
            self._mark_corrupt(session)
            raise WorkspaceError("该会话文件损坏，无法打开") from exc
        session.history = history
        session.created_at = (
            _parse_datetime(data.get("created_at")) or session.created_at
        )
        session.updated_at = (
            _parse_datetime(data.get("updated_at")) or session.updated_at
        )
        return data

    def _find_session(self, workspace: Path, session_id: str) -> SessionRecord:
        for session in self._sessions_of(workspace):
            if session.session_id == session_id:
                return session
        raise WorkspaceError("会话不存在或已被删除")

    def _sessions_of(self, workspace: Path) -> list[SessionRecord]:
        sessions = self._sessions.setdefault(workspace, [])
        return sorted(sessions, key=lambda item: item.updated_at, reverse=True)

    @staticmethod
    def _session_meta(session: SessionRecord) -> dict:
        return {
            "id": session.session_id,
            "title": session.title,
            "updated_at": session.updated_at.isoformat(),
            "unopenable": session.unopenable,
        }

    @staticmethod
    def _new_session_id() -> str:
        return f"s-{datetime.now():%Y%m%d%H%M%S}-{uuid.uuid4().hex[:8]}"

    # ---------------- 内部辅助 ----------------
    def _ensure_idle(self) -> None:
        if self._running:
            raise BusyError("正在运行，请等本轮结束后再操作")

    def _validate_workspace(self, path: str) -> Path:
        raw = (path or "").strip()
        if not raw:
            raise WorkspaceError("必须提供工作区路径")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.startup_dir / candidate
        try:
            target = candidate.resolve()
        except OSError as exc:
            raise WorkspaceError(f"无法解析路径: {exc}") from exc
        if target == self.startup_dir:
            raise WorkspaceError("启动目录本身不能作为工作区，请选择它下面的子目录")
        try:
            target.relative_to(self.startup_dir)
        except ValueError:
            raise WorkspaceError("工作区必须位于启动目录之内")
        if not target.is_dir():
            raise WorkspaceError(f"不是已存在的目录: {raw}")
        return target

    def _locate_workspace(self, path: str) -> Path:
        raw = (path or "").strip()
        if raw:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = self.startup_dir / candidate
            try:
                resolved = candidate.resolve()
            except OSError:
                resolved = None
            if resolved is not None and resolved in self.workspaces:
                return resolved
        for workspace in self.workspaces:
            if self._label(workspace) == raw:
                return workspace
        raise WorkspaceError(f"该工作区不在列表中: {raw}")

    def _build_agent(self, target: Path):
        """构造 agent；运行期输出由进程级静默流统一丢弃。"""
        builder = self._agent_builder or _default_builder(self.config)
        try:
            return builder(target, self._new_approval_handler())
        except Exception as exc:
            raise AgentBuildError(
                f"无法在工作区 {self._label(target)} 初始化 agent: {exc}"
            ) from exc

    def _new_approval_handler(self) -> ApprovalHandler:
        return WebApprovalHandler(AskUserTool(self._request_choice))

    def shutdown(self) -> None:
        """进程退出前收尾：关闭当前 agent 的 trace 文件。"""
        with self._lock:
            self._finalize_current()
            self._current_session = None

    def _build_registry(self) -> CommandRegistry:
        return CommandRegistry()

    def _label(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.startup_dir)).replace("\\", "/")
        except ValueError:
            return str(path)

    def _bump_state(self) -> None:
        with self._lock:
            self._state_version += 1


def _parse_datetime(value) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def _make_title(text: str) -> str:
    """首条用户消息折叠为单行，超长截断。"""
    flat = " ".join((text or "").split())
    if not flat:
        return "新会话"
    if len(flat) > 30:
        return flat[:30] + "…"
    return flat


def _expand_skill(skill, request: str) -> str:
    """把技能正文包进标签，请求非空时用空行接在后面。"""
    block = f'<skill name="{skill.name}" dir="{skill.dir}">{skill.body}</skill>'
    return f"{block}\n\n{request}" if request else block


def _default_builder(config: Config) -> AgentBuilder:
    from .agent_factory import build_agent

    return lambda workspace, handler: build_agent(
        workspace, handler, config=config
    )
