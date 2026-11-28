# 04: 安全消融、拒绝计数与 guard-off 示例

**要构建什么：** guard-off arm：context 三开、六工具、`security.path_guard` 关；Docker 不注入路径守卫，guard-on 保持现有规则。diagnostics 新增 `path_guard` 与 `path_guard_denials`；只统计文件工具被路径守卫拒绝的调用次数，不记录路径；guard-off 时为 0。guard-off 示例随票交付。

**阻塞于：** 01 单臂运行骨架与 full 示例

**状态：** ready-for-agent

- [ ] path_guard 逐层传到容器沙箱；guard-off 的容器脚本/命令不含守卫，guard-on 保持现有规则。
- [ ] diagnostics 的 path_guard 反映实际；path_guard_denials 在 guard 拒绝时递增，guard-off 为 0；不记录路径；Bash 不计。
- [ ] 拒绝次数按被拒绝的工具调用计，不按容器内检查次数重复计。
- [ ] guard-off 与 full 用相同 dataset、split、limit 各跑通生成；guard-off 示例配置交付。
- [ ] 现有路径守卫行为与现有诊断字段语义不变。
- [ ] 测试用假沙箱与假执行结果模拟拒绝；不碰 Docker。
