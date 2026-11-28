# 03: 工具消融与 bash-only 示例

**要构建什么：** 评测者写 full 与 bash-only 两份 YAML，只有 `tools` 不同：full 六工具，bash-only 仅 `Bash`；两份都能生成。工具子集真正决定容器工具注册集合；提示词按工具集生成：bash-only 明确只用 Bash 完成读写、搜索、测试，不提不存在的专用工具；full 保留专用工具优先。diagnostics 记录实际工具集合。bash-only 示例随票交付。

**阻塞于：** 01 单臂运行骨架与 full 示例

**状态：** ready-for-agent

- [ ] `tools` 必须是非空子集；未知工具或空列表被拒绝；注册的容器工具与列表一一对应；full 六工具，bash-only 仅 Bash。
- [ ] 任意非空工具子集都能构造；至少验证 full、bash-only 和 Read+Bash 这种小组合。
- [ ] 提示词随工具集生成：缺失专用工具时用 Bash 兜底，不提及不存在工具；公共约束保留。
- [ ] diagnostics 的 tools 反映实际集合。
- [ ] bash-only 与 full 用相同 dataset、split、limit 各跑通生成；bash-only 示例配置交付。
- [ ] 测试用假 sandbox 与工具注册断言集合和提示词；不碰 Docker；full 行为不回归。
