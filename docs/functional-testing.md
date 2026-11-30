# 运行整款 App 的功能测试

[项目需求](product-requirements.md) · [设备环境](getting-started.md) · [源码与架构](architecture.md)

使用一台专用测试机或模拟器，准备好待测 App。启动 Appium 后，从主仓根目录运行。以下示例中的包名指本项目提供的阅读器验收应用，测试自己的应用时使用实际包名。

[查看一次实际测试的覆盖清单、问题清单和复测结果](acceptance/reader/README.md)

## 自动探索

```powershell
python -m workbench run --package dev.workbench.fixture.reader
```

工具从桌面入口启动，在目标包内寻找可定位的标签页、列表详情和导航入口。每次回到分支起点时，它会核对页面状态，再尝试另一条路径。页面签名用于去重。默认上限为 12 个页面、3 层深度和 40 次新入口尝试。可用 `--max-pages`、`--max-depth`、`--max-actions` 调整。多设备时加 `--serial`。自动探索识别到的登录、写操作、系统权限、无法定位的控件和预算限制会进入覆盖清单。Android 系统提供的异常对话框可以成为问题记录，归属证据也会一并记录。

对于有可靠区分标签的页面，工具会在运行目录写出 `suggested-rules.json`。这些导航检查来自本次观察。审核预期后，下次运行可通过 `--rules` 加载该文件，检查后续版本是否仍能到达同一目标。

## 验证业务结果

阅读器可以只提供测试书名，让工具根据探索结果组装“详情 → 收藏 → 书架 → 重启 → 再次检查书架”的用例。这一步会实际收藏指定条目，使用为本次测试准备的书目和账号。

```powershell
python -m workbench run --package dev.workbench.fixture.reader --check-saved-item Atlas --repeats 2
```

匹配到的入口须唯一，书名也要在详情页可见。组装成功后，运行目录会保留 `generated-checks.json`，用于复测同一个业务问题。不能可靠推断的流程会显示受阻原因。

团队也可以直接描述其他业务功能的预期。下面的示例验证书架数据在重启后是否仍然存在。

```powershell
python -m workbench run --package dev.workbench.fixture.reader --rules examples/reader.json --repeats 2
```

规则文件包含 `rules` 数组。每条规则提供唯一的 `id`、显示名称 `name` 和有序的 `steps`。选择器使用一个精确匹配的 `id`、`text` 或 `desc`。可执行的步骤有点击、输入、滚动、返回、重启、检查前置条件、检查节点出现或消失。最后一步是结果断言。需要输入测试数据时，可通过 `{"input":{"selector":{"id":"com.example:id/search"},"env":"TEST_QUERY"}}` 读取环境变量。规则测试会实际执行其中的操作。每次尝试会重启应用且保留业务数据，需要可重复执行的用例与合适的测试前置条件。[完整规则示例](../examples/reader.json)

## 读取两份报告

每次运行写入独立的 `artifacts/runs/<运行编号>/` 目录，也可用 `--output` 指定父目录。

| 文件 | 用途 |
| --- | --- |
| `coverage.md` | 查看发现的页面与路径、各入口状态、业务断言结果、受阻原因和预算缺口。 |
| `issues.md` | 逐项查看问题 ID、预期、实际、复现步骤、有效观察次数与证据链接。 |
| `report.json` | 结构化记录，包括环境、原始轨迹、规则指纹和复测所需信息。 |
| `evidence/` | 发生问题时保存的截图与界面 XML。它们可能带有应用数据，普通测试报告默认保存在本地。 |

退出码 `1` 表示记录了问题，`2` 表示运行中断或需要处理测试条件。正常完成的探索可返回 `0`，即使个别入口受阻。查看覆盖清单可了解实际范围。观察到的页面数量、测试过的业务规则和全部未知功能之间没有可直接换算的覆盖百分比。

## 针对一个发现复测

安装更新版本后，使用旧报告中的问题编号。业务问题还需要原规则文件。如果使用自动生成的收藏检查，传入旧运行目录的 `generated-checks.json`。系统异常的复测会沿旧路径再次核对导航入口。

```powershell
python -m workbench retest --report "<旧运行目录>/report.json" --issue "rule:shelf.persist:8" --rules examples/reader.json --repeats 2
```

## 验收夹具

`fixtures/reader` 是可自行构建的 Android 应用，只在本地保存一条收藏。使用 JDK 21、Android SDK 34 和 Gradle 8.13，在夹具目录执行下面的命令。构建后从各自的 `build/outputs/apk` 目录取得 APK，在专用测试机上安装带缺陷的版本，完成测试后用 `adb install -r` 覆盖安装修复版，再执行复测。

```powershell
gradle '-Pandroid.overridePathCheck=true' assembleBuggyDebug assembleFixedDebug
```
