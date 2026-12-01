"""一次服务进程内的交互状态：启动目录、工作区、输出缓冲与运行状态。"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from ..cli.builtin import AllowCommand, ModeCommand
from ..cli.registry import CommandRegistry
from ..core.approval import ApprovalHandler
from ..core.streaming import StreamEventType
from .approval import WebApprovalHandler
from .capture import OutputBuffer, capture_output, suppress_output
from .config import DEFAULT_PORT, HOST


class WorkspaceError(ValueError):
    """工作区路径非法或不在列表中。"""


class BusyError(RuntimeError):
    """有 run 正在执行，当前操作不允许。"""


class AgentBuildError(RuntimeError):
    """在该工作区构造 agent 失败（配置缺失、模型不可用等）。"""


@dataclass(frozen=True)
class BindConfig:
    """监听地址；主机固定为回环，端口来自启动配置。"""

    host: str = HOST
    port: int = DEFAULT_PORT


AgentBuilder = Callable[[Path, Optional[ApprovalHandler]], object]


class WebSession:
    """进程级状态容器；同一时刻只支持一个当前工作区与一个 run。"""

    def __init__(
        self,
        startup_dir: str,
        bind: BindConfig,
        agent_builder: Optional[AgentBuilder] = None,
    ) -> None:
        self.startup_dir = Path(startup_dir).resolve()
        self.bind = bind
        self.buffer = OutputBuffer()
        self.workspaces: list[Path] = []
        self.current: Optional[Path] = None
        self._agent_builder = agent_builder
        self._agent = None
        self._running = False
        self._state_version = 0
        self._lock = threading.RLock()
        self._registry = self._build_registry()

    # ---------------- 状态读取 ----------------
    @property
    def agent(self):
        with self._lock:
            return self._agent

    @property
    def mode_guard(self):
        return getattr(self._agent, "mode_guard", None)

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def state_version(self) -> int:
        with self._lock:
            return self._state_version

    def output_text(self) -> str:
        return self.buffer.snapshot()

    def snapshot(self) -> dict:
        """给页面的完整状态；工作区路径展示为相对启动目录的形式。"""
        with self._lock:
            return {
                "startup_dir": str(self.startup_dir),
                "workspaces": [self._label(path) for path in self.workspaces],
                "workspace_paths": [str(path) for path in self.workspaces],
                "current": self._label(self.current) if self.current else None,
                "current_path": str(self.current) if self.current else None,
                "running": self._running,
                "host": self.bind.host,
                "port": self.bind.port,
                "state_version": self._state_version,
            }

    # ---------------- 工作区管理 ----------------
    def add_workspace(self, path: str) -> dict:
        """校验并加入工作区；已存在则直接切换过去。

        agent 先构造、成功后才改状态：构造失败时列表、当前工作区与旧 agent 全部保持原样。
        """
        with self._lock:
            self._ensure_idle()
            target = self._validate_workspace(path)
            agent = self._build_agent(target)
            self._finalize_agent()
            if target not in self.workspaces:
                self.workspaces.append(target)
            self.current = target
            self._agent = agent
            self.buffer.clear()
            self._running = False
            self._bump_state()
            return self.snapshot()

    def remove_workspace(self, path: str) -> dict:
        """移除一个工作区；移除当前工作区后回到未选中态并清空对话。"""
        with self._lock:
            self._ensure_idle()
            target = self._locate_workspace(path)
            self.workspaces.remove(target)
            if self.current == target:
                self._reset_current()
            self._bump_state()
            return self.snapshot()

    # ---------------- 对话 ----------------
    def submit(self, text: str) -> None:
        """提交一条消息：命令直接执行，否则在后台线程跑一轮 agent。"""
        raw = (text or "").strip()
        if not raw:
            raise WorkspaceError("消息不能为空")
        with self._lock:
            if self.current is None:
                raise BusyError("请先选择工作区")
            if self._running:
                raise BusyError("正在运行，请等本轮结束后再提交")
            self._running = True
        self._bump_state()
        threading.Thread(target=self._run_worker, args=(raw,), daemon=True,
                         name="web-run").start()

    def _run_worker(self, text: str) -> None:
        """捕获应用输出并在结束时复位运行状态；异常也以输出行呈现。"""
        try:
            with capture_output(self.buffer):
                guard = self.mode_guard
                handled = guard is not None and self._registry.check_command(text, guard)
                if not handled:
                    self._run_agent(text)
        except Exception as exc:
            self.buffer.append(f"\n[错误] {exc}\n")
        finally:
            with self._lock:
                self._running = False
            self._bump_state()

    def _run_agent(self, text: str) -> None:
        agent = self.agent
        if agent is None:
            raise RuntimeError("没有可用的 agent，请重新选择工作区")
        for event in agent.stream_run(text):
            if event.type == StreamEventType.THINKING:
                print(f"\n🧠 {event.data.get('text', '')}", end="", flush=True)
            elif event.type == StreamEventType.LLM_CHUNK:
                print(event.data.get("text", ""), end="", flush=True)
            elif event.type == StreamEventType.AGENT_FINISH:
                status = event.data.get("status", "")
                if status != "success":
                    print(f"\n{event.data.get('final_text', '')}")
        print()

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
        """构造 agent；注册提示之类的打印在终端与浏览器都不出现。"""
        builder = self._agent_builder or _default_builder()
        try:
            with suppress_output():
                return builder(target, self._new_approval_handler())
        except Exception as exc:
            raise AgentBuildError(
                f"无法在工作区 {self._label(target)} 初始化 agent: {exc}"
            ) from exc

    def _new_approval_handler(self) -> ApprovalHandler:
        return WebApprovalHandler()

    def _reset_current(self) -> None:
        self._finalize_agent()
        self.current = None
        self._agent = None
        self.buffer.clear()

    def _finalize_agent(self) -> None:
        agent = self._agent
        if agent is None:
            return
        finalize = getattr(agent, "finalize_trace", None)
        if finalize is None:
            return
        try:
            with suppress_output():
                finalize()
        except Exception:
            # trace 收尾失败不影响切换工作区。
            pass

    def shutdown(self) -> None:
        """进程退出前收尾：关闭当前 agent 的 trace 文件。"""
        with self._lock:
            self._finalize_agent()
            self._agent = None

    def _build_registry(self) -> CommandRegistry:
        registry = CommandRegistry()
        registry.register(ModeCommand())
        registry.register(AllowCommand())
        return registry

    def _label(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.startup_dir)).replace("\\", "/")
        except ValueError:
            return str(path)

    def _bump_state(self) -> None:
        with self._lock:
            self._state_version += 1


def _default_builder() -> AgentBuilder:
    from .agent_factory import build_agent

    return build_agent
