# 问题清单

[功能覆盖清单](coverage.md) · [问题清单](issues.md) · [原始记录](report.json)

- 应用 ` dev.workbench.fixture.reader `，版本 ` 1.0-buggy `
- 设备 ` SDY-AN00 `，Android ` 15 `
- 运行方式 ` 问题复测 `
- 开始 ` 2026-11-30T13:36:34+00:00 `，结束 ` 2026-11-30T13:36:50+00:00 `
- 复测原问题 ` UI-be4ca439803f `，原记录时间 ` 2026-11-30T13:35:15+00:00 `

## 本轮结果

共记录 1 个问题。

### ` 目标包进程崩溃 `

- 问题编号　` UI-be4ca439803f `
- 严重程度　` 待评估 `
- 预期结果　` 操作后目标应用可继续使用 `
- 实际结果　` 目标包进程崩溃 (app_error)，Android 记录了 dev.workbench.fixture.reader 的新进程退出事件 · Android ApplicationExitInfo CRASH · dev.workbench.fixture.reader · 2026-11-30 21:35:18.800 `
- 复现情况　2/2 次有效观察，总运行 2 次。
- 归属依据　` Android 记录了 dev.workbench.fixture.reader 的新进程退出事件 `

**复现步骤**

1. ` 保留数据并重启应用 `
2. 点击 ` text=Help `

**现场证据**

未保存可链接的截图或界面树。
