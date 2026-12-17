# 评审：文件写工具改为直接覆盖 + 路径锁，保 BOM 与换行，删备份/乐观锁/批量编辑

对照：`spec.md`、`issues/01-04`、`99b397e...HEAD` 的 diff（2 个提交，20 个文件，+841/−443）。

## 结论

有条件通过：直接覆盖、路径锁、BOM/换行保真、拒绝非 UTF-8、删除备份与 MultiEdit 均按 spec 落地，`test/tools` 67 条全过。但 Read 有两处行为回归：按 `str.splitlines` 切行会多切行、并发写时能读到半截内容。两处改法都很小，修完即可合；混合行尾编辑等列为建议项。

## 必须修（阻塞）

- [ ] [bug] Read 改用 `str.splitlines(keepends=True)` 切行，含 `\f`、`\v`、`\x85`、`\u2028` 等字符的文件行数变多 — `agents/tools/builtin/file_tools.py:139`；影响：`total_lines` 与 `offset/limit` 的分页结果和改动前不同（实测 `def a():\n    pass\n\x0c\ndef b():...` 由旧实现 5 行变 6 行，`offset` 之后整体错位），违反票 01「行偏移…均不变」；怎么改：换成只把 `\r\n`/`\r`/`\n` 当行尾且保留原行尾的实现（如 `io.StringIO(text).readlines()`），补一条含 `\x0c` 文件按 `offset` 读取的用例。
- [ ] [bug] 并发写同一文件时 Read 会读到空或半截内容，甚至对合法 UTF-8 误报 `BINARY_FILE` — `agents/tools/builtin/file_tools.py:131-139`（`ReadTool.run` 未取 `path_lock`，而 Write/Edit 是先截断再写）；影响：实测一边循环 Write 1.5MB、一边 Read 200 次，155 次拿到空/半截；模型据空内容判断文件为空、再整文件 Write 就会丢原内容，旧实现的临时文件 + rename 不会暴露中间态；怎么改：让 `ReadTool` 的 `read_bytes()` 也在 `path_lock(str(full_path))` 内执行，并补「写读并发不返回半截、不误报 BINARY_FILE」的用例；若确定接受该取舍，把它写进 ADR/已知限制并同样补用例。

## 建议修（不阻塞）

