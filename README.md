# Android Test Workbench

[通用探索与 Clone App 双轮 · 0.3.0-preview.20](docs/workbench-exploration.md) · 在同一工作台输入已安装应用的包名，启动只读探索，查看进度和三份报告。另可选择 [Clone App 双轮回归](docs/workbench-console.md)。本版的真机结论只看本次构建的记录。

[产品方向与验收](docs/decisions/ADR-003.md)

给出一个已安装 Android App 的包名，工作台会探索可访问的页面，生成**功能覆盖清单**和**问题清单**。为关键业务提供预期后，还能执行多步操作、核对结果，并在 App 更新后复测同一个问题。目标 App 可以没有源码。

[功能测试指南](docs/functional-testing.md) · [首次连接设备](docs/getting-started.md) · [架构与执行流程](docs/architecture.md) · [产品需求](docs/product-requirements.md) · [文档目录](docs/README.md)

[试用 Clone App 离线验收台](docs/clone-preview.md) · 查看原 26 个缺口的逐项结果，按编号核对 32 个入口，导入独立复测用例。

## 先看看测到了什么

以阅读器为例，首页的“详情”和“书架”是两个可以自动探索的入口。进入书架说明路径可达。要确认收藏功能有效，还需收藏《Atlas》、检查书架、重启阅读器，再检查这本书是否仍然存在。仓库提供了这一流程的规则。[阅读器规则](examples/reader.json)

| 运行后打开 | 能回答的问题 |
| --- | --- |
| `coverage.md` | 访问了哪些页面和入口？哪些业务验证通过、失败或受阻？哪些入口因预算或操作策略跳过？ |
| `issues.md` | 发现了什么异常？哪一步出现、预期和实际有何差异、重复几次？有哪些现场证据可供检查？ |
| `report.json` | 本次使用了什么版本和参数？如何按原问题编号复测？ |

在 Android 15 模拟器上，工具从界面入口自动生成了收藏持久性用例，发现书架数据丢失和帮助页闪退，并用同一问题记录复测修复版。[查看两份报告、失败现场与修复版复测结果](docs/acceptance/reader/README.md)

## 整合候选的运行边界

本候选的默认 AndroidDevice 在设备 I/O 前退出 2。下列直接连机示例仅为原版用法；
独占任务以[保护型入口](docs/driver-legacy-entry.md)准入为准。受控 observed_home
使用同会话结构证据和实际 Back 回执，选用 --html-report 时还在整版报告内展示。
不要传入自选服务端口或 --page-evidence。离线 report、compare 仍可独立使用。

## 运行一次（原版）

在仓库根目录使用 Python 3.11+。先连接已授权的测试机或模拟器，并启动本机 Appium 3 与 UiAutomator2。随后用实际包名替换示例中的 `com.example.reader`。[环境准备](docs/getting-started.md)

```powershell
python -m workbench run --package com.example.reader
```

没有规则时，工具从已知导航标签和可访问控件中发现路径。支付、删除、登录和无法判断用途的操作会记录在覆盖清单中。报告只对本次观察到的范围给出结论。

要实际验证上述收藏流程，在安装了本仓阅读器夹具的设备上运行下列命令。每次运行都会在 `artifacts/runs/` 下建立独立目录。[完整用法和复测步骤](docs/functional-testing.md)

```powershell
python -m workbench run --package dev.workbench.fixture.reader --rules examples/reader.json --repeats 2
```

## 离线对照一次复测

已有报告时，无需连接设备即可判断单个旧问题本轮通过、仍复现、未观察到或证据不足；其他旧问题明确列为未复测。[结果语义与验收](docs/comparison.md)

```sh
python -m workbench compare --baseline docs/acceptance/reader/buggy/report.json --current docs/acceptance/reader/fixed-help/report.json --output artifacts/compare-help
```

生成 `comparison.json` 与 `comparison.md`；有效失败退出 1，不完整或无效输入退出 2。每次使用独立空目录。

## 工作原理

```mermaid
flowchart LR
    W["Workbench 命令行"] -->|发现导航入口| X["页面探索"]
    W -->|执行预期步骤| B["业务规则"]
    X --> A["设备适配器"]
    B --> A
    A -->|设备和应用信息| D["ADB"]
    A <-->|操作与界面树| S["Appium 与 UiAutomator2"]
    D --> P["Android 测试设备"]
    S <--> P
    X --> R["覆盖清单与问题清单"]
    B --> R
```

原始上游源码存放在参考目录。本项目自己的代码负责探索策略、业务验证和报告生成。[代码入口](workbench/) · [参考版本及许可](references/README.md)

## 按任务找文档

| 我想做什么 | 从这里开始 |
| --- | --- |
| 第一次连接手机或模拟器 | [快速开始](docs/getting-started.md) |
| 设置探索预算、编写规则、查看报告或复测问题 | [功能测试指南](docs/functional-testing.md) |
| 了解本项目的目标、边界与验收标准 | [产品需求](docs/product-requirements.md) |
| 了解一次运行和各模块如何协作 | [架构与执行流程](docs/architecture.md) |
| 解决设备识别、启动或控件匹配问题 | [故障排查](docs/troubleshooting.md) |
| 从已有冒烟用例开始扩展和运行离线测试 | [开发指南](docs/development.md) |

没有连接设备时，也可以验证项目自带的离线测试。

```powershell
python -m unittest discover -s tests -v
```

## 单次导航页面证据

在获准保存截图的测试数据上给普通 `python -m workbench run` 加
`--page-evidence`。默认关闭，不增加点击、返回或会话。报告记录首页、首个点击后观察到的
不同页面，以及再次观察到首页的时刻；重启恢复不算点击。Home 控件点击确认与随后
观察到首页是两项事实，不能据此确定是点击造成页面变化。不会把 Home 控件记作系统 Back。
启用时，报告的 `navigation_dispatches` 按客户端动作派发顺序编号：定位拦截无号，
请求已派发但回复丢失仍占号并记 `unknown`，不是服务端已执行的证明。
在 `coverage.md` 查看链接，或按 `report.json` 中的 `page_evidence` 核对步骤、会话摘要和 PNG 哈希。
开启后，定位前核对源页，定位后在同一会话读原元素的选择属性、可用状态和最新页面树。
源页或控件变化时停止该次点击，不换控件补点，不据此归因为返回。这里核对的是分立的
WebDriver 请求和已完成点击，并非 Android 提供的原子“比较页面并点击”操作。
标准 UiAutomator2 的元素 PNG 可能包含系统覆盖层像素；仅有前台包或 XML 不能证明像素归属。
该后端只保存结构 XML，并记录 `window_pixel_source_unavailable`，不请求元素或全屏截图。
窗口专用适配器必须直接从该应用窗口的表面取像；PNG 仅接受完整可解码的非交错 8 位 RGB/RGBA 子集。可保存的已观察
结构 XML 在截图失败时仍保留。PNG 不是脱敏图片，仅在允许留存的页面开启，默认保持私有。

已核对的 UiAutomator2 8.7.3 接口：`mobile: viewportScreenshot` 从屏幕截图裁剪，
`mobile: screenshots` 按 displayId 取显示器图像；二者都不绑定应用窗口表面。
Android 14 SDK 有 `PixelCopy.request(Window, ...)` 与 `UiAutomation.takeScreenshot(Window)`，
均需真实 Window 对象。现有 scroll 夹具没有导出窗口取像协议，普通 Appium 会话也不持有
该 Java 对象。未来若由自有夹具实现窗口回执，须先绑定该窗口、任务会话与本次请求；
这种证明限于该夹具，不能推及未知应用。
