# 0021 模型调用与返回结果统一为 invoke / stream 两份入口

- 状态：已接受（2026-12-19）

模型客户端 `HelloAgentsLLM` 收口为两个接口：`invoke()` 返回 `LLMResponse`，`stream()` 返回 `Iterator[LLMStreamChunk]`，两者都用可选的 `tools` / `tool_choice` 参数决定是否启用工具调用（`tools` 为 `None` 或空列表时不启用，请求里不带 `tools` 与 `tool_choice`）。返回类型统一为 `LLMResponse`（`content`、`model`、`tool_calls`、`usage`、`latency_ms`、`reasoning_content`、`finish_reason`），删除 `LLMToolResponse` 与 `invoke_with_tools` / `stream_invoke_with_tools`；`OpenAIAdapter` 内部把两套非流式路径合并为一套共享的请求构造与响应解析（`content` 缺失归一为 `""`，`model` 优先取响应里的模型名、缺失回退客户端配置，`tool_calls` 默认 `[]`），流式 `DONE` 切片也改携带 `LLMResponse`。`CodeAgent` 的收尾主通道与降级通道变成同一次 `invoke()` 调用带不带 `tools`，摘要模块改为直接读 `LLMResponse` 字段。取舍是共享同一份结果与同一套解析规则，换取接口数量减半、字段口径只有一个来源；代价是 `invoke()` 的调用形态里「是否带工具」从方法名降到参数上，流式与非流式在请求构造上需要保留各自分支。这个决定难以回退：一旦调用方与测试替身都按 `invoke` / `stream` 编译，恢复两套接口就要重新定义两份结果类型与两处解析口径，而「请求里带不带工具」的语义也会重新散落到调用点。
