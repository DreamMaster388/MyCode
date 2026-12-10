# 01: 删除框架自带的四个 Agent

**要构建什么：** 仓库不再包含框架自带的四个通用 Agent（`SimpleAgent`、`ReActAgent`、`ReflectionAgent`、`PlanSolveAgent`），Agent 层只保留 CodeAgent；Web 编码助手与容器评测的装配方式不变，全量测试通过。

**阻塞于：** 无（可立即开始）。

**状态：** ready-for-agent

- [ ] 四个 Agent 的实现、导出与仓库内引用全部消失
- [ ] Web 与容器评测仍能装配 CodeAgent 并正常导入
- [ ] 全量 pytest 通过，且没有为删除新增别名或兼容导出
