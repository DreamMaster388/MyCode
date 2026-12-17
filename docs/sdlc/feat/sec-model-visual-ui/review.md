# 评审：前端模式切换与权限路径面板

对照：spec、4 张票、`origin/develop`（8690258）..`34e3a3f` 的 diff（2 个提交，26 个文件）。

## 结论

通过：原四条阻塞项已修复，剩余建议修不阻塞合并。模式、权限、会话隔离、命令移除和 DenyAll 主路径都完整，未发现方向性错误。

## 已修复（原阻塞）

- [x] [测试] 写权限的 SSE 与草稿转正/丢弃没有测试 — `test/web/test_14_write_permissions.py`；已补 `test_draft_write_permission_carries_into_created_session`、`test_abandoned_draft_write_permission_is_discarded` 和 `test_add_write_permission_emits_state_event`。
- [x] [测试] `..._discarded_when_abandoned` 没有覆盖「未转正草稿被切走」 — `test/web/test_12_mode_switch.py`、`test/web/test_13_permissions.py`；已拆成「转正保留」与「未转正切走丢弃」两个用例，并补写权限的同组用例。
- [x] [bug] 切换工作区或会话后权限输入框保留旧内容，回车会把旧路径按新工作区解析并加入新会话 — `agents/web/static/index.html`；已按 `current_path + current_session` 变化清空两个输入框。
- [x] [bug] `plan` 下写输入框仍可编辑，回车会发请求并显示 400 — `agents/web/static/index.html`；已改为 `writePathEl.disabled = !writeAddAllowed`，并在回车入口再加一次禁用判断。

## 建议修（不阻塞）

- [ ] [bug] 非法路径与畸形请求体没有统一映射成 400 — `agents/web/session.py:491`、`agents/web/app.py:40`；影响：含 NUL 的 `path` 返回 500，`{"mode": 1}`、`{"path": null}` 返回 422，而规格写「非法值 400」；怎么改：捕获 `(PathError, ValueError, OSError)` 统一转 `WorkspaceError`，并给两个路由注册 `RequestValidationError` → 400。
- [x] [测试] SSE 用例用未 join 的 daemon 线程加固定 0.5s 触发 — `test/web/test_12_mode_switch.py`、`test/web/test_13_permissions.py`、`test/web/test_03_chat.py`；已改为先在同一流读到 `snapshot` 再触发，join 线程并断言 POST 200；`-W error` 连跑 30 次通过。
- [ ] [测试] 权限边界测试缺非法 `kind`、空/纯空白路径、无会话默认值、排序、409 后状态不变 — `test/web/test_13_permissions.py:101`；影响：规格列出的 400 分支没有回归保护；怎么改：补这些用例，并断言状态列表不变。
- [ ] [测试] `test_denied_request_does_not_extend_web_state` 自建 `WebApprovalHandler`，忽略 `WebSession` 注入的 `handler` — `test/web/test_05_approval.py:127`；影响：把 `_new_approval_handler()` 换成放行实现时该用例仍通过；怎么改：让 builder 使用注入的 `handler`，或通过真实 tool 路径跑一次越界读取。
- [ ] [质量] 后端权限路径解析与状态读取重复 — `agents/web/session.py:426-496`；影响：`_existing_directory`、`remove_permission`、`snapshot`、`_capture_runtime_state` 各有一套解析/归一，后续调整易漂移；怎么改：抽 `_resolve_permission_path` 与 `_roots_of(guard)`，`set_mode` 复用 `_require_guard`，权限类别用 `AccessKind`。
- [ ] [质量] `CommandRegistry.check_command` 的 `guard` 参数和「已注册命令」文案已失效 — `agents/cli/registry.py:17`；影响：读者误以为 guard 参与命令执行；怎么改：删掉参数与 `session.py:521-524` 的取值/判空，改成「形如命令即提示未知」。
- [ ] [质量] 前端读/写添加、删除与文案三处重复 — `agents/web/static/index.html:744-794`、`:646`、`:719`；影响：改请求体或提示语要同步多处；怎么改：用 `permissionSection(kind, ...)` 工厂统一添加/删除，模式文案与 hint 抽成 JS 常量。
- [ ] [质量] `trusted` 写提示用「批准目录」指代面板条目 — `agents/web/static/index.html:734`；影响：违反 `GLOSSARY.md:147` 的「权限路径」术语约定；怎么改：改成「工作区与已添加的写路径」。
- [ ] [质量] 首句把 MyCode 说成「运行在本地浏览器中」，与「浏览器只是入口」冲突 — `README.md:3`；影响：读者会以为 agent 在浏览器内运行；怎么改：改成「运行在本地、通过浏览器交互的编码智能体」。