- [ ] [bug] 混合行尾文件多行 Edit 报「找到 0 处匹配」 — `agents/tools/builtin/file_tools.py:489-491`；影响：文件只要含一处 `\r\n`，`detect_newline` 就判整文件为 CRLF，LF 写的 `old_string` 被整体转成 CRLF 再匹配；实测 `b"alpha\nbeta\ngamma\r\ndelta\n"` 编辑 `alpha\nbeta` 失败，尽管该串在文件中唯一存在；怎么改：先按原文精确匹配，匹配不上再用另一种行尾重试（或按命中位置所在行的行尾对齐），补混合行尾用例。
- [ ] [bug] 双 BOM 文件 Edit 会吞掉第二个 BOM — `agents/tools/builtin/text_io.py:41`；影响：`decode_text` 只剥一个 `U+FEFF`，`encode_text` 却用 `lstrip(BOM)` 去掉所有前导 `U+FEFF`；实测 `b"\xef\xbb\xbf\xef\xbb\xbfabc\n"` 把 `abc` 改成 `abd` 后剩 `b"\xef\xbb\xbfabd\n"`，未命中的字符被删；怎么改：用 `removeprefix(BOM)` 只去一个，或把「避免重复 BOM」移到 Write 组织 payload 处；顺带删掉 `text_io.py:33-35` 不可达的 `U+FEFF` 兜底分支（UTF-8 下以 `U+FEFF` 开头的文本字节必然以 `EF BB BF` 开头）。
- [ ] [需求] Read 返回文本仍报「N 字节」，且该值按剥掉 BOM 后的文本长度计算 — `agents/tools/builtin/file_tools.py:149-152`；影响：票 01 要求「读工具不再输出修改时间与字节数元数据」，带 BOM 的 9 字节文件会报成 6 字节，字段删了文案却换了口径继续报同一个名字；怎么改：删掉摘要里的字节数，或改用 `full_path.stat().st_size`。
- [ ] [质量] ReadTool 的类文档与对外 description 仍承诺 mtime/size 缓存，`registry` 参数已无消费者 — `agents/tools/builtin/file_tools.py:48-49`、`:72`、`:65/:76`、`:288/:299`、`:400/:411`；影响：description 会进模型可见 schema，且没有任何调用方再传 `registry`；怎么改：删掉「自动获取文件元数据」「元数据缓存」表述与三个构造函数的 `registry` 参数/`self.registry`，同步删 `TYPE_CHECKING` 导入。
- [ ] [质量] `_permit_scoped` 已退化成空装饰器（只 `return run(...)`），仍套在 Read/Write/Edit/Grep/Glob 上 — `agents/tools/builtin/fs_access.py:44`；影响：票 04 要求「调用作用域清理一并去掉」，保留这个名字会让读者以为还有一次性许可；怎么改：删装饰器及 `file_tools.py:102/317/435`、`grep_tool.py:44`、`glob_tool.py:41` 的使用与 import。
- [ ] [测试] 并发用例无法发现锁缺失 — `test/tools/test_file_write_edit.py:128-148`、`:237-258`；影响：把 `path_lock` 换成空上下文后两条用例仍通过（三线程各写 20000 字节，单次 `write()` 落盘后终态必是某个完整 payload；写+编辑用例允许未写入的初始 `"x"*100` 并丢弃全部返回）；怎么改：加一条能观察丢更新的用例——多线程各 Edit 文件里一个独立 token（如 `tok00`→`TOK00`），`Barrier` 同时起跑，断言所有 token 都被替换；交替用例只允许两种完整结果并断言错误码。
- [ ] [测试] 缺 Edit「匹配 0 次」用例 — `test/tools/test_file_write_edit.py:207`；影响：票 03 要求「替换串出现 0 次或多次时报错并给出匹配次数」，seam 也点名「0 次与多次」，现在只测了 2 次；怎么改：补 `old_string="nope"` 用例，断言 `INVALID_PARAM`、消息含 `0`、磁盘字节不变。
- [ ] [测试] 新测试复制了审批脚本与夹具，未按 spec「复用现有 sandbox 夹具与审批脚本」 — `test/tools/test_file_mechanism_cleanup.py:26`；影响：`ScriptedHandler`、`sandbox`、`_policy`、`_guard`、`_tool` 在 `test_tool_approval.py` 已有一份，审批脚本改一处要同步两份；怎么改：提到 `test/tools/conftest.py` 复用。
- [ ] [质量] GLOSSARY 引用了未定义的术语 — `GLOSSARY.md:259`；影响：「原子写（已废弃）」让读者改查「路径锁」与「文本保真」，词表里只有「BOM 保真」「换行风格」，查不到「文本保真」；怎么改：补「文本保真」词条（严格 UTF-8 + BOM 保真 + 换行风格），或把该句改成引这两个已有词条。

## 需求完成度

