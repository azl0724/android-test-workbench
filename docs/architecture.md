# 架构与执行流程

[项目首页](../README.md) · [文档目录](README.md) · [开发指南](development.md)

一次检查先确认应用能从预期入口启动，再确认能在目标包的界面中读到预期标签。当前实现集中在一个 Python 文件中。下表给出代码与进程的对应关系。

| 组件 | 在哪里运行 | 职责 |
| --- | --- | --- |
| Workbench CLI | 电脑上的 Python 进程 | `smoke()` 编排检查，`pick_device()` 选定设备，`readable()` 在 XML 中判断结果 |
| ADB | 电脑与设备之间 | 列出设备，并由设备的包管理器解析启动 Activity |
| Appium + UiAutomator2 | 电脑上的服务及其设备端组件 | 在 `127.0.0.1:4723` 接收会话请求，启动目标应用并返回界面树 |
| 被测 App | 真机或模拟器 | 展示待检查的页面。标准控件或可访问性节点提供文字与描述 |

## 一次运行的顺序

```mermaid
sequenceDiagram
    participant W as Workbench CLI
    participant A as ADB
    participant S as Appium 与 UiAutomator2
    participant D as Android 设备
    W->>A: 列出设备并解析 Activity
    A-->>W: 设备序列号与组件名
    W->>S: POST /session
    S-->>W: sessionId
    W->>S: mobile: startActivity
    S->>D: 启动解析出的 Activity
    loop 等待目标标签
        W->>S: GET /session/{id}/source
        S->>D: 读取界面层级
        S-->>W: XML
        W->>W: 核对包名、可见性和标签
    end
    W->>S: DELETE /session/{id}
```

**选入口。** 无参数时，脚本让 Android 解析系统设置 Intent。给出 `--package` 时，脚本使用 `MAIN` 与 `LAUNCHER` 查找该包的桌面入口。如果解析结果属于别的包，检查会在创建会话前结束。

**等界面。** 会话使用 `noReset=true` 和 `autoLaunch=false`，再显式启动解析出来的 Activity。每次 XML 匹配未命中后暂停 0.5 秒，循环使用 20 秒的等候窗口。单次网络请求另有超时，因此命令的总耗时可能超过 20 秒。

**判结果。** 脚本逐个检查节点，要求 `package` 属于目标应用，并跳过 `displayed="false"` 的节点。给出 `--expect-text` 时，`text` 或 `content-desc` 任一字段必须完全匹配。未给出时，任一字段有非空白字符就算命中。自绘画面上的文字能否匹配，取决于应用是否将它暴露为可访问节点。

**收会话。** 成功创建会话后，脚本会在结束或出错时尝试删除会话。如果用例和清理同时失败，错误信息保留最初的用例失败原因并附上清理错误。

## 代码与资料

- [打开命令行入口与实现](../smoke_settings.py)
- [查看设置用例的设备选择与会话清理测试](../tests/test_smoke_settings.py)
- [查看已安装 App 的启动与断言测试](../tests/test_installed_app.py)
- [查看上游参考源码及版本](../references/README.md)
