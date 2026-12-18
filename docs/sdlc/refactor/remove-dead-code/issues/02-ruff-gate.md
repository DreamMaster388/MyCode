# 02: ruff 门禁与全仓格式化

**要构建什么：** 仓库有唯一格式与 lint 约定（ruff，行宽 100，规则集 E/F/I/UP），并进 CI：`ruff check .` 与 `ruff format --check .` 双零；全仓（含测试与基线脚手架）一次性按它格式化；格式以外的告警逐类修掉，不靠全局忽略行宽蒙混。

**阻塞于：** 01。

**状态：** ready-for-agent

- [ ] 配置与开发依赖里钉死 ruff 版本（与本地一致），CI 有独立 lint 任务，本地与 CI 用同一配置。
- [ ] 全仓格式化后 `ruff format --check .` 通过。
- [ ] `ruff check .` 零告警：星号导入改显式、`for` 里 `yield` 改 `yield from`、管道参数改 `capture_output`、lambda 赋值改函数、百分号格式化改 f-string、裸 `except` 收窄为 `OSError`。
- [ ] 超长行只豁免那些不能安全截断的字符串与注释：提示词所在文件用文件级豁免，其余用行内豁免；不全局忽略行长。
- [ ] 格式化不改行为：现有测试套件与行为基线（黄金记录逐字节）全部通过。
