# 0017 Worker 改为消费公开运行事件取诊断

- 状态：已接受（2026-12-18）；「Worker 注册 `WorkerDiagnostics` 监听者逐事件累计」已被 [0023](0023-run-state-as-event-consumer.md) 取代（改为从 `RunResult.tool_outcomes` 用纯函数推导）。

`TOOL_CALL_FINISH` 事件的 `result` 从渲染文本换成结构化 `ToolCallResult`（文本改读 `model_text`），Worker 不再继承 `CodeAgent` 覆写 `_execute_tool_call`（删除 `InstrumentedCodeAgent`），改用 `CodeAgent.stream_run`，由独立组件 `WorkerDiagnostics` 逐事件累计诊断并从 `AGENT_FINISH` 取 `RunResult`。取舍是删掉依赖调用参数的 `test_runs`（测试运行次数）与 `edited_files`（编辑文件集合）两项诊断，换取评测侧不再了解 Agent 内部执行机制：完成事件不回传参数，诊断只剩按工具名与 `ToolCallResult` 状态/失败原因即可判定的四项计数，参数解析失败仍不计入。这个决定难以回退：诊断入口一旦与公开事件协议绑定，要恢复那两项统计就得把调用参数重新穿进完成事件并让评测方重读参数语义；同时事件载荷从字符串变为对象，所有消费方按结构化字段读，退回字符串判定会重新引入文案耦合。
