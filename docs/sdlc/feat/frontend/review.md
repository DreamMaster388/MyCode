# 评审：把终端 REPL 换成浏览器前端（工作区选择 + 对话流式输出）

对照：spec `docs/sdlc/feat/frontend/spec.md`、五张票、`85bc85f..HEAD` 的 diff（2 个提交，24 个文件）。

## 结论

有条件通过：方向没问题，五张票的行为基本落地，但存在 5 个阻塞项，都能落到几行代码或一条缺失测试上——其中「SSE 快照/游标竞态丢输出」与「运行期输出漏到终端」两条直接违反本分支自己写下的规格，修完即可合。

复核（2026-12-01）：5 个阻塞项已全部修复并验证，见各条末尾「已修」；11 条建议未处理。

## 必须修（阻塞）

- [x] [bug] 浏览器标签页连着 `/api/stream` 时，按一次 Ctrl+C 进程不退出，要按第二次才退 — `main.py:67`；影响：用户以为卡死，且第一次关停时 `finally: session.shutdown()` 不执行，trace 文件不收尾。已复现：起服务后 `curl -sN .../api/stream &`，`kill -INT` 后 5 秒仍存活。怎么改：`uvicorn.run(..., timeout_graceful_shutdown=3)`，或让 `_event_stream` 在会话进入关闭态时 `return`。已修：`main.py:69` 加 `timeout_graceful_shutdown=3`；验证：连 SSE 后一次 `kill -INT`，5 秒内退出。
- [x] [bug] 新连接的快照与增量游标不在同一临界区，快照期间写入的输出永久丢失 — `agents/web/app.py:84-87`；影响：刷新或新开标签时缺一段输出，「各标签内容一致」不成立；切换工作区落在窗口内时页面会停在旧工作区；`test_03` 的增量用例因此间歇超时。已复现：快照发出后追加一块，后续 0.3s 内收不到任何帧。怎么改：给 `OutputBuffer` 加一个持锁返回 `(全量, seq, epoch)` 的方法，连同 `state_version` 一起在首次 `yield` 之前取好。已修：新增 `OutputBuffer.snapshot_with_cursor()`，`_event_stream` 先取游标再发快照，epoch 分支复用同一份文本；验证：`test_stream_snapshot_cursor_has_no_gap`。
- [x] [bug] 运行期异常的错误行写在捕获作用域之外，只进终端、不进浏览器 — `agents/web/session.py:146`；影响：`stream_run` 抛错时对话区没有任何提示，输入框恢复但用户不知道发生了什么，同时破坏「启动横幅之后终端不再输出」。怎么改：把这行 `print` 移进 `with capture_output(...)`，或直接改成 `self.buffer.append(...)`。已修：改为 `self.buffer.append(f"\n[错误] {exc}\n")`；验证：`test_run_exception_is_reported_to_browser_not_terminal`。
- [x] [bug] 每次「新增工作区」都会往终端打 6 行 `✅ 工具 '...' 已注册。` — `agents/web/session.py:219`（`build_agent` 里 `ToolRegistry.register_tool` 的打印）；影响：直接违反本轮明确要求「启动后 shell 不再有任何输出」，经 SSH 使用时每选一次工作区就刷一次屏。已复现：选中工作区后进程退出，日志从 311 字节涨到 498 字节，多出的正是这 6 行。怎么改：把 `self._new_agent(target)` 包进丢弃型 sink（不要写进对话缓冲，否则会变成聊天区噪声）。已修：新增 `suppress_output()`，`_build_agent` 在它内部构造，trace 收尾同样改用它；验证：`test_build_output_does_not_reach_terminal_or_buffer`，实机选工作区后终端仍是 7 行横幅。
- [x] [bug] agent 构造失败时把 `current` 改成新工作区、agent 仍指向旧工作区（首次为 `None`），接口 500 且终端无任何日志 — `agents/web/session.py:212`；影响：后续消息会在旧沙箱根里跑（可写根、工具基准、bash cwd 全部对不上），且因 `log_level="critical"` 用户看不到原因。已复现：去掉 `LLM_MODEL_ID` 后调 `add_workspace("proj")`，异常抛出后 `current` 已变、`agent` 为 `None`。怎么改：先构造新 agent，成功后再改 `current/agent` 并清缓冲，失败时回滚并返回带 `detail` 的错误。已修：`add_workspace` 先 `_build_agent` 再落状态，失败抛 `AgentBuildError` 由 `_translate` 映射 500 并带 `detail`；验证：`test_build_failure_keeps_previous_state`，以及清空 LLM 环境变量后 `add_workspace` 状态保持 `[] / None / None`。

