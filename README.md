# Android Test Workbench

用一部 Android 手机和一条命令，检查已安装 App 的启动页面。你只需要知道 App 的包名，以及用户应该看到什么。例如打开阅读器后，检查首页是否出现“书架”。目标 App 可以没有源码。

[快速开始](docs/getting-started.md) · [文档目录](docs/README.md) · [架构与执行流程](docs/architecture.md) · [故障排查](docs/troubleshooting.md) · [参与开发](docs/development.md)

## 工作原理

```mermaid
flowchart LR
    W["Workbench 命令行"] -->|选择设备、解析启动入口| A["ADB"]
    A -->|查询设备与包信息| D["Android 测试设备"]
    W -->|创建会话、请求界面树| S["本机 Appium 服务"]
    S --> U["UiAutomator2 驱动"]
    U <-->|启动应用、读取界面| D
    W -->|用界面树匹配预期文字| R["PASS 或 FAIL"]
```

设备负责呈现真实界面，Workbench 负责判断结果。它只检查目标包中的可见节点，读取节点的文字或无障碍描述。这样，即使系统弹窗上恰好出现“书架”，测试也不会因此通过。[查看调用顺序和判定规则](docs/architecture.md)

## 跑第一个检查

**只有电脑也可以先试。** 在仓库根目录使用 Python 3.11 或更高版本运行离线测试，验证设备选择、启动入口和文字匹配逻辑。

```powershell
python -m unittest discover -s tests -v
```

**连上设备后**，确认已启动本机 Appium 服务并安装 UiAutomator2 驱动。先检查系统设置，再换成你手机上已安装的 App。第二条命令里的包名和文字是示例。[环境安装与设备连接](docs/getting-started.md)

```powershell
python smoke_settings.py
python smoke_settings.py --package com.example.reader --expect-text "书架"
```

指定文字时，`PASS` 表示在目标包的界面树里找到了完全匹配的可见标签。省略文字时，`PASS` 表示至少读到了一个可见标签。当前这两种检查都针对启动后的页面。

## 按任务找文档

| 我想做什么 | 从这里开始 |
| --- | --- |
| 第一次连接手机或模拟器，跑通一个用例 | [快速开始](docs/getting-started.md) |
| 了解 ADB、Appium 和本仓代码各做哪一步 | [架构与执行流程](docs/architecture.md) |
| 找出设备识别失败、连接被拒或文字超时的原因 | [故障排查](docs/troubleshooting.md) |
| 修改断言，并为变化补一个离线测试 | [开发指南](docs/development.md) |
| 查阅三份上游原始源码、固定版本与许可证 | [参考源码索引](references/README.md) |

项目功能由本仓的 [Python 入口](smoke_settings.py) 和 [测试用例](tests/) 维护。运行时通过本机服务调用设备，归档的上游源码供开发者查阅。
