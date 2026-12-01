# 开发指南

[返回项目首页](../README.md) · [运行指南](getting-started.md)

## 功能测试工作台

通过 `python -m workbench` 启动工具。`cli.py` 编排探索和复测。若要改变设备交互，修改 [Android 适配器](../workbench/android.py)。新增页面识别和导航策略时参考[探索器](../workbench/explore.py)，新增跨页面检查时参考[业务规则](../workbench/rules.py)和[自动规划的收藏检查](../workbench/probes.py)。两份 Markdown 清单由[报告模块](../workbench/report.py)生成。验收时可使用[带预置缺陷与修复版本的阅读器](acceptance/reader/README.md)。

## 单项冒烟检查

项目入口是一个 Python 脚本。要加一个功能，先判断它需要读取设备状态、发起设备操作，还是检查返回的界面树。五个函数都在[主程序](../smoke_settings.py)中。

| 准备修改的行为 | 实现入口 | 从哪条测试开始 |
| --- | --- | --- |
| 按设备序列号选择测试机，处理离线或未授权设备 | `adb()` 运行命令，`pick_device()` 解析设备列表 | `test_multiple_devices`、`test_unauthorized`。[设备与会话测试](../tests/test_smoke_settings.py) |
| 启动指定包，从加载页等待到目标页 | `smoke()` 解析 Android 启动入口，调用 `api()` 发起 WebDriver 请求 | `test_launcher_targets_requested_package_and_waits_for_label` 用两个连续的界面响应模拟页面切换。[已安装应用测试](../tests/test_installed_app.py) |
| 判断目标包的可见控件是否包含指定标签 | `readable()` 读取界面 XML，比较 `text` 和 `content-desc` | `test_partial_hidden_and_other_package_labels_do_not_match` 为部分匹配、隐藏节点和其他应用的节点提供反例。[标签断言测试](../tests/test_installed_app.py) |
| 结束会话并保留原始失败原因 | `smoke()` 的 `finally` 分支通过 `api()` 删除会话 | `test_cleanup_preserves_original_error` 模拟启动失败后清理也失败。[会话清理测试](../tests/test_smoke_settings.py) |

## 例子：为同名按钮增加控件 ID 断言

现有的 `--expect-text "书架"` 能验证页面上出现了“书架”。如果底部导航和弹窗都叫“书架”，业务用例可能还需要确认底部导航中的那个控件。这可以作为一项新功能来实现。

1. 先写一个 XML 测试样本，让两个节点都属于目标包且都可见。弹窗按钮的文字为“书架”，底部导航按钮有预期的 `resource-id`，但文字为“首页”。这个样本应该判定为失败。
2. 将底部导航按钮的文字改成“书架”，作为应当通过的样本。两个测试共同约束了**文字和 ID 必须出现在同一个节点**。
3. 在 `readable()` 中实现可选的 ID 匹配，再让 `smoke()` 和命令行传入新条件。保留只给文字和不传条件两种现有调用方式，并为新的命令行选项增加测试。

## 运行验证

离线 compare 的实现与子进程回归位于 `workbench/compare.py`、`tests/test_compare.py`。用 `python scripts/verify_comparisons.py --output artifacts/compare-acceptance` 实跑三份归档的 0/0/1 退出码和内容；每次使用新输出目录。[对照语义与 CI](comparison.md)

在仓库根目录使用 Python 3.11+ 运行以下命令。测试以模拟响应代替 ADB 和 WebDriver，可以在没有手机的电脑上执行。

```powershell
python -m unittest discover -s tests -v
python smoke_settings.py --help
```

要验证真实 App 的控件能否被 Android 读取，请再用测试机运行同一用例。[设备运行步骤](getting-started.md)

## 引用上游代码

本项目的代码和业务用例放在主仓。三份原始快照保留了上游提交和许可信息。开发时可据此查阅设备行为与协议实现。实际引入某段第三方代码前，检查对应文件的许可和署名要求。[参考资料及校验方式](../references/README.md)