## 建议修（不阻塞）

- [ ] [需求] 切换工作区没有任何「当前对话会作废」的提示 — `agents/web/static/index.html:150`；影响：spec 用户故事 3「在切换工作区前明确知道当前对话会作废」没有落到行为上。怎么改：`selectWorkspace` 在已有当前工作区且目标不同时弹一次确认；或者把这条用户故事从 spec 删掉，二选一。
- [ ] [bug] 非法路径返回 500 而不是 400 — `agents/web/tree.py:37`、`agents/web/session.py:179`；影响：`?path=a%00b` 触发 `ValueError: embedded null byte`，软链环触发 `RuntimeError`，`_translate` 都不认。已复现：两者实测 500。怎么改：两处 `resolve()` 改捕 `(OSError, ValueError, RuntimeError)` 并转成 `TreeError`/`WorkspaceError`。
- [ ] [bug] 无读权限的目录仍出现在选择器里 — `agents/web/tree.py:54-58`；影响：与 spec「权限不足的目录跳过而不报错」不符，点开只会显示「（无子目录）」。已复现：`chmod 000` 的目录出现在 `/api/tree` 的 children 里。怎么改：对候选目录补 `os.access(entry.path, os.R_OK | os.X_OK)` 判断，并加一条用例。
- [ ] [bug] 提交失败时用户输入被清空 — `agents/web/static/index.html:248`；影响：连续两次 Enter 或另一标签页正在运行，第二条消息丢失，只剩一行「[请求失败] 正在运行」。怎么改：失败时把 `text` 回填输入框，并在提交时先本地置灰。
- [ ] [质量] 工作区用两个平行数组表达 — `agents/web/session.py:88`、`agents/web/static/index.html:118`；影响：`workspaces` 与 `workspace_paths` 必须同序等长，任一侧增删就会名字配错路径。怎么改：返回 `[{label, path}]` 对象数组。
- [ ] [测试] 增量用例守不住「陆续出现」 — `test/web/test_03_chat.py:222`；影响：收到 snapshot 即放行替身，即使服务端把输出攒到结束再发也能通过。怎么改：先断言 run 结束前已收到第一条 `text`，再放行 gate 断言第二条。
- [ ] [测试] 默认构造路径零覆盖 — `test/web/test_05_approval.py:78`；影响：所有用例都注入自造 builder，`build_agent` 漏传 `approval_handler` 时测试仍全绿（本报告阻塞 4 就是这么漏掉的）。怎么改：monkeypatch 掉 `HelloAgentsLLM`，用默认 builder 建会话并断言 `mode_guard.approval_handler` 是 `WebApprovalHandler`。
- [ ] [质量] 文档自相矛盾 — `docs/sdlc/feat/frontend/issues/03-chat-and-output-stream.md:3`、`:11` 仍写「终端同时保留输出」，`docs/sdlc/feat/frontend/spec.md:55` 写「非法回退」而同文件 `:24` 写「报错退出」；影响：验收会照旧口径判失败。怎么改：三处改成与现实现一致的表述。
- [ ] [质量] 注释与实现相反 — `agents/web/approval.py:14` 说「终端同时保留」，实现是只进缓冲；怎么改：改注释。
- [ ] [质量] 端口检查有两套路径 — `main.py:54` 预检与 `main.py:67` uvicorn 绑定各一套文案与退出码；怎么改：留 uvicorn 一条，统一提示。同理 `agents/__main__.py:5` 仍是裸 `main()`，`python -m agents` 启动失败时退出码是 0 而不是 2。
- [ ] [质量] trace 收尾输出会短暂进入对话缓冲 — `agents/web/session.py:238`；影响：切换瞬间建连的标签页可能看到「✅ Trace 已保存」，随后被清空。怎么改：收尾用丢弃型 sink 而不是 `self.buffer`。

