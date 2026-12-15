# Clone App 单机工作台

首版只验证 AT-01。工作台常驻本机，浏览器关掉后，执行进程和报告继续运行。使用原有的 Appium / UiAutomator2 专用服务和已授权的单台 Android 14 真机。ADB 只识别设备、版本和启动组件。页面、控件点击和系统返回均走 Appium。

[执行架构、数据文件与回收路径](architecture.md)

## 启动

从仓库根目录运行。要求 Python 3.11 或 3.12、已连接的原机、专用 Appium 监听本机 4723、目标包 4.1.0 (763)。本机的流程定义由实测的首页、待选列表和控件校准生成，保留在私有目录。启动不会创建测试任务。若有多个在线设备，需要在本机环境变量 ANDROID_SERIAL 指定已授权的序列号。

```sh
export AT01_MODEL=SO-01M
export AT01_HOME="$HOME/CloneApp-AT01"
python3.12 -m workbench.at01.service --port 8710 --device qa-phone --root "$AT01_HOME/tasks" --flow "$AT01_HOME/flow-01.json"
```

在这台 Mac 打开 [工作台](http://127.0.0.1:8710/)。选设备和应用，开始测试，检查实时步骤，按需停止。完成后打开 HTML 或点复测。任务复测会复用原流程副本并核对设备、应用版本和构建。每次都建立新会话。每次仅 1 个任务，设备占用期间直接返回 HTTP 409。设备在建会时失联且未取得会话号，需先核实专用服务的会话状态，不对未知会话发送删除命令。

## 验收

确认当前没有其他会话，在另一终端从同一目录执行下列两条命令。每次使用全新的验收目录。两个客户端只走任务接口，无手机直连入口。

```sh
run="$(mktemp -d "$HOME/CloneApp-AT01/check-XXXXXXXX")"
python3.12 scripts/at01_experiments.py --port 8710 --device qa-phone --out "$run/negative" &&
python3.12 scripts/at01_pair.py --port 8710 --device qa-phone --out "$run/pair"
```

1. 停止实验在启动断言后发出停止请求，检查终态、动作时间与清理。允许对停止现场取证，不再发下一次业务动作。
2. 紧接着重发，在列表确实出现目标行后，刻意要求行数为 0。必须得到指定断言失败、前后图和失败报告，不能用其他原因失败代替。
3. A 正常打开首页、点击入口、确认列表和已校准的可操作行、系统返回、核对原分身清单。B 从 A 复测。检查两次独立会话、相同流程版本、报告内前后图和 XML 摘要、A 报告未改变。
4. 检查本地证据。测试不选择应用、不创建副本、不覆盖已有分身，未验证登录、隔离性、持久化或整款 App。首次协议只在本机定义明确启用且两个控件同时唯一命中时，由框架处理。其他未校准弹窗应停下留证。

## 仅确认页返回的验收预检

当真实手机停在“获取已安装的应用程序”页面，且没有授权收集应用清单时，使用独立的 AT-01-PRE。启动命令的 --flow 改为 workbench/at01/flow-01-prompt.json，数据目录使用单独的 tasks-pre，两个客户端都显式传入 --precheck。此流程只点击首页的添加入口，检查两枚按钮，不点任意一枚，随后按系统返回。错误断言针对确认页标题数量，未测待选应用和真实可选行。AT-01 客户端默认拒绝这类结果。

## 五个任务接口

| 请求 | 含义 |
|---|---|
| POST /api/tasks | 传入 device、package、flow。仅验收用例增加 experiment=wrong_assertion |
| GET /api/tasks/{id} | 进度、步骤、断言、终态、证据路径和摘要 |
| POST /api/tasks/{id}/stop | 停止信号，超时由服务强制回收执行进程 |
| GET /api/tasks/{id}/report.html | 读取内嵌截图和 XML 的单文件报告 |
| POST /api/tasks/{id}/retest | 从已结束任务新建关联任务 |

写请求使用 JSON。服务独占任务目录的设备锁，服务重启时将未完成的任务记为失败，清理可确认归属的会话并保留部分报告。每个任务保存独立的 flow.json、task.json、动作回执、步骤证据和 report.html，根目录 index.json 保存索引。原始截图、XML、设备地址和会话资料仅留在 Mac。发布材料不得包含此目录。