| 需求 | 结论 | 证据 |
| --- | --- | --- |
| 01-R1 读带 BOM 文件内容不含 BOM，其余内容不变 | 已实现 | `file_tools.py:132-139`；`test_read_strips_bom` |
| 01-R2 无 BOM 文件行为一致（内容/行偏移/目录列表） | 做了一半 | 目录列表未改（`file_tools.py:173-249`）；行偏移被 `splitlines` 改变（见必须修第 1 条）；CRLF 文件现在返回 `\r\n` 而旧实现归一为 `\n`，是否算「内容不变」待人工确认 |
| 01-R3 非 UTF-8 返回 `BINARY_FILE`，不猜编码 | 已实现 | `file_tools.py:134-138`；`test_read_non_utf8_rejected` |
| 01-R4 不存在/目录/越界行为不变 | 已实现 | `file_tools.py:121-129`；`test_read_approved_directory_lists_entries`、`test_read_outside_denied_with_marker` |
| 01-R5 不再回写元数据，字段与注册表接口移除 | 做了一半 | data 字段已删、注册表接口已删（`test_registry_has_no_read_metadata_channel`）；摘要仍报字节数、description 仍称缓存（见建议修「Read 返回文本仍报 N 字节」「ReadTool 的类文档…」） |
| 01-R6 seam 覆盖读边界 | 已实现 | `test_file_text.py:29-77`；目录/越界复用 `test_read_auth.py` |
| 02-R1 新建建父目录，内容逐字节一致 | 已实现 | `file_tools.py:350-355`；`test_write_creates_missing_parent` |
| 02-R2 有 BOM 保留、无 BOM 不增、内容自带 BOM 按内容写 | 已实现 | `file_tools.py:341-355`、`text_io.py:39-43`；前两项有测试，「内容自带 BOM」缺专项测试 |
| 02-R3 已有 CRLF 文件原样写入，不做转换 | 已实现 | `file_tools.py:355`；`test_write_keeps_lf_when_file_is_crlf` |
| 02-R4 写非 UTF-8 返回 `BINARY_FILE`，磁盘不变 | 已实现 | `file_tools.py:342-349`；`test_write_rejects_non_utf8_target` |
| 02-R5 无临时文件、无备份、结果无备份字段 | 已实现 | `file_tools.py:355-363`；`test_write_leaves_no_temp_file`、`test_write_makes_no_backup` |
| 02-R6 不再收 mtime、不产生冲突、多传忽略 | 已实现 | `file_tools.py:301-321`；`test_write_ignores_mtime_parameter` |
| 02-R7 同路径并发写串行，不出现拼接 | 已实现 | `file_tools.py:341`、`path_lock.py:12-33`；测试无法发现锁缺失（见建议修「并发用例无法发现锁缺失」） |
| 02-R8 路径解析、围栏、外部审批不变 | 已实现 | `fs_access.py:126-163`；`test_write_outside_denied`、`test_write_once_approved_then_asks_again`、`test_write_always_approved_for_later_calls` |
| 02-R9 seam 覆盖新建/BOM/CRLF/非 UTF-8/并发/越界/审批外部 | 已实现 | `test_file_write_edit.py:43-160`、`test_file_mechanism_cleanup.py:80-104` |
| 03-R1 CRLF 单行编辑只变该行 | 已实现 | `file_tools.py:489-502`；`test_edit_single_line_in_crlf_file` 断言整文件字节 |
| 03-R2 LF 替换串在 CRLF 文件可匹配，LF 文件不变 | 已实现 | `text_io.py:51-55`、`file_tools.py:490-491`；`test_edit_accepts_lf_old_string_in_crlf_file`；混合行尾例外见建议修「混合行尾文件多行 Edit…」 |
| 03-R3 编辑后 BOM 仍在，替换串不含 BOM 也能匹配 | 已实现 | `file_tools.py:482/501`；`test_edit_restores_bom` |
| 03-R4 编辑非 UTF-8 返回 `BINARY_FILE`，磁盘不变 | 已实现 | `file_tools.py:481-487`；`test_edit_rejects_non_utf8` |
| 03-R5 0 次或多次报错并给次数，文件不改 | 做了一半 | 实现 `file_tools.py:493-498`；多次有测试，0 次缺用例（见建议修「缺 Edit 匹配 0 次用例」） |
| 03-R6 空 `old_string`：存在报错提示 Write，不存在则创建 | 已实现 | `file_tools.py:470-473/524-540`；`test_edit_empty_old_string_*`（未断言提示含 `Write`） |
| 03-R7 无备份、不收 mtime、结果无备份路径字段 | 已实现 | `file_tools.py:413-433/505-511`；无专项断言 |
| 03-R8 与 Write 并发操作同一路径串行 | 已实现 | 共用 `path_lock`（`file_tools.py:467/341`）；用例较弱（见建议修「并发用例无法发现锁缺失」） |
| 03-R9 越界/外部审批行为不变 | 已实现 | `test_edit_denied_outside`、`test_edit_once_allows_write` |
| 03-R10 seam 覆盖编辑各边界（含 0 次与多次） | 做了一半 | 其余已覆盖；0 次缺用例（见建议修「缺 Edit 匹配 0 次用例」） |
| 04-R1 MultiEdit 及导出移除，清单无该工具 | 已实现 | `builtin/__init__.py:15`；`test_builtin_package_has_no_multiedit`；README 已同步 |
| 04-R2 调 MultiEdit 按未知工具处理 | 已实现 | `registry.py:239-245`；`test_multiedit_name_is_unknown_tool` 对任意未注册名都成立，起不到回归作用 |
| 04-R3 无二次围栏/一次性许可/临时与备份字段 | 做了一半 | `AccessPermit`、`_authorize_derived`、`_backup_file` 已删；`_permit_scoped` 空壳残留（见建议修「`_permit_scoped` 已退化成空装饰器…」） |
| 04-R4 外部审批三档行为不变 | 已实现 | `fs_access.py:152-163`；拒绝/ONCE/ALWAYS 用例齐全（拒绝用例未断言 `ACCESS_DENIED` code） |
| 04-R5 现有用例全过，只改备份/临时断言 | 已实现 | `pytest test/tools` 67 passed；改动见 `test_read_auth.py`、`test_tool_approval.py`、`test_15_choice.py` |
| 04-R6 seam 覆盖注册清单与审批三档 | 已实现 | `test_file_mechanism_cleanup.py:52-117` |

