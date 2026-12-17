# 评审：web 端 AskUser 交互选择与页面审批

对照：`docs/sdlc/feat/selection-tool/` 的 spec 与两张票；`fc8a88f..HEAD` 的 diff（2 个提交，19 个文件）。

## 结论

**通过**：4 个阻塞项已修并验证（中文输入法回车、`AskUser` 大小写、共享 array schema、注册边界单测）；`test/web` 168 passed，全量 739 passed。剩余为不阻塞的建议项（审批 `detail` 顺序、`allow_input` 归一化、覆盖缺口等）。

## 必须修（阻塞）

- [x] [bug] 中文输入法选词的回车会直接提交未上屏文本 — `agents/web/static/index.html:610`；影响：`allow_input=true` 时用户按 Enter 确认候选词，拼音/半截文本被作为工具结果写入模型历史，无法撤回；怎么改：在 Enter 分支最前面加 `if (e.isComposing || e.keyCode === 229) return;`，底部主输入框 `index.html:1275` 同类问题一并处理（既有问题，本分支新增卡片必须修）。
- [x] [bug] 工具名大小写变体会同时生成工具卡和选择卡 — `agents/web/session.py:605`（`623` 同样）；影响：模型发 `askuser`/`ASKUSER` 时 `ToolRegistry` 大小写不敏感执行成功，但会话层精确比较失败，页面重复显示问题和答案；怎么改：用共享常量 + 大小写不敏感判断（或注册表解析后的工具身份）替换两处字面量，并补一条 `ToolCall(name="askuser")` 用例。
- [x] [bug] 共享 array schema 把对象数组声明成字符串数组 — `agents/core/agent.py:179`；影响：`TodoWrite.todos`（`{content,status}` 对象数组）和 `MultiEdit.edits` 被声明为 `items: {"type":"string"}`，模型按字符串数组传，工具返回 `INVALID_PARAM`；web 构造链当前不注册这两个工具，但其它构造路径会中招；怎么改：给 `ToolParameter` 增加 `items`（或元素类型），只让 `AskUser.options` 声明 `{"type":"string"}`，`Tool.to_openai_schema` 与 `Agent._build_tool_schemas` 都读该字段，并给 `TodoWrite`/`MultiEdit` 加 schema 断言。
- [x] [测试] 注册边界用例恒真 — `test/web/test_15_choice.py:206`；影响：裸 `CodeAgent` 用空 `ToolRegistry()` 断言没有 `AskUser`，这个断言永远成立，eval 构造是否注册完全没验证；若 eval 误注册，无页面通道的 eval 会永久阻塞；怎么改：对 `eval.agent_runner.build_agent`（假 LLM）产出的注册表断言不含，并断言 `agents.tools.builtin` 不导出/不默认注册；删掉或改写空 registry 断言。

修复记录（2026-12-06）：上述 4 项已修。`agents/tools/base.py` 增加 `ToolParameter.items`，`AskUser.options` 显式声明 `{"type":"string"}`，`TodoWrite`/`MultiEdit` 不再被强制成字符串数组；`test_16` 的真实 e2e 参数化覆盖 `ToolCall(name="askuser")`；`test_15` 改为断言 `eval.agent_runner` 与 `builtin` 不含 `AskUser`；`index.html` 两处 Enter 加 `isComposing`/`keyCode===229`。验证：`test/web` 168 passed；全量 739 passed；`node --check`、`compileall`、`git diff --check` OK。

## 建议修（不阻塞）

