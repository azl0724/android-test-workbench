# AGENTS.md — android-test-workbench 协作规则

试点标识：`android-pilot-20261130-001`（PILOT-001）
任务 Issue：https://github.com/azl0724/android-test-workbench/issues/1
基准提交：`84f90cfd69b3479b74534798a86debf6877059f6`

## 先读这些

开始任何工作前，先读：

1. `README.md`
2. `docs/product-requirements.md`
3. `docs/architecture.md`
4. `docs/development.md`
5. `docs/ai-team-pilot.md`
6. 本次任务的 Issue 与 PR，包含最新评论及审查记录（正文中的标识、范围、验收条件和启动信封同读）。PILOT-001 [设计通过记录](https://github.com/azl0724/android-test-workbench/pull/2#issuecomment-7283393653)只针对启动 head `ca400864bc675873e122bdf56949fb85bb1320a4`，不代表后续代码通过。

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
- 在独立分支工作（如 `pilot/retest-comparison-v1`）；作者不自批、不自合自己的变更；合并由已授权的独立集成角色决定。
- 测试命令：`python -m unittest discover -s tests -v`（离线测试）。提交前运行并记录真实结果。
- `references/` 上游快照和现有验收原始文件（如 `docs/acceptance/reader/` 的原始报告）不修改。
- 交回结果时给出准确 SHA、实际运行证据和未覆盖项，沿原消息链返回（Codex → dots → Muse → GitHub 记录）。
- 用户在会话中的明确授权优先于本文的一般规则；已有授权随任务接续，不重复索取。
