# 设备测试故障排查

[项目首页](../README.md) · [首次运行指南](getting-started.md)

先看脚本最后的 `FAIL` 信息，同时保留运行 Appium 的窗口。按设备、服务、应用入口、界面断言的顺序判断失败发生在哪一步。

| 现象或错误片段 | 检查方法 |
| --- | --- |
| `Expected one ready device; found 0` | 运行 `adb devices -l`。列表为空时检查数据线或模拟器；状态为 `unauthorized` 时解锁手机并确认 USB 调试授权；状态为 `offline` 时重新连接后再检查。 |
| `found 2` 或指定的序列号显示 `not connected` | 在运行脚本的 PowerShell 窗口设置 `$env:ANDROID_SERIAL` 为设备列表第一列的实际值。若只连接了一台设备，可用 `Remove-Item Env:ANDROID_SERIAL -ErrorAction SilentlyContinue` 清除旧的选择。 |
| 连接被拒绝、`WinError 10061` | 运行 `(Invoke-RestMethod http://127.0.0.1:4723/status).value.ready`。脚本连接本机 4723 端口，按首次运行指南启动服务并保持窗口打开。 |
| 服务返回 `ready=true`，但 `POST /session` 失败 | 查看 Appium 窗口中创建会话时的首条错误。用启动该服务时相同的环境运行 `appium.cmd driver list --installed` 和 `appium.cmd driver doctor uiautomator2`。确认 UiAutomator2 已注册，并按诊断结果补齐 SDK、JDK 或设备端安装要求。 |
| `Invalid Android package name`、`Could not resolve launcher` | 从 `adb shell pm list packages -3` 的输出中复制应用标识，去掉开头的 `package:`。指定 App 需要有桌面启动入口。多台设备在线时，用 `adb -s $env:ANDROID_SERIAL` 指向目标设备。 |
| `Timed out waiting for` | 先在同一设备上去掉 `--expect-text` 重跑。若能通过，核对目标文字、大小写、空格、当前语言及登录状态。系统授权弹窗可能挡住目标应用，请在测试机上确认适当的权限选择后再运行。 |

## 屏幕上看得到文字，为什么仍会超时？

脚本检查 UiAutomator2 返回的界面树。它只接受目标应用包内、`displayed` 未标记为 `false` 的节点，并匹配 `text` 或 `content-desc`。例如页面显示“我的书架”时，`--expect-text "书架"` 不会通过。图片、自绘画布或部分 WebView 即使有可见文字，也可能只暴露一个空容器。可以在 Appium Inspector 的页面源中核对节点属性。

页面检查等待约 20 秒，每次读取后间隔约半秒重试。设备连接、创建会话和读取页面也会消耗时间，整个命令可能运行更久。

## 报告问题时附上什么？

附上运行命令、完整 `FAIL`、Android 版本、Appium 与 UiAutomator2 版本，以及同一时间段的服务端错误。说明手机当时显示页面、登录界面还是系统弹窗。若日志另有 `Session cleanup also failed`，请一并附上最先出现的错误。将设备序列号等个人标识替换为占位符。
