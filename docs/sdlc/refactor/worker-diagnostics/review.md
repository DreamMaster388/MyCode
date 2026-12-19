# 评审：Worker 诊断改为消费公开运行事件，不再继承 CodeAgent

对照：`docs/sdlc/refactor/worker-diagnostics/spec.md` 与 3 张票 / `develop`..HEAD 的 diff（2 个提交，13 个文件）。

## 结论

有条件通过：功能实现与四项诊断口径都按 spec 落地，未发现运行期 bug；合并前要格式化两个测试文件，并补齐票 03 要求的两类验收测试，改法都明确。

## 必须修（阻塞）

- [ ] [质量] 两个测试文件没有通过项目的 `ruff format` 检查，CI 的 lint job 会直接失败 — `test/core/test_code_agent_events.py:264`、`test/eval/test_worker_run_task.py:215`；影响：分支无法通过 CI；怎么改：在 `agent_env` 里对这两个文件运行 `ruff format`（`test/eval/test_worker_run_task.py:215` 和 `:258` 两处会被合并成单行）。
- [ ] [需求] 票 03 要求四项计数在真实主循环经 `run_task` 验收四类口径，但真实主循环只测了未知工具；参数解析失败、注册表自带未找到、正常输出带错误字样三类只在 `WorkerDiagnostics` 组件单测或用假事件经过 `run_task` — `test/eval/test_worker_run_task.py:267`；影响：`run_task` 接错事件或漏字段时这三类回归测不出；怎么改：把 `test_run_task_counts_real_agent_events` 参数化或补三条，用 `_OneToolLLM` + `_FakeSandbox` 走真实 `build_worker_agent` 并经 `run_task` 断言四项计数。
- [ ] [需求] 票 03 要求早退实例（缺字段、镜像不可用、容器启动失败、异常）的诊断形状与错误文案保持原样，但只有缺 `problem_statement` 一条用例且没断言 `diagnostics`；另外三条早退路径没测试 — `test/eval/test_worker_run_task.py:233`；影响：早退形状被改坏时测试不报警；怎么改：补镜像不可用、容器启动失败、构造 agent 抛异常的用例，断言 `status=error`、错误文案前缀，以及 `diagnostics` 仅含 `cache_hit_available`、`context_flags`、`tools`，并给现有缺字段用例补上形状断言。

## 建议修（不阻塞）

- [ ] [质量] 测试先构造一个占位 `ToolCallResult`，下一行再原地覆盖成 `for_unknown_tool("Missing")` — `test/eval/test_worker_run_task.py:198`；影响：读者要在两处拼出真正输入，占位对象还带着 `ERROR` 但 `failure=None`，违反 `agents/tools/result.py` 的不变量；怎么改：`_finish_event` 调用处直接传 `ToolCallResult.for_unknown_tool("Missing")`，删掉 `test/eval/test_worker_run_task.py:204` 的回填。
- [ ] [质量] `test_bash_counter_is_case_insensitive` 和 `test_tool_name_key_keeps_original_case` 里模型工具名与注册名完全相同且没有空白，测不出把键统一大小写或漏 `strip()` 的实现 — `test/eval/test_worker_diagnostics.py:110`、`:117`；影响：spec 要求「工具名去空白后原样作键，大小写不归一」和 bash 忽略大小写，实现退化时这两条测试仍通过；怎么改：注册 `Echo`/`Bash` 后用模型给出的 `echo`/`bash` 调用，并加一条带首尾空白的调用，断言 `tool_calls` 键是去空白后的模型原样大小写、`bash_calls` 为 1。
- [ ] [质量] `test_run_task_returns_single_instance_result` 只断言了 `steps`、`tokens` 和 `context_usage` 的一个字段 — `test/eval/test_worker_run_task.py:156`；影响：票 03 要求的 `input_tokens`、`output_tokens`、`cached_tokens`、`llm_requests`、`final_text`、`total_cost` 口径写错时测试仍过；怎么改：补齐这些断言，并让假结果带非零缓存值以区分字段。

## 需求完成度

