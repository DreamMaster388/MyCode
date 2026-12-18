# 0014 运行用量是运行级状态

- 状态：已接受（2026-12-18）

单次 run 的模型用量记账从 `CodeAgent` 里的局部变量与 `_absorb()` 闭包抽成独立类型 `RunUsage`（`agents/agent/run.py`），并把 `RunUsage` 与 `ContextUsageTracker` 一起视为运行级状态：两者都在 `stream_run` 开头新建、按参数显式传给 `_conclude`，agent 不再持有任何一份。取舍是：`CodeAgent` 只保留流程控制、预算检查时机与终止决策，用量的记账语义有唯一实现（`record(usage)` 区分「没有真实调用」与「调用发生但供应商没回 usage」），代价是记账对象必须沿调用链显式传递，且 `_session_metadata` 的扁平键改由 `CodeAgent` 逐字段从 `RunUsage` 拼装。这个决定难以回退：用量字段、缺失语义与缓存可用性规则都从散落的闭包与属性收敛到这个类型，若回到 agent 持有状态需要重新把运行级与实例级生命周期混在一起，并再次让两次 run 的独立性依赖「开头重置」的约定。
