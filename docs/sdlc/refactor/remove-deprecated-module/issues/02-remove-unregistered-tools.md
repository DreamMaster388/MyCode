# 02: 删除四个未注册的内置工具并收敛 schema 契约

**要构建什么：** 仓库不再包含从未注册给 CodeAgent 的四个内置工具（`CalculatorTool`、`TodoWriteTool`、`DevLogTool`、`TaskTool`），内置工具导出表只剩仍在用的工具；工具 schema 统一由 Agent 生成，`AskUser` 的对象数组契约不变；Web 会话注册给模型的工具恰好是 `Read`、`Write`、`Edit`、`Grep`、`Glob`、`Bash` + `AskUser`。

**阻塞于：** 无（可立即开始）。

**状态：** ready-for-agent

- [ ] 四个工具及其导出删除，依赖它们的测试改用存留工具
- [ ] `Tool.to_openai_schema` 删除，schema 断言改为检查 CodeAgent 实际发送给模型的工具定义
- [ ] Web 会话注册的工具名集合恰好是六个专用工具 + `AskUser`，`AskUser` 仍声明为对象数组
- [ ] 全量 pytest 通过
