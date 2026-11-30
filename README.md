# Android Test Workbench

Android Test Workbench 用于开发没有源码的 Android 应用的界面测试。产品设计、业务用例与发布节奏由本项目独立维护。

## 第一个用例

[设置冒烟用例](smoke_settings.py) 通过 ADB 选择测试设备，打开 Android 的系统设置，从 WebDriver 会话读取界面树。只有界面树里出现属于设置应用、可见且有文字或无障碍描述的节点，用例才会输出 `PASS`。设置入口由设备解析，适配不同的系统包名和显示语言。

## 运行

在仓库根目录用 Python 3.11 或更高版本运行已有的离线单元测试。测试只使用 Python 标准库。

```powershell
python -m unittest discover -s tests -v
```

运行设备用例需要在 PATH 中提供 ADB，连接已授权的测试机或启动模拟器，并启动监听本机 4723 端口的 Android WebDriver 服务。该用例使用 UiAutomator2 能力和 `mobile: startActivity` 扩展。Appium 3 与 UiAutomator2 驱动可作为外部运行环境。若本机已安装该组合，可在单独的 PowerShell 窗口启动服务。

```powershell
appium --address 127.0.0.1 --port 4723
```

在主窗口运行用例。多台设备同时在线时，先将 `$env:ANDROID_SERIAL` 设置为目标设备的序列号。

```powershell
adb devices -l
python smoke_settings.py
```

要检查其他已安装 App，可以指定包名和期望在启动后出现的文字。例如测试阅读器首页时，将下面的示例包名替换为手机上阅读器的实际包名，将“书架”替换为页面上的实际文字。可以用 `adb shell pm list packages -3` 查看已安装的第三方应用包名。

```powershell
python smoke_settings.py --package com.example.reader --expect-text "书架"
```

工具会打开该应用的桌面入口，并等待目标包中的可见控件出现完全匹配的文字或无障碍描述。省略 `--expect-text` 时，只检查是否读到了该应用的一个可见标签。用例成功以退出码 0 结束。

## 参考资料与后续开发

[参考资料目录](references/) 保存三个上游项目的源码快照、版本、校验值和许可信息。设备用例通过标准库向独立服务发起请求，运行和测试均可在单独检出主项目代码时完成。

新功能以实际测试需求为起点。在主项目里为用户操作、预期结果和错误场景添加用例与实现。第三方参考资料的著作权归各自权利人，并适用随附的许可证。
