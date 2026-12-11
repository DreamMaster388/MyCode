# 10: 文档与端到端验收

**要构建什么：** 把新模型写进文档并做端到端验收：README 安全章节、GLOSSARY 术语、ADR 记录 eval 的取舍；全量测试、web 冒烟、worker 冒烟通过。

**阻塞于：** 06、07、08、09

**状态：** ready-for-agent

- [ ] README 的安全章节描述“一份状态、一份策略、一处判定”、三档 preset、审批与面板、两个开关与 eval 边界。
- [ ] GLOSSARY 更新“模式 / preset”“授权目录（grant）”“权限路径”的定义与避免使用项。
- [ ] ADR 记录 eval 只靠容器隔离的取舍。
- [ ] 全量 pytest 全绿；web 首页返回 200；worker 冒烟返回 ok 且结果无安全字段。
