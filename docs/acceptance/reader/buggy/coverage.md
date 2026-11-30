# 功能覆盖清单

[功能覆盖清单](coverage.md) · [问题清单](issues.md) · [原始记录](report.json)

- 应用 ` dev.workbench.fixture.reader `，版本 ` 1.0-buggy `
- 设备 ` SDY-AN00 `，Android ` 15 `
- 运行方式 ` 探索与验证 `
- 开始 ` 2026-11-30T13:35:15+00:00 `，结束 ` 2026-11-30T13:35:54+00:00 `

## 结果概览

发现 3 个页面状态，记录 6 项入口结果，执行 1 条业务规则。
业务规则汇总：` 失败 ` 1 条。
运行预算：` 页面上限 ` ` 12 `，` 深度上限 ` ` 3 `，` 尝试入口上限 ` ` 40 `。

## 业务功能验证

### ` 重启后书架仍含《Atlas》 `

规则 ` auto.library-persistence ` · ` 失败 `

- 第 1 次 · ` 失败 ` · 步骤 ` 10 ` · ` 等待结束时未发现指定的可见节点 `
  - 路径　` 保留数据并重启应用 ` → ` 点击 text='Details' ` → ` 确认前置条件 text='Atlas' ` → ` 点击 text='Save to library' ` → ` 点击 text='Library' ` → ` 确认前置条件 text='My books' ` → ` 应显示 text='Atlas' ` → ` 保留数据并重启应用 ` → ` 点击 text='Library' ` → ` 确认前置条件 text='My books' ` → ` 应显示 text='Atlas' `
  - [界面树 1](evidence/001-auto-library-persistence-step10-run1.xml) · [截图 2](evidence/001-auto-library-persistence-step10-run1.png)
- 第 2 次 · ` 失败 ` · 步骤 ` 10 ` · ` 等待结束时未发现指定的可见节点 `
  - 路径　` 保留数据并重启应用 ` → ` 点击 text='Details' ` → ` 确认前置条件 text='Atlas' ` → ` 点击 text='Save to library' ` → ` 点击 text='Library' ` → ` 确认前置条件 text='My books' ` → ` 应显示 text='Atlas' ` → ` 保留数据并重启应用 ` → ` 点击 text='Library' ` → ` 确认前置条件 text='My books' ` → ` 应显示 text='Atlas' `
  - [界面树 1](evidence/002-auto-library-persistence-step10-run2.xml) · [截图 2](evidence/002-auto-library-persistence-step10-run2.png)

## 可达页面

- ` Reader ` · ` f4373850e44cacec ` · 启动首页
- ` Book ` · ` 959fc9010487a6fc ` · 启动首页 → 点击 ` text=Details `
- ` My books ` · ` 92f0bbc86d198d62 ` · 启动首页 → 点击 ` text=Library `

## 入口与覆盖缺口

“已探索”记录走过的导航路径。功能的预期结果见上方业务验证。

- ` 已探索 `　` Details `
  - 起点　` Reader `；路径　启动首页 → 点击 ` text=Details `
  - 结果　` 到达新页面 `
- ` 失败 `　` Help `
  - 起点　` Reader `；路径　启动首页 → 点击 ` text=Help `
  - 结果　` 目标包进程崩溃 `
- ` 已探索 `　` Library `
  - 起点　` Reader `；路径　启动首页 → 点击 ` text=Library `
  - 结果　` 到达新页面 `
- ` 受阻 `　` Save to library `
  - 起点　` Book `；路径　启动首页 → 点击 ` text=Details ` → 点击 ` text=Save to library `
  - 结果　` 登录、权限或可能改变业务数据的入口 `
- ` 已探索 `　` Library `
  - 起点　` Book `；路径　启动首页 → 点击 ` text=Details ` → 点击 ` text=Library `
  - 结果　` 到达已发现页面 `
- ` 已探索 `　` Home `
  - 起点　` My books `；路径　启动首页 → 点击 ` text=Library ` → 点击 ` text=Home `
  - 结果　` 到达已发现页面 `
