# 离线复测对照

无需设备、ADB、Appium 或网络。使用 Python 3.11+，读取一份旧 `report.json` 和一份 `mode=retest` 单目标报告：

```sh
python -m workbench compare --baseline docs/acceptance/reader/buggy/report.json --current docs/acceptance/reader/fixed-shelf/report.json --output artifacts/compare-shelf
```

输出独立目录中的 `comparison.json` 和 `comparison.md`。目录可不存在或为空；既有文件、目录和链接一律保留并报错。输入只读；第二份写入失败仅清理本次创建且身份仍匹配的文件。外来文本按字面呈现，证据路径不转成可执行链接。

## 如何理解结果

| outcome | 意义 |
| --- | --- |
| passed | 同 hash 业务规则本轮验证通过，并实际到达旧问题断言 |
| reproduced | 本轮仍观察到原问题，保留真实失败次数 |
| not_observed | 走完原系统异常路径，本轮未观察到原异常，不等同永久修复 |
| inconclusive | 受阻、没有有效尝试、覆盖缺失或证据矛盾 |
| not_retested | 其余旧问题本轮未复测，不参与目标退出码 |

`counts` 分别记录总尝试、有效观察、失败；嵌套的 issues 镜像不重复计数。`complete` 独立于 `outcome`：第一次 reproduced、第二次 blocked 时，仍是 reproduced，总 2 / 有效 1 / 失败 1，但 complete=false、exit=2。完整的一次 reproduced、一次 not_observed 为间歇复现 1/2，exit=1。

复测报告的 `validation.issues` / `exploration.issues` 必须与各自种类的顶层问题完整记录一致（顺序不限）。镜像缺失、重复、归属错误或字段矛盾均标记证据不足并退出 2；尤其顶层 issues 为空、attempts 全部 passed，但嵌套仍留有旧失败时，不判通过。镜像只用于一致性校验，计数仍只来自逐次尝试；已观察到的失败仍保留。

- **0**：目标完整、有效地 passed 或 not_observed。
- **1**：目标完整且仍有失败，正常保留两份输出。
- **2**：输入无效、输出写入失败或证据不足/本轮不完整。可关联的证据不足会产出两份摘要；格式、基线、hash 等前置校验失败时不产出摘要。

空 issues 或原报告 exit_code=0 不是通过依据。errors、blocked、interrupted、无有效 attempts、无 coverage 或矛盾汇总均阻止完整通过。系统按包、异常种类、有序原路径关联；缺 path 与合法启动路径 `[]` 分开。业务按非空相同目标 rule_hash、rule_id、旧问题断言位置和执行轨迹判断；其他断言失败或未到达原断言属于证据不足。

schema 仅支持整数 1；package 须非空且相同；所有顶层问题 ID 唯一。current.baseline 的 issue、started_at、version 须匹配旧报告。这里只做报告字段关联，**不是全文件防篡改验证**。

## 真实归档的离线验收

### 证据一致性与输出保护

断言的 operation 必须与轨迹中的“应显示 / 应消失”一致；声称 passed 的末步须为有效断言。
同规则后续断言的失败按各自 ID 和轨迹核对，不重复计入旧目标；完整间歇复现仍退出 1。
来源 exit_code=2、包归属冲突、汇总类型或次数矛盾均标为不完整，保留可明确归属的失败，退出 2。
有额外 coverage 时仍保留唯一目标路径的逐次证据。嵌套过深的 JSON 作为输入错误退出 2。
两份结果包含原路径或目标 rule hash。Markdown 单独验证标签、完整性、次数和未复测范围。
输出禁止落入本产品的 references/ 或 docs/acceptance/ 树；写失败仅清理本次创建且 inode 未变的文件。
CI 以原始 commit 对象记录检出与 PR head 的 tree/parent，避免浅检出隐藏父提交。

```sh
python -m unittest discover -s tests -v
python scripts/verify_comparisons.py --output artifacts/compare-acceptance
```

脚本用真实 CLI 子进程核对退出码和两份报告，并校验原输入 SHA-256 不变：

| baseline | current | 目标结果 | 退出码 | 其余旧问题 |
| --- | --- | --- | --- | --- |
| buggy | fixed-shelf | 收藏 passed，2 次有效 | 0 | Help 未复测 |
| buggy | fixed-help | Help not_observed，2 次有效 | 0 | 收藏未复测 |
| buggy | crash-repeat | Help reproduced，2/2 | 1 | 收藏未复测 |

这是已有归档的离线对照，不是重新运行 Android 验收。run/retest 既有设备执行流程保持不变；compare 在主入口调用 execute 之前分派。

CI 采用 GitHub 托管 Ubuntu、Python 3.11/3.12，pull_request 和 push main 触发，仅 contents:read。PR 默认测试合成 merge commit；产物 checkout.txt 记录实际 SHA、父提交、事件 SHA、PR head 和 Python 版本，便于与独立代码审查 head 核对。

Actions 使用已核验官方 release 的完整 SHA：[checkout v7.0.1](https://github.com/actions/checkout/releases/tag/v7.0.1)、[setup-python v7.1.0](https://github.com/actions/setup-python/releases/tag/v7.1.0)、[upload-artifact v7.0.2](https://github.com/actions/upload-artifact/releases/tag/v7.0.2)。CI 配置与实际运行结果分别登记，独立 Astra 代码审查及 CTO 验收另行完成。
