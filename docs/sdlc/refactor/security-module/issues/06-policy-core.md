# 06: 新策略核心：状态、策略、判定、preset

**要构建什么：** 建立唯一的安全核心：`SecurityState`（preset + 读/写 grant）、`AccessPolicy`、唯一判定 `decide` 与三档 preset。此时还没有 UI 或工具接入，但判定矩阵可单测。

**阻塞于：** 05

**状态：** ready-for-agent

- [ ] 三档 preset 的读写与越界行为与规格表一致；plan 写拒绝、trusted 写越界拒绝、越界读/写按档位返回 ask。
- [ ] 判定输入是真实路径身份（realpath），软链、`..`、不存在的写目标都按真实身份判断。
- [ ] 策略从状态派生，grant 只影响对应读/写方向；切换 preset 不丢 grant。
- [ ] 单测覆盖三档 × 读写 × 界内/界外/软链/不存在目标。
- [ ] 现有 pytest 全绿。
