# 评审：解除 CodeAgent 对 Agent 基类的继承依赖

对照：spec / 5 张票 / `81771a1..20d36ca` 的 diff（1 个提交，31 个文件）。

## 结论

有条件通过：`CodeAgent` 已解除基类继承并改为调用方装配注入，方向与 spec 一致；但 baseline 多出一处未要求的 `trace_logger.finalize()`，在 trace 开启时改变行为基线，删掉这两行后再合。

## 必须修（阻塞）

- [ ] [bug] baseline 在 `agent.run` 后新增 `trace_logger.finalize()` — `baseline/_agent.py:137`；影响：`trace.enabled=true` 时新写 HTML 统计尾部并关闭文件、stdout 多打印「✅ Trace 已保存」，改动前从未执行过收尾，违背 spec 用户故事 5「Trace 记录内容与改动前一致」与 AGENTS.md「所有改动都不能改变行为基线」；怎么改：删除 `baseline/_agent.py:137-138` 两行；若确实需要收尾，先在 spec 与票 03 里写明这是行为变更，并在测试中断言顺序与次数。

## 建议修（不阻塞）

- [ ] [需求] `CodeAgent` 的 `tool_runtime` 仍有缺省值并在内部自建 `ToolRuntime(None)` — `agents/agent/code_agent.py:32`（及 `:55`）；影响：与 spec 构造参数 `name`、`llm`、`context_builder`、`tool_runtime`、`trace_logger=None`… 及 `GLOSSARY.md`「`CodeAgent` 本身不做任何装配」的约定不符，仍留一条自建回退路径；怎么改：去掉默认值与 `or ToolRuntime(None)`，由调用方（含 `test/helpers.py:make_agent` 的缺省值）显式传入。
- [ ] [需求] 票 04 要求所有测试用共享装配 helper 构造上下文构建器，`test/context/test_builder.py:57` 仍直调 `build_context_builder`；影响：与票面措辞不一致，若这是有意的工厂契约测试则文档没有说明例外；怎么改：改调 `make_context_builder`，或在 spec/票里注明该文件是工厂契约测试的例外。
- [ ] [测试] baseline 装配用例只断言 `session_start` 出现且 logger 构造在其之前 — `test/eval/test_production_assembly.py:123`；影响：`session_start` 出现两次、在 agent 构造之后写入、payload 值写错或记录器构造参数传错都不会失败；怎么改：用哨兵记录 `CodeAgent` 构造时机，断言顺序为 logger 构造 < `session_start` < agent 构造 < `finalize`，并断言各恰好一次、payload 中 `agent_name`/`agent_type`/`config` 的取值与记录器构造参数取自配置。
- [ ] [测试] worker 的 trace 关闭路径未证明「完全不构造记录器」 — `test/eval/test_production_assembly.py:28`；影响：关闭 trace 时若误构造 `TraceLogger` 或传入非 `None`，现有用例仍全过；怎么改：monkeypatch `container_runner.TraceLogger` 为抛错替身并断言 `agent.trace_logger is None`。
- [ ] [测试] 注入路径未验证 agent 不自行收尾、未注入时不产生 Trace 调用 — `test/core/test_code_agent_injection.py:89`（及 `:108`）；影响：`_Recorder.finalized` 定义后从未断言，`test_no_trace_recorder_means_no_trace_calls` 只查 `trace_logger is None`，agent 若额外调 `finalize()` 或另建记录器仍通过；怎么改：补 `assert recorder.finalized == 0`，并用抛错替身 monkeypatch `TraceLogger` 的构造/`log_event`/`finalize` 后运行 `stream_run`。
- [ ] [测试] 契约用例未断言 agent 不再持有 `config`/`history_manager` 属性 — `test/core/test_code_agent_contract.py:35`；影响：实现若保留属性但去掉构造参数，用例仍通过，规格「`config` 不再是属性」未被固定；怎么改：对构造出的 agent 断言 `not hasattr(agent, "config")`、`not hasattr(agent, "history_manager")` 且 `agent.context_builder is builder`。
- [ ] [测试] 契约用例断言已删方法的字符串表示与转发方法不存在 — `test/core/test_code_agent_contract.py:64`；影响：spec 测试决策写明「不测：已删除方法的字符串表示与转发层调用」，该用例与之相反，删除行为本不需要被固化成契约；怎么改：删除该用例或去掉对 `__str__`/`__repr__` 的断言。
- [ ] [质量] 共享 helper 的参数被 `or` 静默覆盖 — `test/helpers.py:67`（及 `:49`、`:50`）；影响：同时传 `config`/`history` 与 `context_builder`、或同时传 `config` 与 `truncation`/`summary` 时，前者被悄悄忽略，测试用错装配也照常通过；`history or HistoryManager()` 用真值判断而非 `is None`；怎么改：互斥参数在 helper 内报错或删除被覆盖的简化参数，历史判断改为 `history if history is not None else make_history()`。
- [ ] [质量] 最小假 LLM 复制四份、测试文件留有死代码与重复 monkeypatch — `test/eval/test_production_assembly.py:7`（`_Recorder` 未被引用）、`:104`（`build_llm` 先 patch 成 `object()` 又被 `:118` 覆盖），以及 `test/core/test_code_agent_injection.py:13`、`test/core/test_code_agent_contract.py:12`、`test/core/test_assembly_helper.py:6` 各写一份等价流式假 LLM；影响：假 LLM 协议改动要逐处同步，死代码掩盖测试意图；怎么改：把最小假 LLM 收进 `test/helpers.py`，删除未用的 `_Recorder` 与 `:104` 的 monkeypatch。
- [ ] [质量] `trace_logger` 用例参数退化为 `Any` — `agents/agent/code_agent.py:33`；影响：改动前基类标注为 `TraceLogger | None`，现在调用方看不出记录器需提供 `log_event`/`finalize`，测试替身契约只能读实现猜；怎么改：在 `TYPE_CHECKING` 下用 `TraceLogger | None`，或定义只含 `log_event`/`finalize` 的 Protocol；同时删除 `:23` 与 `:9` 重复的 `ToolRuntime` 导入、去掉 `:32` 注解的引号。

