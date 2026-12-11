# 02: eval 去安全：worker 只保留容器隔离

**要构建什么：** worker 这条路径完全脱离安全模块：不再构造安全守卫、不再在容器内注入路径校验、不再记录安全诊断；worker 示例 YAML 不再出现 security 段，guard-off 臂删除。容器隔离成为 worker 唯一安全边界。

**阻塞于：** 01

**状态：** ready-for-agent

- [ ] worker 构造 agent 时不再创建或传递安全守卫；容器工具执行前不注入任何路径检查。
- [ ] worker 单实例结果不再含 `path_guard` / `path_guard_denials`；diagnostics 仍保留工具、上下文等既有字段。
- [ ] 三个 arm YAML 中不再有 security 段；guard-off 臂删除，其余臂仍可按 worker 角色加载。
- [ ] worker 相关测试通过，且不再 import 安全模型。
- [ ] 现有 pytest 全绿。