## 需求完成度

| 需求 | 结论 | 证据 |
| --- | --- | --- |
| R1 浏览器对话、可经 SSH 隧道使用 | 已实现 | `main.py:59-62`、`agents/web/config.py:7` |
| R2 只能从启动目录子目录选工作区 | 已实现 | `agents/web/session.py:172-191` |
| R3 切换前知道当前对话会作废 | 做了一半 | 无提示或确认，见建议第 1 条 |
| R4 实时看到 agent 输出 | 已实现 | `agents/web/app.py:82-101` |
| R5 输入框执行 `/mode`、`/allow` | 已实现 | `agents/web/session.py:142-144`、`test_04` |
| R6 运行中禁止再次提交 | 已实现 | `agents/web/session.py:127-133`、`test_03:254` |
| R7 只绑回环、端口优先级、非法/占用退出、不开浏览器、打印 `ssh -L` | 已实现 | `agents/web/config.py:26-58`、`test_01` |
| R8 单文件页面同源返回、纯文本 | 已实现 | `agents/web/app.py:32-34`、`index.html` |
| R9 刷新/新标签先回放再增量、各标签一致 | 做了一半 | 竞态丢帧，阻塞第 2 条 |
| R10 工作区语义（自身/越界/非目录拒绝、内存态、可移除、单当前） | 已实现 | `agents/web/session.py:99-119,172-191`、`test_02` |
| R11 切换重建 agent 并清空历史/缓冲/批准目录 | 已实现 | `agents/web/session.py:210-222`；构造失败的不一致见阻塞第 5 条 |
| R12 选择器逐层、跳过规则、隐藏标注、无权限跳过 | 做了一半 | `agents/web/tree.py:54` 未跳过无权限目录 |
| R13 捕获覆盖全部应用输出、顺序原样、终端静默 | 做了一半 | 异常行与注册行仍落终端，阻塞第 3、4 条 |
| R14 `/mode`、`/allow` 复用现有行为、不新增命令 | 已实现 | `agents/web/session.py:250-254`、`test_04` |
| R15 web 审批一律拒绝并输出拒绝说明、不读 stdin | 已实现 | `agents/web/approval.py`、`test_05` |
| R16 trace 提示既不进浏览器也不进终端 | 做了一半 | `agents/web/session.py:238` 短暂进缓冲 |

## 已核对，不成立

- 「`since()` 的 epoch 分支是死分支」：与阻塞第 2 条是同一处，修法一并覆盖，不单列。
- 「左侧工作区与对话区都应禁用」：票 01 的措辞问题，左侧「新增工作区」必须可点，属文档表述，不计为缺陷。
- 质量轴的类型标注、中间人、`mode_guard` 访问口径等判断题：未采纳，属风格偏好。

## 怎么验证

```bash
python3 -m pytest test/web -q      # 期望 51 passed（阻塞 2 修复前该文件会间歇超时）
python3 -m pytest test -q          # 预期 621 passed；1 个 test/sandbox 失败是环境问题（~/.gitconfig 不在 landlock 可读根）

# 复现阻塞 1：SSE 连接下 Ctrl+C
python3 main.py --port 8801 & curl -sN http://127.0.0.1:8801/api/stream & kill -INT <server-pid>

# 复现阻塞 4：选一次工作区后看终端
python3 main.py --port 8802 > /tmp/s.log 2>&1 &
curl -X POST -H 'Content-Type: application/json' -d '{"path":"<仓库内某子目录>"}' http://127.0.0.1:8802/api/workspaces
# 丢弃进程后 wc -c /tmp/s.log，多出 6 行「工具已注册」
```

## 未覆盖

- 浏览器端 JavaScript 没有自动化测试，只做了 `node --check` 与手工冒烟。
- 真实 SSH 隧道、真实模型的长任务行为未回归（只跑过一次短对话与一次拒绝路径）。
- 基线用 `develop`（`origin/develop` 同一提交）；`master` 与 `origin/master` 分叉较远，未按它们审。
