# 0010 eval 只靠容器隔离

- 状态：已接受（2026-12-11）

worker 在 SWE-bench 实例容器内执行单实例任务，不接入应用层安全模块：容器内不注入路径守卫，单实例结果不含 `path_guard` 诊断，worker 示例 YAML 不带 `security` 段。web 侧的 `SecurityState` 与 `decide` 只服务本地 web，不向 worker 复用。

用“worker 不接应用层安全”换 worker 的简单与容器隔离的单一事实来源，代价是容器内的路径边界不再由应用层兜底。旧实现里 worker 另写了一套容器内路径守卫，与 web 的路径策略平行维护，正是本次要消除的重复；未来若要评测安全模型，应作为独立数据集与 worker 能力重新设计，而不是把 web 模型塞回 worker。
