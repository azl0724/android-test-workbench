# AGENTS.md — android-test-workbench 协作规则

本文件是长期协作规则，不绑定某个历史试点、Issue、基线或分支。当前任务以正式交接、关联 Issue 最新执行控制和准确 PR head 为准；每轮核对本地提交与远端映射。

历史试点的标识、启动基线和审查记录保存在 `docs/ai-team-pilot.md`，仅适用于该历史任务，不覆盖新任务。

## 先读这些

开始任何工作前，先读：

1. `README.md`
2. `docs/product-requirements.md`
3. `docs/architecture.md`
4. `docs/development.md`
5. [研究、任务卡和决策索引](docs/knowledge-index.md)。开始或恢复时先核对本次提交和引用变更。
6. 本次任务指定的设计、验收和现有交付文档。
7. 本次任务的 Issue 与 PR，包含最新评论、执行控制、审查及 CI。批准只绑定明确受审 SHA，不继承到后续提交；正文摘要可能落后于实际 head，应分别核对。

治理入口（角色与协作规则的权威来源）：`azl0724/agent-company` 的 `START_HERE.md`（及该仓 `docs/roles.md`、`docs/workflow.md`）。治理总验收：https://github.com/azl0724/agent-company/issues/4

## 角色与协作依据

- [责任矩阵](https://github.com/azl0724/agent-company/blob/main/docs/roles.md)
- [协作、验收与发布流程](https://github.com/azl0724/agent-company/blob/main/docs/workflow.md)

## 研究如何进入执行

- 建卡时执行 `python3 -B scripts/knowledge.py --topic 探索`，主题也可选断言或视觉。只将有关结论带入索引中的任务卡。R、ADR、defect 三列必填，无适用项填 `-`。定稿后按实际编号执行 `python3 -B scripts/knowledge.py --task T001`，阅读输出及关联测试设计。回执写本次提交、已读 ID 和文件摘要、采用或不采用的理由。主题匹配和自动装载不等于采纳。
- CTO 直接同步影响任务的裁定，Codex 设计用例和验收、复核 DeepSeek 的执行结果，Astra 独立审查。成员均可质疑上级，按 [ADR-001](docs/decisions/ADR-001.md) 记录异议、依据、裁定、保留意见和下一动作。CTO 负责决定，已明确的工作继续执行。
- 按本项目最新授权，Muse 负责需求与主动调研，dots 负责本地环境接续。结果直接入仓或按权限留在本地。旧消息转发流程不用于本项目。测试设备、付费调用、发布和隐私范围仍以各自授权为限。

## 工作纪律

- 普通实现选择由负责角色自主决定，不回问 CEO；只有目标、范围、优先级实质变化，或需要新的费用、权限、不可逆授权时才升级。
- 不伪造模型、设备、CI 或任何执行回执；没有真实运行就如实写未运行/未验证。指定模型不可用时报告阻塞，不静默降级。
- 沿用当前任务已有工作副本、分支、Issue 与 PR；新任务才按正式交接确定隔离分支。作者不自批、不自合自己的变更；合并由已授权的独立集成角色决定。
- 测试命令：`python -m unittest discover -s tests -v`（离线测试）。提交前运行并记录真实结果。
- `references/` 上游快照和现有验收原始文件（如 `docs/acceptance/reader/` 的原始报告）不修改。
- 交回结果时给出准确 SHA、实际运行证据和未覆盖项，由 CTO 集成后统一交付。
- 用户在会话中的明确授权优先于本文的一般规则；已有授权随任务接续，不重复索取。

## 持续工程与验收

- 先核对完整目标、当前源码、运行事实、审查问题和剩余验收项。单次 run、离线夹具、CI 或消息送达都不是全工程完成。
- 外部审查、设备或连接受阻时保留准确检查点与恢复条件，继续无依赖工作；既有任务先查询再接续，不重复派工、不虚构投递。
- 真实设备操作采用 Appium/UiAutomator2；ADB 限连接和诊断，不以 ADB 点击或截图替代核心测试。驱动创建与清理同样纳入权限及平台策略审查。
- 真实设备、Android 夹具、离线夹具、协议 mock、CI、独立审查证据分别记录。范围默认只读；专用测试数据授权不扩展到既有用户数据、账号或系统策略。
- 不跨任务复用设备、会话、辅助包、凭据或私有材料；资源归属和已有授权必须匹配当前任务。公开交付不包含私有地址、运行标识或本机路径。