- [ ] [需求] 审批问题里 `detail` 不在末尾 — `agents/web/approval.py:60`；影响：票 02 要求「有 `detail` 时附在末尾」，当前先 detail 后 mode；`detail` 目前恒为空，无用户可见影响；怎么改：先 mode 后 detail，或抽公共 `request_lines` 时保留该顺序。
- [ ] [需求] 非布尔 `allow_input` 的真实调用链不返回 `INVALID_PARAM` — `agents/core/agent.py:276` 会先把 `"yes"`/`1` 转成 bool，`AskUserTool` 的校验只在直接调用 `run` 时生效；票 01 要求非布尔返回 `INVALID_PARAM`；怎么改：对 `AskUser` 跳过类型转换，或把票/测试改成「agent 侧归一化」；二选一，别留无法覆盖的分支。
- [ ] [测试] 审批覆盖缺口 — `test/web/test_18_approval_http.py` 只覆盖 build 读；写集合、目录目标、`plan` 越界读弹卡、`trusted` 越界读不弹卡缺失；独立补测均通过，属纯覆盖；怎么改：按票补四类用例，断言 `write_roots`/`read_roots` 各自变化。
- [ ] [测试] 持久化只读文件、没有重启回看 — `test/web/test_16_choice_http.py:312`；影响：`open_session` 恢复时丢事件/丢 `source` 不会被发现，审批卡片也没有保存断言；怎么改：`shutdown()` 后新 `WebSession` + `open_session` 断言 `done`/`answer`/`source`。
- [ ] [测试] `_cancel_pending_choices` 不可达且无测试 — `agents/web/session.py:751`；影响：规格「本轮结束按取消清理」在当前单运行线程下不会触发，未来子代理场景会留下永久待答卡片；怎么改：加单元用例直接调用并断言等待方收到取消，或删除该分支并修正规格（二选一）。
- [ ] [测试] fail-closed 只测了异常 — `test/web/test_17_approval_choice.py:85`；`WebApprovalHandler` 对非 `SUCCESS` 响应返回 DENY 的分支、`AskUserTool` 对 requester 异常转 `EXECUTION_ERROR` 的分支都没有用例；怎么改：各补一条。
- [ ] [测试] 真实 agent 只覆盖了「选选项」 — `test/web/test_16_choice_http.py:18`；`input`/`cancel`/连续两次提问都走替身 `ScriptedAskAgent`，真实 `CodeAgent` 的参数转换与结果落历史只验证了一条；怎么改：至少把 `input`、`cancel` 改成真实 agent + 假 LLM 的 e2e。
- [ ] [测试] 两行恒真断言 — `test/web/test_16_choice_http.py:175`；`session.agent is not None` 与 `_current_session is not None` 不约束被测行为；怎么改：删掉，改为断言只有一条 `user` 事件或运行已结束。
- [ ] [质量] 审批工具注册靠隐藏属性且提示词无条件宣传 — `agents/web/agent_factory.py:53`；工厂 `getattr(handler,"ask_tool")` 依赖非协议属性，`build_agent(root)` 无工具时提示词仍宣传 AskUser；怎么改：显式传交互通道或类型化 Protocol，按是否注册拼提示词片段。
- [ ] [质量] `BusyError` 承载「过期 id」语义 — `agents/web/session.py:721`；与「有 run 正在执行」混用，日志/调用方无法区分；怎么改：新增 `ChoiceGone` 并在 `app.py` 映射 409。
- [ ] [质量] 重复分支/重复收尾/状态镜像 — `agents/web/session.py:605`、`623`、`751`、`584`；两处 AskUser 分支、settle 抄三份、`current_step` 双份；怎么改：共享常量 + `_is_ask_user` helper + `_settle_choice`，step 通过通道参数传。
- [ ] [质量] 前端状态机与取消字面量重复 — `agents/web/static/index.html:669`、`356`；`syncChoiceStatus` 与 `renderState` 各写一遍状态，前端另存 `CHOICE_CANCEL_TEXT`；怎么改：状态只由 `renderState` 计算，事件带 `cancelled`/`answer_kind` 标志。
- [ ] [质量] 类型注解退化/参数成组 — `agents/web/approval.py:24`（`Optional[Any]`）、`agents/web/ask_user_tool.py:13`（`Requester` 四元组）；怎么改：类型化 Protocol，定义 `ChoiceRequest` dataclass 统一通道/事件/等待对象。
- [ ] [文档] `AGENTS.md` 环境说明与功能无关 — `AGENTS.md:3`；属功能外改动，建议单独提交或保留为团队约定。

## 需求完成度

