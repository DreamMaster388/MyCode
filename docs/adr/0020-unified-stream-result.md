# 0020 流式模型调用的完整结果由模型模块构造

流式模型调用的完整结果现在只由模型模块构造：`OpenAIAdapter.stream_invoke_with_tools` 在适配器内累计
正文、推理、工具调用、usage、`finish_reason`，并在自己的计时窗口（发起请求到收到最后一个切片）里算出
`latency_ms`，最后只吐出一个 `LLMStreamChunkType.DONE` 切片，其 `result` 字段是 `LLMToolResponse`；
其余切片（`THINKING` / `CONTENT`）只在 `text` 里携带增量正文与推理，`result` 为 `None`，
`LLMStreamChunkType.TOOL_CALL` 被删除，`LLMStreamChunk` 上的 `tool_calls` / `usage` /
`reasoning_content` / `finish_reason` 四个零散字段被删除。`LLMToolResponse` 补上 `finish_reason`，
非流式 `invoke_with_tools` 按与流式同一口径补齐 `reasoning_content`，两条路径产出同一形状的结果。
`CodeAgent` 删掉自己的 `content_parts` / `reasoning_parts` 累加与 join，直接消费 DONE 的 `result`，
流式事件 `THINKING` / `LLM_CHUNK` 仍逐增量透传。测试侧由 `test/helpers.py` 的 `StreamLLM` /
`stream_chunks` 统一按真实契约构造假模型响应。

取舍在于「一次模型调用的完整结果由谁拼装」：原来由适配器出半成品、`CodeAgent` 各自再拼一遍，
好处是 agent 无需知道适配器的累计细节、每个增量切片都自带当时快照，代价是一次调用的结果由两个模块分别构造、
字段口径会漂移（例如非流式 `invoke_with_tools` 早就漏了 `reasoning_content`），且假模型各自手写扁平字段
掩盖了契约差异。现在完整结果只有一个构造者、且与非流式复用同一结果对象，代价是 DONE 成为携带一大块
结构化数据的单个切片、`LLMStreamChunk` 的字段形态变了、所有假模型与断言都要跟着改。这个决定难以回退：
一旦 `CodeAgent` 改为只读 `result`，恢复 agent 侧拼接就要重新定义两处各自的推导责任，
而调用方若退回读扁平字段会重新引入两个构造者；没有上下文时也会费解为什么增量切片只带 `text`、
工具调用与 usage 却只在最后一个切片里。
