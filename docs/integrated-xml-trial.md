# 单文件页面证据试用（本地集成）

输入：#17 `f1e54b5d2583e43fad5b43987004e27d3fb3c773` 的回环端口已在 #18
`30b54f476b6ca102ab8ba5b80970843d8e35eec1` 内；合入 #16
`d05d693969a7d41d2117dd93387f384ad3602d9d` 的离线报告代码及回归，不引入其发布工作流。

在隔离资源及全部既有依赖核验后，普通 run 可同时使用
`--page-evidence --html-report --appium-port PORT --serial SERIAL`。
HTML 内嵌结构 XML，不需另取 XML 文件。只呈现各派发的回执和随后观察，
不证明页面变化由点击引起。仅接收本轮采集器已校验并绑定会话、步骤、目标和摘要的 PNG；
离线渲染不凭报告中的路径重取窗口图。HTML 转义不是脱敏。

`retest --report RUN_JSON --issue ISSUE_ID --rules RULES --page-evidence --html-report`
针对源报告中唯一已记录的问题，按本轮参数指定设备、端口和输出。没有问题时，
生成的导航建议不是问题编号，配置校验在建会话前结束。问题复测保留本轮步骤和断言，
目前不产生探索器的三个页面观测；开启限定取证时，未绑定的异常现场不调用全屏截图。
使用非默认服务或该取证模式时，不展示可能回落到默认服务或改变取证模式的启动失败复跑命令。

主机集成验证：`python -m unittest discover -s tests -p test_integrated_trial.py -v`。
合成适配器与 Android 实跑须分别记账；不为凑齐试用产物安装缺少的组件。
