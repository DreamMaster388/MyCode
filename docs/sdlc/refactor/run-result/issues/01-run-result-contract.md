# 01: 运行结束时产出运行结果对象

**要构建什么：** 新增冻结结果类型 `RunResult`（最终回答、结束原因、步数、耗时、运行用量、上下文用量归因）与结束原因枚举 `RunStatus`（`str, Enum`，四值 `SUCCESS` / `ERROR` / `BUDGET` / `MAX_STEPS`，值即现有字符串）。`CodeAgent` 在运行结束处只构造一次该结果：非流式入口直接返回它；流式结束事件只携带该结果（不再带原有的最终文本/结束原因/步数字段）；Trace 的 `session_end` 记录从该结果取字段，payload 键与口径不变（`status` 输出字符串值）。结果类型在运行用量所在模块中与它同处，耗时口径与现有记录一致。旧会话元数据写入此时保持不变，供后续票迁移。

**阻塞于：** 无（可立即开始）

**状态：** ready-for-agent

- [ ] `RunResult` 为冻结 dataclass，六字段齐备：`final_text`、`status`、`steps`、`duration_seconds`、`usage`（本次 `RunUsage` 实例）、`context_usage`（归因输出字典）。
- [ ] 四条结束路径分别产出 `SUCCESS` / `ERROR` / `BUDGET` / `MAX_STEPS`；`str, Enum` 可用枚举直接与字符串比较。
- [ ] 运行结束只构造一次结果，`run()` 返回值与流式结束事件携带的结果是同一份；结束事件载荷只含 `result`。
- [ ] Trace 的 `session_end` payload 键集合与口径与改动前一致，取值来自该结果。
- [ ] 同一 agent 连续两次运行的结果互不串味；摘要、收尾、失败路径的既有断言全通过。
- [ ] 行为基线回归通过，黄金记录零修改。
