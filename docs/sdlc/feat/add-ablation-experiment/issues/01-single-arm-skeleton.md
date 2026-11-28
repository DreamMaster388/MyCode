# 01: 单臂运行骨架与 full 示例

**要构建什么：** 评测者写一份描述 full arm 的 YAML（`experiment`、`arm`、`dataset`、`split`、`limit`、`context`、`tools`、`security`、可选 `run`），执行一条命令，按 `instance_id` 升序取前 N 例跑完生成，在 `<experiment>/<arm>/` 下落 predictions、diagnostics、run 元数据。正常路径控制台无输出；启动期配置错误走 stderr 并非零退出。full 固定为 context 三开、六工具、path guard 开；其他组合在 02-04 前明确拒绝，不静默按 full 跑。

**阻塞于：** 无（可立即开始）

**状态：** ready-for-agent

- [ ] YAML 的必填、类型、未知字段、非法工具名、空 `experiment`/`arm` 被拒绝；`limit` 为正整数；`split` 缺省为 `test`；`run` 可省略，缺省为 `max_steps=50`、`workers=3`、`network=none`、`pull_timeout=7200`；`experiment`/`arm` 仅允许安全路径分量。
- [ ] full arm 走现有容器单实例链路，按 `instance_id` 升序取前 N 例生成；实际 sample IDs、运行参数、实际模型与时间戳写入 run 元数据。
- [ ] 产物包含 predictions、diagnostics、run 元数据；predictions 可直接交给官方 harness；diagnostics 保留现有字段，并记录 context 开关、工具集合、path guard 状态。
- [ ] 正常路径 stdout/stderr 为空；启动期配置错误写 stderr 并非零退出；单实例失败写 diagnostics/run 元数据后继续，致命错误非零退出。
- [ ] 非 full 的 context、tools、security 组合在 02-04 前被明确拒绝，错误信息说明尚未支持，不静默按 full 跑。
- [ ] 未传消融 spec 时，现有预测生成入口行为不变；回归测试覆盖。
- [ ] 测试覆盖配置加载与单臂编排，使用假执行，不碰 Docker/LLM；交付 full 示例配置。
