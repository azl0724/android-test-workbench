# DRIVER：独立 legacy 接入候选

本候选从固定 main 的独立 DRIVER 基础层继续；S1 PR #5 保持冻结。
包内观察、视口标识和单动作适配器提取自已有工程源
`d6c12c4b03d87576c500bbc85f7e32e165c2c48f`，只将 Halt 依赖指向基础层。
没有移入 S1 DFS、fixture transport、page/frontier reducer 或 S2 数据动作。

## 正式入口

```sh
python -m workbench run --package com.example.fixture --device-profile PROFILE.json --task-config TASK.json
python -m workbench retest --report REPORT.json --issue ISSUE_ID --rules RULES.json --device-profile PROFILE.json --task-config TASK.json
```

PROFILE 是当前用户拥有的 0600 普通文件，单硬链接，禁止符号链接，最多 64 KiB。
TASK/PROFILE 均拒绝重复键。双方显式绑定 package、profile_id/driver_profile_ref、
authorization_ref 与首页锚点；任务 strategy 必须为 legacy。默认 data_scope 为 read_only，
本接入尚不接受写入授权、普通权限自动处理或系统协议同意。引用匹配只绑定已有授权，
不是自行生成设备权限。完整 profile 字段及闭合操作集见 driver_entry.load_scope。

私有运行时路径仍须通过完整代码/工具链 pin 验证。只有通过准入后才占租约并启动
自有 Appium 服务。用户不得把旧模拟器验收视为此候选或真机准入。

旧 run 探索默认值保持 12 页/深度 3/40 次候选动作；运输预算在 TASK.limits 中独立
配置，默认 900 秒/10000 次实际请求。retest 仍验证原业务规则 hash，compare 与 schema 1
保持。默认未准入 AndroidDevice 返回环境受阻、exit 2，零设备 I/O，避免恢复旧全局副作用。

## 覆盖与证据

本入口连接闭合会话生命周期、目标包元素观察、显式导航点击、Back、重启与首页核对，
以及只读规则断言。只读取目标包投影，不请求全窗 XML；截图尚缺可靠窗口绑定，明确缺项，
没有 ADB 或其他全窗补取。写入、进程异常复测和自动收藏执行仍为后续接入项。

可选 scroll_grants 只允许声明为同页的指定容器：每项包含 package、authorization_ref、
page_anchor、container、same_page=true 和 directions（up/down）。授权引用须与 profile 一致，
allowed_operations 同时追加 scroll；缺任一条件均停止该动作。手势前校验当前包、唯一页面
锚点、唯一容器及真实子树归属；手势后再次核对逻辑页与视口。使用 Appium 的实际容器元素
执行 scrollGesture，禁止坐标猜测和跨页滑动。每次手势共用既有绝对运输截止与预扣额度，
记录命令、前后观察与结果；不向 S1 推断任何页面/路线已覆盖。

driver-private 目录存储原始运输 journal 与生命周期证据；不含 S1 覆盖重建。
ledger 的 finish.complete 固定为 false：它不宣称任何 UI/业务完成。业务结果只在 schema 1
报告给出，清理未确认时整体 exit 2，已获得页面及断言结果保留。原始运输材料保持私有。

新增验收覆盖正式 parser/execute 的 run/retest、scope/profile 损坏与零会话、默认入口实际
CLI 子进程 exit 2、清理未确认部分结果、提取观察与动作的包边界。正向 session 在本轮为
测试替身；真实 Appium、隔离模拟器、截图、S1 集成与原 Astra 审查均未在本候选验收。
