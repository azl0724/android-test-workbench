# 规则动作回执：Back 与框架恢复分计

执行源 `a3026e71309e268af4eb59ce0be5ee1e4b1e564b`。
核对上一轮真实 journal 发现：2 次点击 + 5 次滚动 + 1 次规则 Back 的轨迹里，
user_action 只计 7，Back 被记为 recovery。原始证据保留，不重标旧日志。

规则执行器现在优先调用可选 rule_back；驱动显式以 user_action 派发，并把
semantic_dispatch_id 和实际 HTTP dispatch_id 作为 navigation_actions 返回。
探索器的 device.back 仍是 recovery。旧注入适配器没有该 hook 时沿用原调用，
不伪造已验证派发回执。有 hook 却缺回执时该步骤受阻，不记成功动作。
scroll_receipt 为一次性读取，包含实际派发、前后视口、移动与末端标志；规则报告
actions 绑定对应规则位置。失败或再次读取不会复用上一条手势的回执。

## 实际复验

同一既有自有 API 34 模拟器，正式 run 的 12 步只读规则再次通过，CLI/报告退出 0。
底层仍为 2 次点击、5 次滚动和 1 次 Back；user_action 实际请求变为正确的 8。
报告中的 5 条滚动与 1 条 Back 回执逐条匹配 completed 派发及 user_action 分类。
这 6 条结构化回执不宣称覆盖所有步骤：点击仍由运输 journal 证明，尚未作为
规则位置回执加入本报告；断言、观察、等待和隐式重启也不并入用户动作总数。

会话删除、自有服务退出、clean 决策均确认；所采策略快照前后一致，模拟器退出 0。
未安装新 App、未连接真机；截图仍为 0。代码源 Python 3.11/3.12 各 189 项通过，
旧归档 0/0/1 且摘要不变。新远端 CI、独立 Astra、完整可比任务及产品验收仍待完成。
S1 保持冻结。私有配置、运行路径和设备原始证据不随公开交付发布。
