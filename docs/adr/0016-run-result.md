# 0016 单次运行结果收敛为 RunResult

- 状态：已接受（2026-12-18）；字段形态（`usage` 改为冻结 `TokenUsage`、`context_usage` 改为 `ContextUsage`、新增 `tool_outcomes`）已被 [0023](0023-run-state-as-event-consumer.md) 取代。

一次 `stream_run` 结束后的完整结果收敛为冻结 dataclass `RunResult`（`agents/agent/run.py`），字段为 `final_text`、`status`（`RunStatus`，`str, Enum`：`success` / `error` / `budget` / `max_steps`）、`steps`、`duration_seconds`、`usage`（本次 `RunUsage` 实例）与 `context_usage`（归因器 `to_dict()` 的 dict）。`CodeAgent` 在运行结束处只构造一次结果：`AGENT_FINISH` 事件只带 `result`，Trace 的 `session_end` 从该结果取字段拼出现有 payload 形状，`run()` 直接返回该结果；同时删除 `Agent._session_metadata`，Worker 改读 `agent.run()` 返回的 `RunResult`，不再依赖私有字段。取舍是用一个公开结果对象替换散落的扁平字典与会话级字段，代价是 `RunResult` 成为公开契约且测试需改为从结果断言；这个决定难以回退：Worker、非流式入口与流式结束事件同时按同一对象消费，若退回私有字段或分散取值，会重新引入调用方对 Agent 内部实现的耦合与字段拼装漂移。
