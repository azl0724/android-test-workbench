# Android 15 模拟器验收记录

装入带缺陷的阅读器，用包名和书名启动测试。书架业务规则由工具根据实际探索到的界面生成。测试设备的应用包为 `dev.workbench.fixture.reader`，测试数据为《Atlas》。两版均从[验收夹具源码](../../../fixtures/reader/)构建。

```powershell
python -m workbench run --package dev.workbench.fixture.reader --check-saved-item Atlas --repeats 2
```

| 场景 | 1.0-buggy 的现象 | 安装 1.1-fixed 后复测 |
| --- | --- | --- |
| 点击帮助 | 自动探索捕获了 Android 记录的目标进程崩溃。针对同一入口重复执行，两次都复现。 | 两次均走完该入口，未再观察到原崩溃。 |
| 收藏后重新启动阅读器 | 本次会话内能在书架看到《Atlas》。重启后页面显示 `Empty shelf`。两次检查都在同一条最终断言失败。 | 两次运行都能在重启后的书架找到《Atlas》。 |

## 打开实际产物

- 缺陷版共发现 3 个页面，尝试 5 次导航。有 1 个写入业务数据的入口交给收藏检查执行。[覆盖清单](buggy/coverage.md) · [问题清单与现场截图](buggy/issues.md) · [机器可读记录](buggy/report.json)
- 依据界面图生成了[导航回归建议](buggy/suggested-rules.json)和[收藏检查规则](buggy/generated-checks.json)。
- 原版帮助页崩溃的[重复验证记录](crash-repeat/issues.md)包含系统退出记录摘要。
- 修复后的两项结果分别记录在[帮助页复测](fixed-help/coverage.md)与[收藏复测](fixed-shelf/coverage.md)。

归档内的截图与 XML 均来自项目自带的测试应用。这些报告展示的是指定运行的实际覆盖范围。
