# 评审：为前端加入工作区多会话与会话持久化

对照：`docs/sdlc/feat/frontend-session/spec.md`、五张票、`db2d33c5f37c2e576c7610660bb2d316a1e06854..HEAD`（2 个提交，33 个文件）。

## 结论

有条件通过（评审后阻塞项已修复，见文末修复记录）：正常路径和手动验收通过，功能面完整；评审时损坏会话的校验缺口会让打开接口或整个 `/api/state` 返回 500，并在失败后把「当前工作区」留在半切换态，合并前应先修这一处。其余是删除失败路径、兼容分支、文档和测试覆盖的收尾。

## 必须修（阻塞）

- [x] [bug] 结构损坏或带时区时间戳的会话文件未被当作损坏处理（评审后已修） — `agents/web/session.py:285-287,476,494,589`；影响：`history.next_id` 非数字时打开返回 500，`current` 已切到目标工作区而 `_current_session` 仍是旧草稿，下一条消息会被写进旧工作区；`history` 非 dict 被静默当空历史，续聊后覆盖原文；两个会话中任一条 `updated_at` 带时区时 `/api/state` 排序抛 `TypeError`，整个页面和 SSE 都不可用。怎么改：加载时校验 `history` 是 dict 并捕获 `HistoryManager.load_from_dict` 的 `ValidationError`/`ValueError`，按 `SessionCorrupt` 标为不可打开并回 400；把 `self.current = target` 挪到加载与装回都成功之后；`_parse_datetime` 把带时区值统一归一为 naive/UTC。

## 建议修（不阻塞）

- [ ] [bug] 删除工作区会吞掉文件删除失败 — `agents/web/session.py:267`、`agents/web/store.py:101-104`；影响：`rmtree(ignore_errors=True)` 失败仍回 200，索引已移除但会话文件还在，重新添加同一工作区时会话“复活”，与「删除后不可恢复」相悖；怎么改：让删除失败向上抛并回错误，或先删文件成功再移除索引。
- [ ] [bug] 工作区归档键用了展示标签 — `agents/web/session.py:580`、`agents/web/store.py:52`；影响：POSIX 上名为 `a\b` 的工作区被归一成 `a/b` 写入索引，重启时找不到目录，工作区与会话从列表消失；怎么改：`relative_to` 原样作为索引/归档键，反斜杠替换只留在展示层。
- [ ] [quality] 索引解析保留字符串兼容分支 — `agents/web/store.py:35-36`；影响：`save_index` 只写 `{"path": …}`，该分支永不命中，违反 AGENTS.md「不要保留旧格式分支」并会让手工改坏的索引被静默接受；怎么改：删掉字符串分支，只从 dict 取 `path`。
- [ ] [quality] `list_sessions` 用 `except Exception` 吞掉所有解析异常 — `agents/web/store.py:69`；影响：代码笔误（KeyError/TypeError）会被永久标成「文件损坏」，既无堆栈也不失败；怎么改：只捕 `(OSError, ValueError)`，格式问题在 `_meta` 内转成 `ValueError`。
- [ ] [quality] 会话元数据键在四处手写 — `agents/web/store.py:122,133`、`agents/web/session.py:171,497`；影响：`_meta` 有 `created_at`、`_session_meta` 没有，新增字段要同步改四处，漏改会静默取到 `None`；怎么改：由 store 统一定义元数据对象，`session.py` 只消费。
- [ ] [quality] 「是不是命令」有两套正则 — `agents/cli/registry.py:13`、`:17`；影响：改命令语法时 `submit` 的草稿转正与 `_run_worker` 的命令分支可能错开；怎么改：抽一个共用的匹配函数。
- [ ] [quality] 快照里会话列表用绝对路径作 key，工作区却用相对标签 — `agents/web/session.py:136`；影响：同一工作区在快照中出现两套标识，前端要靠 `workspace_paths` 反查；怎么改：会话列表也改用 `_label` 作 key，或明确文档并统一。
- [ ] [quality] 确认框的 Promise 只有一个槽且无未决保护 — `agents/web/static/index.html:338-346`；影响：两个删除动作接连触发时第二次 `askConfirm` 覆盖 `confirmResolve`，第一次 `await` 永远不返回；怎么改：在闭包里保存 resolve，或加「已有未决确认就忽略」的保护。
- [ ] [quality] `version` 与 `workspace` 只写不读 — `agents/web/session.py:200-202`、`agents/web/store.py:47`；影响：看起来有版本兼容策略，实际没有，违反「不做旧数据迁移」；怎么改：删掉，或在 load 中真正校验。
- [ ] [docs] README 仍把已删除的 `session_store.py` 列为 `agents/core/` 现有模块 — `README.md:311`；怎么改：删掉该条，并在自研模块表补 `agents/web/store.py`。
- [ ] [docs] ADR 0004 仍写「本轮不支持多会话」「切换即清空对话历史」 — `docs/adr/0004-web-ui-as-only-entry.md:5`；怎么改：标注被 ADR 0005 取代，或更新冲突句。
- [ ] [test] 损坏会话只测了 JSON 解析失败 — `test/web/test_07_persistence.py:145`；影响：结构损坏（`next_id` 非数字、`history` 非 dict、带时区时间戳）全部漏测，正是本次阻塞 bug 的入口；怎么改：补这三类输入的 400 + 列表 `unopenable` 断言。
- [ ] [test] 保存失败的「下一次整体重写」没有被验证 — `test/web/test_07_persistence.py:189`；影响：用例只断言错误行与内存列表，未恢复 `store.save` 后再跑一轮并检查磁盘全量；怎么改：只让第一次保存失败，随后再发一轮，断言文件里有两轮的 `history` 与 `transcript`。
- [ ] [test] SSE 切换流水的用例绕过了路由与真实 uvicorn — `test/web/test_06_sessions.py:260`；影响：直接调 `_event_stream` 与 `open_session`，`/api/sessions/open` 的事件序列化问题发现不了，与 spec「真实 uvicorn 断言」不符；怎么改：复用 `test_03_chat.py` 的 `live_server`/`read_until`，经 HTTP 打开会话再读快照。
- [ ] [test] 草稿的批准目录、失败落盘、删除当前会话时另有会话等验收点缺测 — `test/web/test_09_runtime_state.py:55`、`test/web/test_07_persistence.py:116`、`test/web/test_08_management.py:66`；影响：票 05「/allow 并入/丢弃」、spec「成功与失败都保存」、票 04「删当前不自动打开别的」都没有断言保护；怎么改：按上述位置补对应场景。
- [ ] [test] 排序、越界工作区、原子替换失败等边界未覆盖 — `test/web/test_06_sessions.py:211`、`test/web/test_07_persistence.py:101,170`；影响：打开会话误刷新排序、索引含 `../outside`、`os.replace` 失败留下半截文件都不会被发现；怎么改：补打开后顺序不变、手写越界索引、替换失败后旧文件完整的断言。

