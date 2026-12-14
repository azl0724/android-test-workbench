# 首次观察：只记录目标包，不判定首页

在没有可信首页锚点和导航控件时，使用单独的 `first-package-observation/1`。
仅限显式本地软件测试、已核原资源和已在前台的目标包。启动组件不是页面证据。
任务要求 `start: {"mode":"initial_observation"}`，PROFILE 中 `home_anchor`
和 `navigation` 均为 `[]`，操作序列限定为 session、observe、cleanup。
任务与配置、一次批准和调用意图须一致；原导航批准不可借用。

同版私有准备入口为 Host 的 `--prepare-local-first` 和
`scripts/stage_operator_build.py` 的 `prepare-first`、`bind-first`、
`measure-first`、`overlay-first`，参数顺序沿用对应的单次准备命令。
绑定只收原操作者核实的运行时路径和独占端口，不询问选择器。
准备不解除隔离，也不授予使用权。完成独立检查、正式登记及原资源清退核实后，
才使用 `--approve-local-first` 和对应私有配置对。Host 的 `run` 除目标包、
私有 device-profile、task-config 和 output 外，固定传入：

    --repeats 1 --max-pages 1 --max-depth 0 --max-actions 0 --html-report

不传规则，不复测。60 秒内的 6 次业务请求从创建会话起计：建会、前台核验、
会话显示设置、前台核验、按包读取元素、末次前台核验。独立保留 DELETE
和逐实例清退；不拉起或重启应用，不点击、滚动、返回或截图。

`report.json` 的 `initial_observation` 记录同会话事件、平铺结构和控件摘要；
这不是完整层级 XML，也不证明首启状态。HTML 和 Markdown 区分已确认清退、
保留观察但未完成、投影未核实。缺终态不得报成功。控件摘要用于核对，
不构成可执行选择器。后续需操作者对照实际页面核实唯一锚点和只读导航控件，
另行申请 `observed-home-once/1`，在新会话重新核验，禁止自动转入导航。