## 需求完成度

| 需求 | 结论 | 证据 |
| --- | --- | --- |
| R1 测试侧共享装配 helper | 已实现 | `test/helpers.py:19-77`；`test/core/test_assembly_helper.py:49-56` 跑通单轮运行；生产代码未导入 helper |
| R2 CodeAgent 接受调用方注入的构建器与记录器 | 已实现 | `agents/agent/code_agent.py:27-58`、`:423`；`test/core/test_code_agent_injection.py:51-106`。票 02 的「不注入时走配置自建回退」已被票 05/spec 明确废除，不算缺口 |
| R3 生产调用方装配后注入 | 已实现（含一处多余改动） | `baseline/_agent.py:107-136`、`eval/container_runner.py:60-79`；黄金记录目录零修改；多余改动见阻塞项的 `finalize()` |
| R4 测试迁移到共享装配并注入组件 | 已实现（一处例外待确认） | 全部 agent 构造改走 `make_agent`，无构造后替换 `trace_logger`；历史访问统一走 `agent.context_builder.history`；`test/context/test_builder.py:57` 例外待确认 |
| R5 删除基类与失去承载的方法 | 已实现（签名有一处偏差） | `agents/core/agent.py` 已删、`CodeAgent` 无基类（`agents/agent/code_agent.py:26`）；`add_message`/`finalize_trace`/`__str__`/`__repr__` 已删；`tool_runtime` 仍带缺省与自建回退 |

## 已核对，不成立

- 「`HistoryManager` 因 `or` 被判为假导致注入历史被替换」：当前 `agents/context/history.py` 未定义 `__len__`/`__bool__`，空实例为真，不会被换掉；仅作为防御性风格建议保留。
- 「票 02 的回退路径没实现」：票 05 与 spec 明确要求删除该回退，最终状态不算需求缺口。

## 怎么验证

```bash
/home/lyd/anaconda3/envs/agent_env/bin/python -m pytest -q
/home/lyd/anaconda3/envs/agent_env/bin/python -m pytest -q test/core/test_code_agent_contract.py test/core/test_code_agent_injection.py test/core/test_assembly_helper.py test/eval/test_production_assembly.py
/home/lyd/anaconda3/envs/agent_env/bin/python -m ruff check .
/home/lyd/anaconda3/envs/agent_env/bin/python -m ruff format --check .
git diff 81771a1...HEAD -- baseline/goldens
```

`pytest -q` 当前为 538 passed、24 errors，24 个 error 全部来自 `test/sandbox` 与 `test/tools/test_bash_access.py`，当前环境 `HOME` 不可写导致 `tempfile.mkdtemp` 报 `PermissionError`，与本次改动文件无关。重点测试文件 18 passed，ruff check 与 ruff format --check 均通过。

## 未覆盖

- 24 个依赖可写 `HOME` 的沙箱/工具测试未能在当前环境跑通，需在正常环境复跑。
- `TraceLogger` 内部实现与上下文治理模块不在本次改动范围，未审。