| 需求 | 结论 | 证据 |
| --- | --- | --- |
| R1 工具契约：必填、校验、去重 | 已实现（非布尔经 agent 强转，见建议） | `agents/web/ask_user_tool.py:54-84`；`test/web/test_15_choice.py:85` |
| R2 结果语义：选项原样、输入 trim、取消固定串 | 已实现 | `agents/web/session.py:734-748`；`test/web/test_15_choice.py:31,62` |
| R3 工具描述与 web 系统提示词 | 已实现 | `agents/web/ask_user_tool.py:21-31`、`agents/web/agent_factory.py:35` |
| R4 卡片内联、纯文本、选项/输入框 | 已实现 | `agents/web/static/index.html:561-640` |
| R5 模型/审批标签与样式区分 | 已实现 | `index.html:569`、`index.html:38-40,163-165` |
| R6 状态行、底部输入禁用、答后展示 | 已实现 | `index.html:669-681,1065-1072,575-580` |
| R7 单卡串行、无超时、刷新可答 | 已实现 | `session.py:685-713`；`test/web/test_16_choice_http.py:279,139` |
| R8 `POST /api/choice` 契约与错误码 | 已实现 | `agents/web/app.py:56-59,122-126`；`session.py:731-749`；`test_16_choice_http.py:197,223,239,260` |
| R9 审批 question 组成与调用方式 | 做了一半（detail 不在末尾） | `agents/web/approval.py:45-64`；见建议 |
| R10 三档映射与 fail-closed | 已实现 | `agents/web/approval.py:14-18,43`；`test_17_approval_choice.py:45,81,85` |
| R11 审批事件与模型不可见 | 已实现 | `approval.py:37`、`session.py:692-701`；`test_18_approval_http.py:134` |
| R12 plan 写 / trusted 越界写拒绝、无通道 DenyAll | 已实现 | `agents/core/mode.py:210-219`；`test_18_approval_http.py:265`、`test_05_approval.py:25` |
| R13 `choice` 事件字段 | 已实现 | `session.py:692-701`；`test_16_choice_http.py:139` |
| R14 创建/原地更新/随会话保存/回看 | 已实现 | `session.py:715-729`、`session.py:564`；`test_16_choice_http.py:312` |
| R15 不生成通用工具卡、结果进历史 | 已实现 | `session.py:605-610,622-628`；`test_16_choice_http.py:139,332` |
| R16 锁外等待、接口职责、结束清理、多标签 | 已实现 | `session.py:708-713,715-729,751-766,719-721`；`test_16_choice_http.py:260` |
| R17 重启后只保留已答卡片 | 待人工确认（靠落盘时机间接成立） | `session.py:564,691-707` |
| R18 注册边界 | 已实现 | `agent_factory.py:53-55`、`session.py:957-958`；`test_15_choice.py`（web / eval / builtin） |
| R19 共享同一会话级通道 | 已实现 | `session.py:957-958`、`agent_factory.py:53-55` |
| R20 Seam A 测试 | 已实现 | `test_15_choice.py`、`test_17_approval_choice.py` |
| R21 Seam B 测试 | 已实现（审批刷新/回看无独立断言） | `test_16_choice_http.py`、`test_18_approval_http.py` |
| R22 旧 DenyAll 断言改写、DenyAllHandler 保留 | 已实现 | `test_05_approval.py:18-74`、`test/core/test_approval.py` |
| R23 README/GLOSSARY/ADR 同步 | 已实现 | `README.md:74,86,127-130`、`GLOSSARY.md:149-180`、`docs/adr/0007-web-approval-via-selection-tool.md` |
| — `AGENTS.md` 环境说明 | 超出要求 | `AGENTS.md:3-4`；与功能无关 |
| — array `items` 泛化 | 已实现（AskUser 显式声明，其余数组不带 items） | `agents/tools/base.py`、`agents/web/ask_user_tool.py`；`test_15` |

功能外改动：`AGENTS.md:3-4` 的 `agent_env` 说明与 selection-tool 无关，建议单独提交；array items 已按参数声明修正（见修复记录）。

## 已核对，不成立

- `ChoiceIn.action` 改 `Literal`（质量轴建议）不成立：规格写死非法动作返回 400，`Literal` 会在 422 拦下；保留 `str` + session 校验。
- 旧 spec `docs/sdlc/feat/sec-model-visual-ui/spec.md:59` 仍写「一律拒绝」：新 spec 开头已声明取代，README/GLOSSARY 已同步；旧文是历史记录，未改，符合跨轮次约定。若需要可在旧文加一行注。
- `Tool.to_openai_schema` 与 `Agent._build_tool_schemas` 的数组 items：本分支新增了后者的同类错误；修复记录中的 `ToolParameter.items` 同时修正两处。
- 底部主输入框 `index.html:1275` 的 `isComposing` 缺失是既有问题；本分支新增卡片的同类问题必须修，主输入框可顺手一起修但不单独计入本分支。

## 怎么验证

```bash
# 修复后（2026-12-06）
/home/lyd/anaconda3/envs/agent_env/bin/python -m pytest test/web -q          # 168 passed
# 可选：test --ignore=test/sandbox -q（本次未单独重跑；全量 739 已含 sandbox 62）

# 全量（sandbox 夹具需在工作区内建 HOME）
mkdir -p .test-home
PATH=/home/lyd/anaconda3/envs/agent_env/bin:$PATH HOME=$PWD/.test-home \
  /home/lyd/anaconda3/envs/agent_env/bin/python -m pytest test -q            # 739 passed
rm -rf .test-home
```

手工复现三条：

1. 中文输入法：打开一张 `allow_input=true` 的卡片，输入拼音后按 Enter 选词，当前会提前提交。
2. 大小写：用 `test_18` 的 `make_llm` 把 `ToolCall(name="askuser")` 跑一次，当前事件流会多出 `tool` 事件。
3. Schema：用 `CodeAgent._build_tool_schemas()` 或捕获假 LLM 的 `tools`，当前 `TodoWrite.todos`/`MultiEdit.edits` 的 `items == {"type":"string"}`。

## 未覆盖

- 中文输入法回车的修复没有自动化，需在真实浏览器用输入法复验；多浏览器/多标签仍手工。
- 真实模型行为未跑；Seam A/B 用假 LLM 与替身 agent。
- R17「重启后只保留已答卡片」未做重启回看测试；`_cancel_pending_choices` 仍不可达（建议项）。
- 旧 spec `sec-model-visual-ui/spec.md:59` 未加取代注；新 spec 开头已声明取代。
- `test/sandbox` 全量依赖 HOME/PATH 环境；默认 DSH workspace-write 下会因夹具在 `$HOME` 建目录而报 26 个 setup error，与本分支无关。