## 需求完成度

| 需求 | 结论 | 证据 |
| --- | --- | --- |
| R1 模式胶囊按钮、三项菜单、当前项高亮、点外部/Esc 关闭 | 已实现 | `agents/web/static/index.html:226-240`、`:661-682`、`:1099-1110` |
| R2 `POST /api/mode`、非法值 400、无工作区/运行中 409 | 已实现 | `agents/web/app.py:62-64`、`agents/web/session.py:406-424`、`test/web/test_12_mode_switch.py:47,58,66` |
| R3 模式按会话隔离，草稿转正/切走/重启，切换保留权限路径 | 已实现 | `agents/web/session.py:711-730`、`test/web/test_12_mode_switch.py:87,104,127,142` |
| R4 右侧固定面板、读写两段、空态、`×` 删除、回车添加、内联错误 | 已实现 | `agents/web/static/index.html:242-268`、`:719-796`；空输入也会内联提示 |
| R5 路径校验：存在目录、相对/绝对、工作区根及子目录拒绝、realpath 去重、不折叠父子 | 已实现 | `agents/web/session.py:426-445`、`:486-496`、`test/web/test_13_permissions.py:67,77,89,101` |
| R6 读写列表独立、写不含读、同一路径可同时出现 | 已实现 | `agents/web/session.py:440-443`、`test/web/test_14_write_permissions.py:51,73` |
| R7 `plan` 加写 400、已有写保留可删；`trusted` 全盘读、读可增删、写仍生效 | 已实现 | `agents/web/session.py:433-438`、`:447-468`、`test/web/test_14_write_permissions.py:83,98` |
| R8 权限同时作用于专用工具与 Bash 边界 | 已实现 | `agents/web/agent_factory.py:50-64`、`test/web/test_13_permissions.py:62`、`test/web/test_14_write_permissions.py:46` |
| R9 状态字段、无会话默认、排序、不写盘、SSE 快照 | 已实现 | `agents/web/session.py:162-180`、`:247-260`、`test/web/test_12_mode_switch.py:34`、`test/web/test_13_permissions.py:42` |
| R10 `/mode`、`/allow` 变未知命令，不建会话、不进 agent、不改状态 | 已实现 | `agents/cli/registry.py:11-21`、`test/web/test_04_commands.py:81,90,100,108,115` |
| R11 模型审批仍 DenyAll，无审批入口，不写权限路径 | 已实现 | `agents/web/approval.py`（未改）、`test/web/test_05_approval.py:17,27,41,116` |
| R12 README 操作入口与术语同步 | 已实现 | `README.md:79-95`、`:207-220`、`GLOSSARY.md:137-155` |
| R13 测试决策覆盖模式/权限/会话隔离/审批/命令/SSE | 已实现 | 写权限 SSE、草稿写权限、未转正草稿丢弃已补齐；边界用例仍见建议 |
| R14 未越界实现持久化、批量导入、目录选择器、窄屏适配、旧命令兼容 | 已实现 | `git diff --stat` 无相关新增 |

票面之外但合理的配套：README 的模式表、项目结构、测试清单同步到 Web 现状；`index.html` 为容纳模式按钮调整输入框高度和回到底部偏移；删除 `agents/cli` 下两个已无引用的基础文件。未发现功能性越界。

## 已核对，不成立

- `test/web/test_09_runtime_state.py` 删除后，模式/权限的会话隔离已由 `test_12/13/14` 覆盖；唯一真实缺口是「未转正草稿被切走」，已列入必须修。

## 怎么验证

```bash
HOME=/home/lyd/code/MyCode python -m pytest test -q   # 698 passed
python -m pytest test/web -q                          # 127 passed
python -m compileall -q agents test
python main.py --port 8000                            # 浏览器手动验收菜单与面板
```

SSE 三个用例在 `-W error` 下连跑 30 次通过。

直接以默认 `HOME` 跑全量时，`test/sandbox` 26 个用例因环境权限失败；这不是代码回归。

## 未覆盖

- 浏览器里的菜单向上展开、当前项高亮、点外部/Esc、右侧栏 280px 同高、窄屏压缩对话区：按 spec 手动验收。
- 工作区内指向外部的软链会被接受并显示为工作区内路径；规格没有明确按输入路径还是 realpath 判断工作区包含关系，需人工确认。
- 重复路径的 UI 提示与 spec 的矛盾，需人工拍板。
- `test/sandbox` 的内核围栏行为沿用既有测试，本次未重新审。
