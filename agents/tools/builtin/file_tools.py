"""文件操作工具

提供标准的文件读写编辑能力, 三者共用同一套文本保真与路径串行化规则:
- ReadTool: 读取文件或目录, 剥 BOM, 拒绝非 UTF-8
- WriteTool: 直接覆盖写入, 继承原有 BOM
- EditTool: 精确唯一替换, 保留 BOM 与换行风格

使用示例：
```python
from hello_agents import ToolRegistry
from hello_agents.tools.builtin import ReadTool, WriteTool, EditTool

registry = ToolRegistry()
registry.register_tool(ReadTool(project_root="./"))
registry.register_tool(WriteTool(project_root="./"))
registry.register_tool(EditTool(project_root="./"))
```
"""

from typing import Dict, Any, List, Optional, TYPE_CHECKING
from pathlib import Path

from ..base import Tool, ToolParameter
from ..response import ToolResponse
from ..errors import ToolErrorCode

from ...fs import SandboxPolicy
from .fs_access import _FsTool, _permit_scoped
from .path_lock import path_lock
from .text_io import (
    NotUtf8Text,
    apply_newline,
    decode_text,
    detect_newline,
    encode_text,
    split_lines,
)

if TYPE_CHECKING:
    from ..registry import ToolRegistry


class ReadTool(Tool, _FsTool):
    """文件读取工具

    功能：
    - 读取文件内容（支持 offset/limit）
    - 列出目录内容（当 path 是目录时）
    - 自动获取文件元数据（mtime, size）
    - 缓存元数据到 ToolRegistry（用于乐观锁）
    - 跨平台兼容（Windows/Linux）

    参数：
    - path: 文件或目录路径（相对于 project_root）
    - offset: 起始行号（可选，默认 0，仅文件有效）
    - limit: 最大行数（可选，默认 2000，仅文件有效）
    """

    access_kind = "read"
    path_params = ("path",)
    
    def __init__(
        self,
        project_root: str = ".",
        working_dir: Optional[str] = None,
        registry: Optional['ToolRegistry'] = None,
        policy: Optional[SandboxPolicy] = None,
        policy_provider=None,
        access_guard=None,
    ):
        super().__init__(
            name="Read",
            description="读取文件内容或列出目录内容，支持行号范围和元数据缓存",
            expandable=False
        )
        self._init_fs(project_root, working_dir, policy, policy_provider, access_guard)
        self.registry = registry
    
    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="path",
                type="string",
                description="要读取的文件路径或目录路径（相对项目根目录）。如果是目录，将列出目录内容",
                required=True
            ),
            ToolParameter(
                name="offset",
                type="integer",
                description="起始行号（从 0 开始，仅读取文件时有效）",
                required=False,
                default=0
            ),
            ToolParameter(
                name="limit",
                type="integer",
                description="最大行数（仅读取文件时有效）",
                required=False,
                default=2000
            )
        ]
    
    @_permit_scoped
    def run(self, parameters: Dict[str, Any]) -> ToolResponse:
        """执行文件读取或目录列表"""
        path = parameters.get("path")
        offset = parameters.get("offset", 0)
        limit = parameters.get("limit", 2000)

        if not path:
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message="缺少必需参数: path"
            )

        try:
            # 解析路径
            full_path, err = self._prepare_read(path)
            if err:
                return err
            
            if not full_path.exists():
                return ToolResponse.error(
                    code=ToolErrorCode.NOT_FOUND,
                    message=f"路径 '{path}' 不存在"
                )

            # 如果是目录，返回目录列表
            if full_path.is_dir():
                return self._list_directory(path, full_path)

            # 读取文件: 严格 UTF-8 解码, BOM 对模型隐藏。
            # 与写工具共用路径锁, 避免在写入过程中读到空或半截内容。
            with path_lock(str(full_path)):
                raw = full_path.read_bytes()
            try:
                _has_bom, text = decode_text(raw)
            except NotUtf8Text:
                return ToolResponse.error(
                    code=ToolErrorCode.BINARY_FILE,
                    message=f"文件 '{path}' 不是 UTF-8 文本，无法读取"
                )
            lines = split_lines(text)

            # 应用 offset 和 limit
            total_lines = len(lines)
            if offset > 0:
                lines = lines[offset:]
            if limit > 0:
                lines = lines[:limit]

            content = ''.join(lines)
            size_bytes = len(text.encode('utf-8'))

            return ToolResponse.success(
                text=f"读取 {len(lines)} 行（共 {total_lines} 行，{size_bytes} 字节）：\n{content}",
                data={
                    "content": content,
                    "lines": len(lines),
                    "total_lines": total_lines,
                    "offset": offset,
                    "limit": limit
                }
            )
        
        except PermissionError:
            return ToolResponse.error(
                code=ToolErrorCode.PERMISSION_DENIED,
                message=f"无权限读取 '{path}'"
            )
        except Exception as e:
            return ToolResponse.error(
                code=ToolErrorCode.INTERNAL_ERROR,
                message=f"读取文件失败：{str(e)}"
            )

    def _list_directory(self, path: str, full_path: Path) -> ToolResponse:
        """列出目录内容（兼容 Windows 和 Linux）"""
        try:
            entries = []
            total_files = 0
            total_dirs = 0

            # 获取目录下所有条目
            for entry in sorted(full_path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                try:
                    # 获取条目信息
                    is_dir = entry.is_dir()
                    name = entry.name

                    # 获取大小和修改时间
                    if is_dir:
                        size_str = "<DIR>"
                        total_dirs += 1
                    else:
                        try:
                            size = entry.stat().st_size
                            size_str = self._format_size(size)
                            total_files += 1
                        except:
                            size_str = "?"

                    # 获取修改时间
                    try:
                        mtime = entry.stat().st_mtime
                        mtime_str = self._format_time(mtime)
                    except:
                        mtime_str = "?"

                    # 使用正斜杠作为路径分隔符（跨平台兼容）
                    relative_path = self._display_path(entry)

                    entries.append({
                        "name": name,
                        "type": "directory" if is_dir else "file",
                        "size": size_str,
                        "mtime": mtime_str,
                        "path": relative_path
                    })
                except Exception as e:
                    # 跳过无法访问的条目
                    continue

            # 构建输出文本
            if not entries:
                text = f"目录 '{path}' 为空"
            else:
                lines = [f"目录 '{path}' 包含 {total_files} 个文件，{total_dirs} 个目录：\n"]
                for entry in entries:
                    type_icon = "📁" if entry["type"] == "directory" else "📄"
                    lines.append(f"{type_icon} {entry['name']:<40} {entry['size']:>10} {entry['mtime']}")
                text = "\n".join(lines)

            return ToolResponse.success(
                text=text,
                data={
                    "path": path,
                    "entries": entries,
                    "total_files": total_files,
                    "total_dirs": total_dirs,
                    "is_directory": True
                }
            )
        except PermissionError:
            return ToolResponse.error(
                code=ToolErrorCode.ACCESS_DENIED,
                message=f"无权访问目录 '{path}'"
            )
        except Exception as e:
            return ToolResponse.error(
                code=ToolErrorCode.INTERNAL_ERROR,
                message=f"列出目录失败：{str(e)}"
            )

    def _format_size(self, size: int) -> str:
        """格式化文件大小"""
        for unit in ['B', 'KB', 'MB', 'GB']:
            if size < 1024.0:
                return f"{size:.1f}{unit}"
            size /= 1024.0
        return f"{size:.1f}TB"

    def _format_time(self, timestamp: float) -> str:
        """格式化时间戳（兼容 Windows 和 Linux）"""
        from datetime import datetime
        dt = datetime.fromtimestamp(timestamp)
        return dt.strftime("%Y-%m-%d %H:%M:%S")


class WriteTool(Tool, _FsTool):
    """文件写入工具

    功能：
    - 创建或覆盖文件（父目录不存在时自动创建）
    - 直接覆盖目标文件，不产生临时文件与备份
    - 继承目标文件原有的 BOM；内容原样写入，不做换行转换
    - 目标不是 UTF-8 文本时拒绝写入
    - 同一路径的写入在进程内串行执行

    参数：
    - path: 文件路径
    - content: 文件内容
    """

    access_kind = "write"
    path_params = ("path",)

    def __init__(
        self,
        project_root: str = ".",
        working_dir: Optional[str] = None,
        registry: Optional['ToolRegistry'] = None,
        policy: Optional[SandboxPolicy] = None,
        policy_provider=None,
        access_guard=None,
    ):
        super().__init__(
            name="Write",
            description="创建或覆盖文件；直接覆盖目标文件，保留原有 BOM",
            expandable=False
        )
        self._init_fs(project_root, working_dir, policy, policy_provider, access_guard)
        self.registry = registry

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="path",
                type="string",
                description="文件路径（相对项目根目录）",
                required=True
            ),
            ToolParameter(
                name="content",
                type="string",
                description="文件内容",
                required=True
            )
        ]

    @_permit_scoped
    def run(self, parameters: Dict[str, Any]) -> ToolResponse:
        """执行文件写入"""
        path = parameters.get("path")
        content = parameters.get("content")

        if not path:
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message="缺少必需参数: path"
            )

        if content is None:
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message="缺少必需参数: content"
            )

        try:
            # 解析并授权写目标（越界返回 ACCESS_DENIED）
            full_path, err = self._prepare_write(path)
            if err:
                return err

            with path_lock(str(full_path)):
                if full_path.exists():
                    try:
                        has_bom, _ = decode_text(full_path.read_bytes())
                    except NotUtf8Text:
                        return ToolResponse.error(
                            code=ToolErrorCode.BINARY_FILE,
                            message=f"文件 '{path}' 不是 UTF-8 文本，无法写入"
                        )
                else:
                    full_path.parent.mkdir(parents=True, exist_ok=True)
                    has_bom = False

                payload = encode_text(content, has_bom)
                full_path.write_bytes(payload)

            return ToolResponse.success(
                text=f"成功写入 {path} ({len(payload)} 字节)",
                data={
                    "written": True,
                    "size_bytes": len(payload)
                }
            )

        except PermissionError:
            return ToolResponse.error(
                code=ToolErrorCode.PERMISSION_DENIED,
                message=f"无权限写入 '{path}'"
            )
        except Exception as e:
            return ToolResponse.error(
                code=ToolErrorCode.INTERNAL_ERROR,
                message=f"写入文件失败：{str(e)}"
            )


