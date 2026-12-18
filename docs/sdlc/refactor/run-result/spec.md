# Spec: 统一单次运行的返回结果

## 问题

一次运行结束后，完整结果散落在多处：最终回答、结束原因、步数与 token 通过 `_session_metadata` 这个私有字典交给 Worker，Worker 必须逐键取值并了解 Agent 内部实现才能拼出完整结果；流式结束事件与 Trace 的 `session_end` 又各自从 agent 局部状态拼一份同源数据，口径容易漂移，调用方也无法一次拿到一份完整的运行结果。

## 方案

一次运行结束后的完整结果统一收敛为一个公开的结果对象 `RunResult`：包含最终回答、结束原因、执行步数、运行耗时、运行用量与上下文用量归因。`CodeAgent` 在运行结束时只构造一次该结果，非流式入口直接返回它，流式结束事件、Trace 的 `session_end` 记录与 Worker 都从它取值。删除对私有会话元数据字段的依赖。

## 用户故事

1. 作为调用方，我想要运行结束时拿到一个包含回答、结束原因、步数、耗时与用量的完整结果，以便不必从多个来源拼装。
2. 作为 Worker 维护者，我想要只消费公开的运行结果，以便不再依赖 Agent 的私有字段。
3. 作为维护者，我想要结束事件、Trace 与 Worker 的结果来自同一次构造，以便三处口径不会各自漂移。
4. 作为维护者，我想要私有会话元数据被删除，以便调用方无法再绕过公开结果读取内部状态。
5. 作为评测方，我想要 Worker 上报字段与统计口径不变，以便已有结果记录继续可读。

## 实现决策

- `RunResult` 是冻结 dataclass，字段固定六项：`final_text`、`status`、`steps`、`duration_seconds`、`usage`、`context_usage`。`usage` 直接引用本次 run 的 `RunUsage` 实例（不另造类型/字典）；`context_usage` 是归因器 `to_dict()` 的结果。
- 结束原因类型 `RunStatus` 是 `str, Enum`，四值对应现有结束分支：`SUCCESS`（自然终止或未触上限）、`ERROR`（LLM 调用失败）、`BUDGET`（token 预算耗尽走收尾）、`MAX_STEPS`（步数上限走收尾），值即现有 `session_end`/`AGENT_FINISH` 使用的字符串。需要序列化的地方（`session_end` 的 `status`）输出 `.value`。
- `RunResult` 与 `RunStatus` 放在运行用量所在的同一模块，与 `RunUsage` 同处。
- `duration_seconds` 口径与现有 `session_end`/旧元数据一致（运行开始到结束的 `datetime.now()` 差值）。
- `CodeAgent` 在运行结束处只构造一次结果：`AGENT_FINISH` 事件的 `data` 只带 `result`（不再带 `final_text`/`status`/`step`）；Trace 的 `session_end` 记录从该结果取字段拼出现有的 payload 形状（`duration`、`total_steps`、五项 token、`status`），键与口径不变；`run()` 直接返回该结果。
- `Agent` 基类的 `_session_metadata` 字段及初始化删除，agent 不再持有任何运行结果字段；`Agent.run` 抽象返回类型同步改为 `RunResult`。
- Worker 单实例执行改为从 `agent.run()` 返回的 `RunResult` 取数（步数、token 五项、上下文归因、`cache_hit_available`）；Worker 顶层记录的 `steps`、`tokens` 等字段与统计口径不变，顶层 `duration_seconds` 仍按容器内起止时间计算，不用 `RunResult.duration_seconds`。
- 复用 `RunUsage` 的既有五项记账语义与 `ContextUsageTracker` 的归因结果，不改其规则。

## 测试决策

- **Seam A：`CodeAgent` 运行结果**（假 LLM + 假工具驱动真实 `stream_run`/`run()`，假 Trace 记录器收集事件）。断言：四条结束原因各产出对应 `RunStatus`；结束时只构造一份结果，`AGENT_FINISH` 事件只带 `result` 且与 `run()` 返回值一致；`session_end` 记录的键与口径不变且取值与结果一致；步数、耗时、用量五项、上下文归因从结果可读；同一 agent 连续两次 run 的结果互不串味；删除 `_session_metadata` 后无私有字段可读。
- **Seam B：Worker 单实例结果**（复用 `container_runner.run_task` + 假 sandbox/假 agent）。断言 `run_task` 返回记录的 steps/tokens/input/output/cached/context_usage/diagnostics.cache_hit_available 与改造前口径一致，且来源是 `RunResult`；健康路径与早退路径都覆盖。
- 行为基线只做回归，黄金记录零修改。
- 不测：`RunResult`/`RunStatus` 的纯类型原子契约（由 Seam A 覆盖）；具体耗时或 token 数值精度；`TraceLogger` 面板统计。
- 既有断言 `_session_metadata` 的用例改为从 `RunResult` 断言。

## 不在范围

- 不删除 `Agent` 基类，不重写主循环，不改 `TraceLogger` 的统计面板。
- 不删除 `InstrumentedCodeAgent`，不改 Worker 上报字段与统计口径。
- 不改模型请求与黄金记录。

## 补充说明

- 术语见 `GLOSSARY.md`：运行结果（RunResult）、运行用量（RunUsage）、上下文用量归因。
- 取舍与背景见 `docs/adr/0016-run-result.md`。
- 已知限制：`RunResult.usage` 持有可变的 `RunUsage` 实例，结果对象本身冻结但不冻结用量对象；`TraceLogger` 的 token 面板仍从 `model_output` 事件累加，与 `session_end` 的取值路径并存。
