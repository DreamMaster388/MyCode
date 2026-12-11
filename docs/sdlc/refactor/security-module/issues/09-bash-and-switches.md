# 09: Bash 内核边界与两个开关

**要构建什么：** Bash 与文件工具共用同一策略：从策略取读写根交给内核后端；`path_guard` 与 `kernel_sandbox` 两个开关在构造期生效；后端选择与 fail-closed 保持不变。

**阻塞于：** 07

**状态：** ready-for-agent

- [ ] plan 下 Bash 无法写工作区；build 下工作区可写；trusted 下全盘可读、写仍限工作区与 grant。
- [ ] `path_guard=false` 时文件工具全放行且不产生审批；`kernel_sandbox=false` 时 Bash 不包装；两个开关互不影响。
- [ ] `backend=auto` 时按 landlock → bwrap 选择；两者都不可用时拒绝执行，不退回无围栏。
- [ ] 沙箱测试覆盖裸读写根、开关关闭与 fail-closed；现有 pytest 全绿。
