# AI 团队试点说明（PILOT-001）

本文件保存试点目标、范围、验收、角色与阶段记录。CTO 对范围/验收负责，Codex 对产品实现与验证负责，Astra 对独立审查负责；Muse 代理发布记录不转移上述内容责任。

## 标识

- pilot_id：`android-pilot-20261130-001`
- 任务号：PILOT-001
- nonce：`a9f48e21-6d87-42ad-9917-8bf055c7e0d2`
- 产品仓：`azl0724/android-test-workbench`
- 基准提交 base_sha：`84f90cfd69b3479b74534798a86debf6877059f6`
- 任务 Issue：https://github.com/azl0724/android-test-workbench/issues/1 （Issue #1，Muse 创建 id `6699422780`）
- 实施分支：`pilot/retest-comparison-v1`（起始 SHA = 基准提交，建分支时 main 已核对等于该 SHA）
- 启动及实施 PR：[Draft PR #2](https://github.com/azl0724/android-test-workbench/pull/2)，标题 `[PILOT-001] 离线复测对照与 AI 团队交付验证`
- 治理总验收：https://github.com/azl0724/agent-company/issues/4
- 内容责任：CTO（范围/验收）、Codex（实现/验证）、Astra（独立审查）；GitHub 管理：Muse。启动发布为 Muse → dots；实施结果为 Codex → dots → Muse。

## 目标

新增离线复测对照摘要，让测试人员明确旧问题在单次复测中是否通过、仍复现、未观察到、受阻，以及哪些旧问题没有复测。用真实功能验证 Issue → 设计审查 → 开发 → PR → 独立审查 → CI → CTO 验收的完整链路。所有消息保留 pilot_id、nonce、实际 Issue/PR 链接、内容责任、当前发送/接收方、准确 SHA、原始结果和下一步；去重，不重复派工。

## 范围（功能要求）

1. 新增 `python -m workbench compare --baseline <旧report.json> --current <一份mode=retest报告> --output <独立输出目录>`；只读输入，输出 `comparison.json` 和 `comparison.md`。首版只覆盖一份旧报告与一次单问题复测，不启动 AndroidDevice、ADB、Appium 或设备测试。
2. 以 schema/package、`current.baseline.issue`/`started_at`/`version` 核对旧报告；问题 ID 唯一。业务规则需相同非空 `rule_hashes` 与对应 `rule_id`/有效 attempts；系统异常需原路径、对应 coverage/attempts。缺失或歧义不得用默认空值当通过。现有报告没有全文件 hash，不声称防篡改绑定。
3. 区分五类结论：同规则本轮验证通过、本轮仍复现、本轮未观察到原异常、本轮证据不足/受阻、本轮未复测。空 issues、`exit_code=0` 不能推出旧问题全部修复；mixed、errors 非空、零有效 attempts 或缺 coverage 不能判通过；同时有失败和中断，保留失败事实与不完整标记。
4. 真实归档 `docs/acceptance/reader` 对照预期：
   - buggy/report.json + fixed-shelf/report.json → 收藏规则同 hash 2/2 passed，Help 未复测；
   - buggy + fixed-help → Help 原路径 2/2 not_observed，收藏未复测；
   - buggy + crash-repeat → Help 仍复现 2/2。
5. CLI 退出码：目标复测有效通过/本轮未观察到 = 0；目标失败仍存在 = 1；无效输入或目标证据不足 = 2。其他旧问题未复测是范围说明，不能汇总成全量通过。有效失败应正常产出对照。畸形 JSON、不支持 schema、错 package、错基线、重复 ID、哈希缺失/改变都明确失败。
6. JSON 与 Markdown 结论、次数和范围一致；沿用安全文字呈现；不改输入、不覆盖既有输出，补文档及有意义的回归测试。

历史启动发布阶段仅交两份文档，该限制只适用于启动阶段。PILOT-001 整体包含产品实现、测试、文档和 CI；设备实测、多问题批量复测对照仍在本轮范围之外。

本次沿用 [Draft PR #2](https://github.com/azl0724/android-test-workbench/pull/2)。[独立 Astra 设计通过记录](https://github.com/azl0724/android-test-workbench/pull/2#issuecomment-7283393653)的受审启动 head 为 `ca400864bc675873e122bdf56949fb85bb1320a4`；设计通过不等于后续代码审查通过。

实现入口与退出码优先级见 [离线复测对照](comparison.md)。观察到失败且受阻/中断时保留 reproduced 与失败数、complete=false、总体退出 2；完整间歇复现退出 1。

## 工程要求

- 一个实施分支 `pilot/retest-comparison-v1`、一个 Draft PR。
- Codex 实现、测试、文档和 GitHub Actions：Python 3.11/3.12 离线测试，PR 和 main 触发，最小 `contents:read`；三份真实归档对照可作 CI 产物，必须正确验收预期 exit=1，不能吞错。Actions 版本按当前官方入口核验。
- 保留 run/retest，不改 `references/` 上游快照和现有验收原始文件。
- 离线测试命令：`python -m unittest discover -s tests -v`。

## 角色

- CEO 定目标；CTO 定范围与验收（内容责任）。
- Muse 管理 GitHub 并通知 dots；代理发布不改变内容责任，不自任验收者。
- dots 用原生接口派独立 Astra `gpt-6.2-astra`/`max`（设计审查、代码审查）与真实 Codex（开发总负责），并回传结果与回执。
- Codex 经官方接口委派有限 DeepSeek 子任务并复核；DeepSeek 账号路由尚未验收（见下），不代演。
- 作者不自批自合；设计通过后才开发；代码审查按精确 head 进行，有问题经原链路（Muse → dots → Codex）修复并复审。
- 结果、阻塞、返工与复审沿 Astra/Codex → dots → Muse → GitHub 回传；DeepSeek → Codex 亲自复核，之后由 Codex → dots 回传。消息责任与开发、独立审查责任分别保留。

## 分阶段状态

| 阶段 | 状态 | 证据/说明 |
|---|---|---|
| ① 启动记录（Issue + 启动文档 + Draft PR） | 已发布 | Issue #1、Draft PR #2，启动 head 为 ca400864bc675873e122bdf56949fb85bb1320a4 |
| ② 设计审查（Astra `gpt-6.2-astra`/`max`，经 dots） | 设计通过 | 仅针对上述启动 head，见设计通过评论 |
| ③ 开发（Codex） | 实施与验证 | compare、回归测试、文档与 CI 沿同一分支和 PR 交付；精确 SHA 随回执登记 |
| ④ 独立代码审查（Astra，按精确 head） | 未开始 | 有问题经原链路修复复审 |
| ⑤ CI（GitHub Actions 离线测试） | 已配置，实际运行另登记 | Python 3.11/3.12 离线 matrix，具体运行必须绑定提交 |
| ⑥ CTO 验收 | 未开始 | CI、实际审查、产品归档齐全后交 CTO |

## 两类通过分列登记

- **产品通过**：由 CTO 按功能与工程验收条件登记；实现、本地测试、CI、独立代码审查和最终验收分别记录，当前尚待完整验收。
- **完整团队通过**：在产品通过之外，另需真实 DeepSeek 有限子任务经官方接口委派、由 Codex 复核的真实回执。当前：未达成。
- **DeepSeek 接入未完成（明确保留）**：DeepSeek 账号路由尚未验收，本试点任何阶段不得以模拟、代演或角色署名冒充 DeepSeek 已接入；缺项留真实门禁，先做不依赖它的独立工程工作。