## 需求完成度

| 需求 | 结论 | 证据 |
| --- | --- | --- |
| R1 清理旧 `SessionStore`、配置项、保存死代码 | 已实现 | `agents/core/session_store.py` 删除；`agents/core/agent.py:93-99`、`agents/agent/react_agent.py:111-120`；`Config` 序列化已无相关键 |
| R2 点工作区展开并进草稿、行右 `+`、草稿不进列表 | 已实现 | `agents/web/session.py:228-252`、`agents/web/static/index.html:166-238`；`test_06_sessions.py:108` |
| R3 首条聊天建会话、标题折叠/30 字、最近活动倒序 | 已实现 | `session.py:399-412,492-503,598-605`；`test_06_sessions.py:119,133,211` |
| R4 打开历史会话切工作区、显示流水、装回记录续聊 | 已实现 | `session.py:272-295`；`test_06_sessions.py:157,182` |
| R5 用户输入入流水、命令不建会话、草稿命令输出并入/丢弃 | 已实现 | `session.py:354-357`、`agents/cli/registry.py:12-15`；`test_06_sessions.py:142`、`test_09_runtime_state.py:55,70` |
| R6 运行中新建/切换/改名/删除/工作区操作返回 409 | 已实现 | `session.py:510-512` 及各入口；`test_06_sessions.py:230`、`test_08_management.py:133`（删工作区未测） |
| R7 切换会话推快照、刷新/多标签同状态 | 已实现 | `agents/web/app.py:111-133`、`session.py:584-586`；`test_06_sessions.py:260`（绕过了路由） |
| R8 每轮结束保存原始记录与流水，重启可续聊 | 已实现 | `session.py:363-381,183-208`；`test_07_persistence.py:31,116`（失败路径未测） |
| R9 `memory/sessions` 索引+每会话文件、稳定键、原子替换 | 已实现 | `agents/web/store.py:19-23,52-54,107-119`、`session.py:210-225,254-269`；`test_07_persistence.py:77,101` |
| R10 重启恢复工作区/会话/标题/时间/流水，不自动打开 | 已实现 | `session.py:149-168`、`index.html:240-252`；`test_07_persistence.py:116` |
| R11 失效/越界工作区跳过、保留索引与会话 | 已实现 | `session.py:149-168`；`test_07_persistence.py:170`（越界未测） |
| R12 损坏会话标不可打开、点击报错、不影响其他 | 做了一半 | `store.py:56-73,133-143`、`session.py:278-279,467-474`；仅覆盖 JSON 解析失败，结构/时区损坏见阻塞项 |
| R13 保存失败输出错误行、内存不丢、下次整体重写 | 已实现 | `session.py:188-197`；`test_07_persistence.py:189`（未验证重写） |
| R14 内联改名、空标题拒绝、改名固定、立即落盘 | 已实现 | `session.py:297-318`、`index.html:307-337`；`test_08_management.py:37,56,164` |
| R15 删除会话确认、列表/磁盘移除、删当前回草稿、损坏可删 | 已实现 | `session.py:320-341`、`index.html:294-306`；`test_08_management.py:66,97` |
| R16 删除工作区二次确认、移除索引并删会话 | 已实现 | `session.py:254-269`、`index.html:284-293`；`test_08_management.py:117`（删除失败未测） |
| R17 mode/`allow` 按会话隔离、切回生效、草稿归入/丢弃、重启默认 | 已实现 | `session.py:446-465,198-208`；`test_09_runtime_state.py:25,55,70,82` |
| R18 开发阶段不保留旧会话格式兼容分支 | 做了一半 | `store.py:35-36` 保留了字符串索引分支 |
| R19 仓库中没有旧会话存储模块的引用 | 做了一半 | 代码无引用，`README.md:311` 仍列出 |
| R20 未越界实现「不在范围」项 | 已实现 | 仓库无消息编辑/搜索/Markdown/移动会话/鉴权/旧数据迁移 |
| R21 用户故事 1–7 | 已实现 | 由 R2–R17 覆盖；前端交互按 spec 手动验收 |

