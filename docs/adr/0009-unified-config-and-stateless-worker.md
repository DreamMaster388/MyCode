# 0009 统一配置与无状态 worker

- 状态：已接受（2026-12-11）

配置收口为单一 `Config`（`llm`、`agent`、`tools`、`context`、`security`、`trace`、`web`、`worker`），Web 与 worker 共用同一 schema，按入口读取不同 YAML；配置文件放仓库根、进程级加载，敏感项只走环境变量，缺省字段用默认值，未知字段/类型/越界一律 fail-fast，配置在 agent 构建时冻结。实验平台负责数据集、消融臂、任务队列、并发、判分与汇总，MyCode 只作为无状态 worker 领取单实例任务并返回单实例结果；`experiment`、`arm`、`dataset`、`split`、`limit`、`workers`、判分与本地批量/续跑入口从 MyCode 删除，`run_predictions` 与本地消融编排一并移除。功能开关改为构造期装配：关闭即不实例化 pruner/summarizer、不注册工具、不接入对应层；两个安全开关独立、都可关闭，`plan`/`build`/`trusted` 只提供默认边界。取舍是用失去本地批量、续跑与聚合能力换平台侧统一编排和 worker 的简单、可横向扩展；代价是删除范围大、撤销成本高，因此不做旧配置、旧 YAML 或旧会话兼容。
