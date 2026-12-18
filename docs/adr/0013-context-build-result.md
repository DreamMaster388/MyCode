# 0013 上下文构造返回完整结果对象

- 状态：已接受（2026-12-18）

`ContextBuilder.build()` 改为返回冻结 dataclass `ContextBuildResult`（`messages`、`labels`、`summary`、`history_revision`、`history_max_id`），删除 `take_context_labels()`、`take_summary_outcome()` 两个读取即清空的方法；`record_prompt_tokens(result, prompt_tokens)` 从结果中读取历史版本与最大 id 作为计量锚点，构建结果的 `history_revision` 与当前 `HistoryManager.revision` 不一致时忽略本次记录。取舍是：调用方不再依赖隐式调用顺序（先 build 再 take、必须在追加 assistant/tool 之前记账），代价是构建结果成为公开接口且测试需直接构造它来建立锚点。这个决定难以回退：所有调用方与测试都按结果对象消费，若回到隐式状态需要重写调用契约并重新引入顺序约束。
