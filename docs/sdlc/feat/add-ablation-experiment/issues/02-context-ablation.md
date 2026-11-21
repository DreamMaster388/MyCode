# 02: 上下文消融与 naive 示例

**要构建什么：** 评测者写 full 与 naive 两份 YAML，只有 `context` 不同：full 三开，naive 三关（`truncation`、`summary`、`recall` 全关）；两份都能生成。naive 下 Agent 收到三关配置，Recall 不注册，提示词不含召回说明；full 仍三开并注册 Recall。diagnostics 记录实际 context 开关。naive 示例随票交付。

**阻塞于：** 01 单臂运行骨架与 full 示例

**状态：** ready-for-agent

- [ ] `context` 三个布尔逐项传到 Agent 配置；任意组合按值生效，不只 naive/full。
- [ ] `recall` 关闭时 Recall 不在工具集合，提示词不含召回说明；开启时两者都存在。
- [ ] `truncation`/`summary` 开关按现有上下文模块生效；本票只验证开关到达，不重测模块内部逻辑。
- [ ] diagnostics 的 context 开关反映实际运行值。
- [ ] full 与 naive 用相同 dataset、split、limit 各跑通生成；naive 示例配置交付。
- [ ] 提示词只调整召回相关段落，禁网、不装依赖、不改测试、清理产物等公共约束保留。
- [ ] 测试用假 LLM 断言配置、工具集合与提示词；不真调模型。