## 已核对，不成立

- 「`confirmResolve` 声明在使用之后」本身不是运行时错误，脚本初始化完成后才会点击；真实问题是缺少未决确认保护，已降为建议。
- 「打开会话会改变排序」不成立：`open_session` 不写 `updated_at`，缺的是测试断言，不是代码问题。
- 「保存失败后下一次不会整体重写」不成立：`_persist_session` 每次写全量 payload；缺的是重试测试。
- 「删除会话测试用 `SessionCorrupt` 无法区分文件消失与损坏」属实是测试弱点，但实现用的是 `Path.unlink`；不单列为代码 bug。
- 「单个带时区的 `updated_at` 就会让排序报错」只在同工作区至少两个会话时触发；结论保留，范围收窄。

## 怎么验证

```bash
python -m pytest test/web -q
python -m pytest test --ignore=test/sandbox -q
```

手工复现损坏路径：在 `memory/sessions/<工作区哈希>/<会话 id>.json` 中把 `history.next_id` 改成字符串、把 `history` 改成 `[]`，或把两个会话之一的 `updated_at` 改成带 `+08:00` 的值，然后重启并依次调 `/api/sessions/open`、`/api/state`。删除失败路径：`chmod 0555` 会话目录后删工作区，再 `chmod 0755` 重加。

## 未覆盖

- 前端 DOM 交互没有自动化，按 spec 仍为手动验收；本次未在浏览器里复跑展开、改名、确认框。
- `test/sandbox` 的 26 个用例因当前环境无法创建 `/home/lyd/sandbox-home-*` 报 `PermissionError`，未纳入结论。
- `WebSession` 已到 611 行，是否拆出 `SessionManager` 属于判断题，留给后续决定。
- ADR 0004 与五张票的状态更新未做，属文档收尾。


## 修复记录（评审后）

- 阻塞项已处理：`agents/web/session.py` 现在在切换 `current` 之前校验并装回历史；`history` 非 dict、`next_id` 非法或消息结构不可加载时按 `SessionCorrupt` 标为不可打开并回 400；`_parse_datetime` 把带时区时间戳归一为本地 naive，排序不再混用 aware/naive。
- 回归测试：`test/web/test_07_persistence.py` 新增结构损坏、非 dict history、双会话时区时间戳三个用例。
- 验证：`python -m pytest test/web -q` → 88 passed；`python -m pytest test --ignore=test/sandbox -q` → 597 passed；`python -m pytest test -q` → 633 passed，26 个 `test/sandbox` 环境错误（创建 `/home/lyd/sandbox-home-*` 被拒）。
- 其余「建议修」项未处理，仍按上文保留。