## 已核对，不成立

- `agents/tools/errors.py:22/34` 的 `BINARY_FILE`/`CONFLICT` 注释过时：只影响注释措辞，`CONFLICT` 按 spec 有意保留，不单列。
- `probe` 命名、`_create_with_empty_old` 的 `exists` 冗余参数：判断题，不影响行为，不单列。
- `test_15_choice.py` 删除 MultiEdit 用例：工具已删，属必要修改，不是削弱断言。
- `test_read_auth.py` 把 `.backups` 断言改成「不存在」：与 spec「不再产生备份」一致，不是降低标准。

## 怎么验证

```bash
cd /home/lyd/code/MyCode
/home/lyd/anaconda3/envs/agent_env/bin/python -m pytest test/tools test/web/test_15_choice.py -q

# 必须修第 1 条：含 \x0c 的文件行数应与 open().readlines() 一致（当前 6 vs 5）
/home/lyd/anaconda3/envs/agent_env/bin/python - <<'PY'
import tempfile
from pathlib import Path
from agents.fs import SandboxMode, build_policy
from agents.tools.builtin import ReadTool
ws = Path(tempfile.mkdtemp()); pol = build_policy(SandboxMode.WORKSPACE_WRITE, str(ws))
(ws / "a.py").write_bytes(b"def a():\n    pass\n\x0c\ndef b():\n    pass\n")
r = ReadTool(project_root=str(ws), policy=pol).run({"path": "a.py"})
print("Read total_lines:", r.data["total_lines"],
      "old:", len(open(ws / "a.py", encoding="utf-8").readlines()))
PY

# 必须修第 2 条：一边写一边读，Read 会返回 0 字节（旧实现不会）
/home/lyd/anaconda3/envs/agent_env/bin/python - <<'PY'
import tempfile, threading
from pathlib import Path
from agents.fs import SandboxMode, build_policy
from agents.tools.builtin import ReadTool, WriteTool
ws = Path(tempfile.mkdtemp()); pol = build_policy(SandboxMode.WORKSPACE_WRITE, str(ws))
(ws / "a.txt").write_bytes(b"x")
r = ReadTool(project_root=str(ws), policy=pol); w = WriteTool(project_root=str(ws), policy=pol)
bad, stop = [], False
def reader():
    while not stop:
        n = len(r.run({"path": "a.txt"}).data["content"])
        if n not in (1, 5_000_000):
            bad.append(n)
t = threading.Thread(target=reader); t.start()
for _ in range(30):
    w.run({"path": "a.txt", "content": "y" * 5_000_000})
stop = True; t.join()
print("torn reads:", len(bad), bad[:5])
PY

# 建议修第 1 条：混合行尾文件编辑（当前返回「找到 0 处匹配」）
/home/lyd/anaconda3/envs/agent_env/bin/python - <<'PY'
import tempfile
from pathlib import Path
from agents.fs import SandboxMode, build_policy
from agents.tools.builtin import EditTool
ws = Path(tempfile.mkdtemp()); pol = build_policy(SandboxMode.WORKSPACE_WRITE, str(ws))
(ws / "mix.txt").write_bytes(b"alpha\nbeta\ngamma\r\ndelta\n")
r = EditTool(project_root=str(ws), policy=pol).run(
    {"path": "mix.txt", "old_string": "alpha\nbeta", "new_string": "ALPHA\nBETA"})
print(r.status, r.text)
PY
```

## 未覆盖

- 硬链接：`os.path.realpath` 不统一硬链接，同一 inode 的两个路径会拿到两把不同的锁；大小写不敏感文件系统上的同名文件同理。本分支未测，规格写的是「按目标实路径」，这条需要人工拍板是否接受。
- 掉电/进程被杀后的完整性、跨进程并发、权限位与属主：spec 已明确不在范围，未审。
- Read 对 CRLF 文件返回 `\r\n`（旧实现返回 `\n`）是否为预期行为，规格没有明说，建议在 spec 或 ADR 补一句。
