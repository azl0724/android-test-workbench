# 在 Windows 上运行第一条测试

[项目首页](../README.md) · [故障排查](troubleshooting.md)

先用 Python 跑离线测试，再用系统“设置”验证设备连接。本文的 PowerShell 命令从仓库根目录执行。

首次使用时，先把仓库克隆到本机，再进入项目目录。

```powershell
git clone https://github.com/azl0724/android-test-workbench.git
cd android-test-workbench
```

## 1. 先验证脚本

安装 Python 3.11 或更高版本，执行以下命令。脚本只依赖 Python 标准库，这一步可以在没有手机的电脑上完成。

```powershell
python --version
python -m unittest discover -s tests -v
python smoke_settings.py --help
```

单元测试输出 `OK` 表示设备选择、启动请求、文字判断和会话清理的模拟场景通过。

## 2. 准备 Android 运行环境

设备测试需要 Android SDK Platform-Tools 中的 `adb`、JDK、Appium 3 和已注册的 UiAutomator2 驱动。将 `ANDROID_HOME` 和 `JAVA_HOME` 指向 SDK 和 JDK，并将 SDK 的 `platform-tools` 加入 `PATH`。本文使用 Android 8.0（API 26）及以上的测试机或模拟器。

在使用 Node.js 24 和 npm 10 或更高版本的电脑上，首次安装可用以下版本。已有 Appium 环境时可直接执行后两条检查命令。

```powershell
npm.cmd install --global appium@3.9.0
appium.cmd driver install uiautomator2@8.7.3
appium.cmd driver list --installed
appium.cmd driver doctor uiautomator2
```

## 3. 启动服务并选择设备

在第一个 PowerShell 窗口运行服务，保持窗口打开。

```powershell
appium.cmd --address 127.0.0.1 --port 4723
```

在真机上启用 USB 调试、连接数据线并确认设备上的授权提示，也可以启动 Android 模拟器。在第二个 PowerShell 窗口检查服务和设备。

```powershell
(Invoke-RestMethod http://127.0.0.1:4723/status).value.ready
adb devices -l
```

服务应返回 `True`。当只有一台状态为 `device` 的设备时，脚本会自动选中它。多台设备在线时，从第一列复制目标序列号，并在运行脚本的窗口中设置它。

```powershell
$env:ANDROID_SERIAL = Read-Host '输入目标设备序列号'
```

## 4. 验证设置页，再换成自己的 App

```powershell
python smoke_settings.py
$LASTEXITCODE
```

成功时会看到形如 `PASS: com.android.settings UI is readable on emulator-5554` 的输出，实际包名与设备序列号可能不同。退出码为 `0` 表示脚本读到了属于设置应用的可见标签。

测试第三方 App 时，先列出已安装的应用包名。下面以阅读器为例，将占位包名 `com.example.reader` 和“书架”替换为设备上的实际值。如果连接了多台设备，还需给手动执行的 ADB 命令指定与脚本相同的目标，例如 `adb -s $env:ANDROID_SERIAL shell pm list packages -3`。

```powershell
adb shell pm list packages -3
python smoke_settings.py --package com.example.reader --expect-text "书架"
```

脚本从桌面入口打开应用，等待同包可见控件的文字或无障碍描述与“书架”完全相同。省略 `--expect-text` 时，任意非空可见标签都能通过检查。运行依赖和版本来源见[参考资料清单](../references/README.md)。