| 需求 | 结论 | 证据 |
| --- | --- | --- |
| R1 工具执行流程改动不再牵涉评测端子类 | 已实现 | `eval/container_runner.py:49` 直接返回 `CodeAgent`；`test/eval/test_worker_run_task.py:281` |
| R2 诊断统计抽成独立组件、每次运行新建 | 已实现 | `eval/worker_diagnostics.py:15`；`eval/container_runner.py:171` |
| R3 工具调用次数、bash 次数、未知工具、工具错误四项口径不变 | 已实现 | `eval/worker_diagnostics.py:30-42`；`test/eval/test_worker_diagnostics.py:88-172` |
| R4 工具调用完成事件携带结构化 `ToolCallResult`，不带参数 | 已实现 | `agents/agent/code_agent.py:245-262`；`test/core/test_code_agent_events.py:118-129` |
| R5 模型可见文本在事件、历史 tool 消息、Trace 三处逐字不变，黄金记录零修改 | 已实现 | `agents/agent/code_agent.py:240`、`:268`、`:277`；`test/core/test_code_agent_events.py:235-302`；`test/baseline` 33 passed |
| R6 票 01：结构化事件与事件载荷 | 已实现 | `agents/agent/code_agent.py:219-226`、`:245-262`；`test/core/test_code_agent_events.py:109-170` |
| R7 票 02：独立诊断组件各计数口径、不持 Agent 引用、旧两项消失 | 已实现 | `eval/worker_diagnostics.py:28-50`；`test/eval/test_worker_diagnostics.py:88-193` |
| R8 票 03：Worker 直接用 `CodeAgent`、成功路径字段、无结束事件时报错且不带计数 | 已实现 | `eval/container_runner.py:170-179`、`:187-210`；`test/eval/test_worker_run_task.py:173-225` |
| R9 票 03：四项计数经真实主循环与 `run_task` 覆盖四类口径 | 做了一半 | `test/eval/test_worker_run_task.py:267` 只覆盖未知工具；见「必须修」第 2 条 |
| R10 票 03：早退实例诊断形状与错误文案 | 做了一半 | 实现沿用 `eval/container_runner.py:127-131` 的基形状；测试仅 `test/eval/test_worker_run_task.py:233`；见「必须修」第 3 条 |

没被要求的多余改动：未发现。

## 已核对，不成立

- `test_bash_counter_is_case_insensitive` 的 `Bash` 输入已能发现大小写敏感比较，不按「完全没测大小写」报；真正测不出的是原样键和 `strip()`，已并入建议修第 2 条。
- `docs/adr/0006-structured-conversation-events.md`、`docs/sdlc/refactor/run-result/spec.md`、`docs/sdlc/refactor/tool-call-result/issues/02-agent-consumes-tool-call-result.md` 仍出现 `InstrumentedCodeAgent` 或旧诊断指标，属于历史决策记录，且其中一条在 develop 上已过时，不要求本分支同步。
- `docs/eval/swebench-lite-300.md` 仍引用 `test_runs`，spec 已列为已知限制并明确不在范围，不报。

## 怎么验证

```bash
export PATH=/home/lyd/anaconda3/envs/agent_env/bin:$PATH
python -m pytest -q test/baseline test/core/test_code_agent_events.py test/eval/test_worker_diagnostics.py test/eval/test_worker_run_task.py test/smoke/test_entry_baseline.py
# 60 passed
python -m pytest -q test
# 509 passed, 24 errors；错误全部是 /home/lyd 下 tempfile.mkdtemp 的 PermissionError（sandbox/bash 访问相关测试），与分支改动无关
ruff check .
# All checks passed!
ruff format --check .
# 当前失败：test/core/test_code_agent_events.py、test/eval/test_worker_run_task.py 需要格式化
```

## 未覆盖

- 没有用真实 Docker 镜像跑 `run_task`，所有容器交互由假 sandbox 驱动；容器启动和补丁提取的真实路径未验证。
- 以下判断题需要人工拍板：`run_task` 又写了一遍 `CodeAgent.run` 的事件收集循环和同一句错误文案、两份测试假 LLM 几乎相同，是否抽共享 helper 或夹具。
