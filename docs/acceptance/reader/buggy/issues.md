# 问题清单

[功能覆盖清单](coverage.md) · [问题清单](issues.md) · [原始记录](report.json)

- 应用 ` dev.workbench.fixture.reader `，版本 ` 1.0-buggy `
- 设备 ` SDY-AN00 `，Android ` 15 `
- 运行方式 ` 探索与验证 `
- 开始 ` 2026-11-30T13:35:15+00:00 `，结束 ` 2026-11-30T13:35:54+00:00 `

## 本轮结果

共记录 2 个问题。

### ` 目标包进程崩溃 `

- 问题编号　` UI-be4ca439803f `
- 严重程度　` 待评估 `
- 预期结果　` 操作后目标应用可继续使用 `
- 实际结果　` 目标包进程崩溃 (app_error)，Android 记录了 dev.workbench.fixture.reader 的新进程退出事件 · Android ApplicationExitInfo CRASH · dev.workbench.fixture.reader · 2026-11-30 21:35:18.800 `
- 复现情况　1/1 次有效观察，总运行 1 次。
- 归属依据　` Android 记录了 dev.workbench.fixture.reader 的新进程退出事件 `

**复现步骤**

1. ` 保留数据并重启应用 `
2. 点击 ` text=Help `

**现场证据**

未保存可链接的截图或界面树。

### ` 重启后书架仍含《Atlas》 · 应显示 text='Atlas' `

- 问题编号　` rule:auto.library-persistence:10 `
- 严重程度　` 待评估 `
- 预期结果　` 应显示 text='Atlas' `
- 实际结果　` 等待结束时未发现指定的可见节点 `
- 复现情况　2/2 次有效观察，总运行 2 次。

**复现步骤**

1. ` 保留数据并重启应用 `
2. ` 点击 text='Details' `
3. ` 确认前置条件 text='Atlas' `
4. ` 点击 text='Save to library' `
5. ` 点击 text='Library' `
6. ` 确认前置条件 text='My books' `
7. ` 应显示 text='Atlas' `
8. ` 保留数据并重启应用 `
9. ` 点击 text='Library' `
10. ` 确认前置条件 text='My books' `
11. ` 应显示 text='Atlas' `

**各次运行**

- 第 1 次 · ` 失败 ` · 步骤 ` 10 ` · ` 等待结束时未发现指定的可见节点 `
- 第 2 次 · ` 失败 ` · 步骤 ` 10 ` · ` 等待结束时未发现指定的可见节点 `

**现场证据**

[界面树 1](evidence/001-auto-library-persistence-step10-run1.xml) · [截图 2](evidence/001-auto-library-persistence-step10-run1.png) · [界面树 3](evidence/002-auto-library-persistence-step10-run2.xml) · [截图 4](evidence/002-auto-library-persistence-step10-run2.png)
