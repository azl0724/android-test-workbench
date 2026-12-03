# AGENTS.md — android-test-workbench 协作规则

本文件是长期协作规则，不绑定某个历史试点、Issue、基线或分支。当前任务以正式交接、关联 Issue 最新执行控制和准确 PR head 为准；每轮核对本地提交与远端映射。

历史试点的标识、启动基线和审查记录保存在 `docs/ai-team-pilot.md`，仅适用于该历史任务，不覆盖新任务。

## 先读这些

开始任何工作前，先读：

1. `README.md`
2. `docs/product-requirements.md`
3. `docs/architecture.md`
4. `docs/development.md`
5. 本次任务指定的设计、验收和现有交付文档。
6. 本次任务的 Issue 与 PR，包含最新评论、执行控制、审查及 CI。批准只绑定明确受审 SHA，不继承到后续提交；正文摘要可能落后于实际 head，应分别核对。

治理入口（角色与协作规则的权威来源）：`azl0724/agent-company` 的 `START_HERE.md`（及该仓 `docs/roles.md`、`docs/workflow.md`）。治理总验收：https://github.com/azl0724/agent-company/issues/4

## 角色分工（消息与责任分开）

- CEO 定目标；CTO 定范围与验收，内容责任属于 CTO。
- Muse 管理 GitHub（Issue、PR、评论、状态与记录），并通知 dots；Muse 的代理发布不使其成为内容作者或验收者。
- dots 负责原生事件接收、任务分发和回传：派独立 Astra `gpt-6.2-astra`/`max` 做设计审查与代码审查，派真实 Codex 做开发。
- Codex 是开发总负责：实现、测试、文档、CI，并经官方接口委派有限 DeepSeek 子任务后复核其结果；DeepSeek 的成功声明不等于交付完成。
- 转发不改变原有责任；消息发送方、接收方与内容责任方分别记录。
- 结果、阻塞、返工与复审沿 Astra/Codex → dots → Muse → GitHub 回传；需开发返工时由 Muse → dots → Codex 接续，修复后的精确 head 再交独立 Astra 复审。
- DeepSeek → Codex，由 Codex 亲自复核后交回 dots；CTO 负责范围/验收，Codex 负责实现，Astra 负责独立审查，消息转发不转移责任。

## 工作纪律

- 普通实现选择由负责角色自主决定，不回问 CEO；只有目标、范围、优先级实质变化，或需要新的费用、权限、不可逆授权时才升级。
- 不伪造模型、设备、CI 或任何执行回执；没有真实运行就如实写未运行/未验证。指定模型不可用时报告阻塞，不静默降级。
- 沿用当前任务已有工作副本、分支、Issue 与 PR；新任务才按正式交接确定隔离分支。作者不自批、不自合自己的变更；合并由已授权的独立集成角色决定。
- 测试命令：`python -m unittest discover -s tests -v`（离线测试）。提交前运行并记录真实结果。
- `references/` 上游快照和现有验收原始文件（如 `docs/acceptance/reader/` 的原始报告）不修改。
- 交回结果时给出准确 SHA、实际运行证据和未覆盖项，沿原消息链返回（Codex → dots → Muse → GitHub 记录）。
- 用户在会话中的明确授权优先于本文的一般规则；已有授权随任务接续，不重复索取。

## 持续工程与验收

- 先核对完整目标、当前源码、运行事实、审查问题和剩余验收项。单次 run、离线夹具、CI 或消息送达都不是全工程完成。
- 外部审查、设备或连接受阻时保留准确检查点与恢复条件，继续无依赖工作；既有任务先查询再接续，不重复派工、不虚构投递。
- 真实设备操作采用 Appium/UiAutomator2；ADB 限连接和诊断，不以 ADB 点击或截图替代核心测试。驱动创建与清理同样纳入权限及平台策略审查。
- 真实设备、Android 夹具、离线夹具、协议 mock、CI、独立审查证据分别记录。范围默认只读；专用测试数据授权不扩展到既有用户数据、账号或系统策略。
- 不跨任务复用设备、会话、辅助包、凭据或私有材料；资源归属和已有授权必须匹配当前任务。公开交付不包含私有地址、运行标识或本机路径。