class EditTool(Tool, _FsTool):
    """文件编辑工具

    功能：
    - 精确替换文件内容（old_string 必须唯一匹配）
    - 直接覆盖目标文件，不产生临时文件与备份
    - 保留原有 BOM，替换串按文件换行风格对齐
    - 目标不是 UTF-8 文本时拒绝编辑
    - 读-匹配-写全程持路径锁

    参数：
    - path: 文件路径
    - old_string: 要替换的内容（为空时仅用于创建新文件）
    - new_string: 替换后的内容
    """

    access_kind = "write"
    path_params = ("path",)

    def __init__(
        self,
        project_root: str = ".",
        working_dir: Optional[str] = None,
        registry: Optional['ToolRegistry'] = None,
        policy: Optional[SandboxPolicy] = None,
        policy_provider=None,
        access_guard=None,
    ):
        super().__init__(
            name="Edit",
            description="精确替换文件内容；保留原有 BOM 与换行风格",
            expandable=False
        )
        self._init_fs(project_root, working_dir, policy, policy_provider, access_guard)
        self.registry = registry

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="path",
                type="string",
                description="要编辑的文件路径（相对项目根目录）",
                required=True
            ),
            ToolParameter(
                name="old_string",
                type="string",
                description="要替换的内容（必须唯一匹配；为空时仅用于创建新文件）",
                required=True
            ),
            ToolParameter(
                name="new_string",
                type="string",
                description="替换后的内容",
                required=True
            )
        ]

    @_permit_scoped
    def run(self, parameters: Dict[str, Any]) -> ToolResponse:
        """执行文件编辑"""
        path = parameters.get("path")
        old_string = parameters.get("old_string")
        new_string = parameters.get("new_string")

        if not path:
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message="缺少必需参数: path"
            )

        if old_string is None:
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message="缺少必需参数: old_string"
            )

        if new_string is None:
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message="缺少必需参数: new_string"
            )

        try:
            # 解析并授权写目标（越界返回 ACCESS_DENIED）
            full_path, err = self._prepare_write(path)
            if err:
                return err

            # 读-匹配-写全程持锁，避免读到旧内容后覆盖别人的新内容
            with path_lock(str(full_path)):
                exists = full_path.exists()

                if old_string == "":
                    return self._create_with_empty_old(
                        path, full_path, exists, new_string
                    )

                if not exists:
                    return ToolResponse.error(
                        code=ToolErrorCode.NOT_FOUND,
                        message=f"文件 '{path}' 不存在"
                    )

                try:
                    has_bom, content = decode_text(full_path.read_bytes())
                except NotUtf8Text:
                    return ToolResponse.error(
                        code=ToolErrorCode.BINARY_FILE,
                        message=f"文件 '{path}' 不是 UTF-8 文本，无法编辑"
                    )

                newline = detect_newline(content)
                aligned_new = apply_newline(new_string, newline)
                probe = apply_newline(old_string, newline)

                matches = content.count(probe)
                if matches != 1:
                    return ToolResponse.error(
                        code=ToolErrorCode.INVALID_PARAM,
                        message=f"old_string 必须唯一匹配文件内容。找到 {matches} 处匹配。"
                    )

                updated = content.replace(probe, aligned_new, 1)
                payload = encode_text(updated, has_bom)
                full_path.write_bytes(payload)
                changed_bytes = len(aligned_new.encode('utf-8')) - len(probe.encode('utf-8'))

            return ToolResponse.success(
                text=f"成功编辑 {path} (变化 {changed_bytes:+d} 字节)",
                data={
                    "modified": True,
                    "changed_bytes": changed_bytes
                }
            )

        except PermissionError:
            return ToolResponse.error(
                code=ToolErrorCode.PERMISSION_DENIED,
                message=f"无权限编辑 '{path}'"
            )
        except Exception as e:
            return ToolResponse.error(
                code=ToolErrorCode.INTERNAL_ERROR,
                message=f"编辑文件失败：{str(e)}"
            )

    def _create_with_empty_old(self, path, full_path: Path, exists: bool,
                               new_string: str) -> ToolResponse:
        """old_string 为空: 只用于创建新文件, 已存在则拒绝。"""
        if exists:
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message=(
                    f"文件 '{path}' 已存在，old_string 不能为空。"
                    "请给出要替换的原文，或改用 Write 做整文件替换。"
                )
            )
        full_path.parent.mkdir(parents=True, exist_ok=True)
        payload = encode_text(new_string, False)
        full_path.write_bytes(payload)
        return ToolResponse.success(
            text=f"已创建 {path} ({len(payload)} 字节)",
            data={"modified": True, "created": True, "size_bytes": len(payload)}
        )
