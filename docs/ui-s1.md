# S1 离线实现与复核入口

本提交是设计 S1 的离线实现候选，待独立代码审查；不是 Android 真机验收。

## 固定来源

- 已批准设计远端：`6bb6982901e2b9181135be4e930a4af407be6259`。
- 本地实现父提交：`9a8b5b6eca968022fe6269549c9d40306be542a2`。
- 两者 tree：`a4d571896dd233739fa488656b3be1fb1c0a33a4`，本轮通过 GitHub 只读 Git commit API 及本地对象核对。
- commit 身份不同。Muse 将实现增量接到同一 PR #5 的准确远端父，另记远端 SHA；不把本地 SHA 当远端。

## 正式用户入口（全离线）

```sh
python -m workbench run --package com.example.fixture --strategy dfs-v1 \
  --ui-fixture examples/ui-five-level.json --output artifacts/s1
python -m unittest discover -s tests -v
python scripts/verify_comparisons.py --output artifacts/s1-legacy-comparisons
python -m workbench rebuild-ui --journal RUN_DIR/journal.jsonl --output NEW_DIR
```

`--ui-fixture` 是显式选择合成夹具适配器的参数，不连接 Android、网络、外部账号，不执行夹具中提供的命令。输入严格限为 synthetic-ui/1 图和固定故障注入字段；夹具只定义合成页面、控件、条目与视口。源输入先验证并复制到独立运行目录，worker 读取此快照。

省略 `--ui-fixture` 时没有已批准的真实驱动，dfs-v1 写 admission_only 报告，零设备 I/O、零 session、退出 2。固定参考驱动生命周期未证实符合现有设备策略，因此 AndroidDevice.__enter__ 也在任何 ADB/HTTP 之前停止；legacy run/retest 保留解析、规则和 schema=1，但真实会话同样受阻。旧协议单测只在已模拟 ADB/HTTP 的测试中 mock 准入边界，不提供运行时放行开关。compare 始终离线。

旧调用默认 12/3/40，允许深度/动作 0；显式 dfs-v1 默认 4/50/900秒/500 次派发。带 task-config/max-seconds/ui-fixture 却缺显式 dfs-v1 退出 2；新配置与 CLI 冲突、未知字段、S1 写入/规则/收藏/权限/协议/设备参数在 session 前停止。产品省略 data_scope 仍只读。

## 执行与证据

- DFS 首页为 1，最多 4；在源边界页截断下级操作；浅路径更大剩余深度传播到已测边，重复通行另计 framework_revisit；域内回边终止，兄弟路径继续。
- 合成页面身份是 graph 中稳定逻辑 ID，附 identity_version 和观察 hash；非通用 Android XML 身份算法。相同 ID 的不同视口须由夹具明确证明同页滚动；不同条目使用独立 item 锚点。回退后同时核对页/视口/控件完整定义，最多两次只读恢复；复位失败受阻，不点击复用 ID 的错误行。
- 未声明窗口只返回结构化缺项；本适配器不提供 XML/PNG 捕获，因此不保存外窗原文或截图，报告显式记录该缺项。真实截图原子归属与真实窗口切换仍待正规驱动验收。
- 每次实际运输派发独立计数。journal intent 预扣，fsync/排队在发送许可之外；独立截止计时线程可在 fsync 时撤销许可。非阻塞 PIPE_BUF 原子写前在同一发送锁内复核绝对截止，检查后不做持久化/排队/阻塞等待。能够证明未发送标 not_sent_deadline，其他未完成保留 execution_unknown，额度均不返还。
- 挂死的是实际独立 Python 夹具进程，不是仅抛超时异常的 mock。截止后不再发业务请求；清理独立且本实现最多等待 250 ms（小于设计 5 秒上限），未确认结束时隔离并终止 worker。隔离对象不再接业务请求；没有真实设备租约或跨运行设备重新分配。
- 底层 `fixture-receipts.jsonl` 由 worker 在接收请求后、应答或挂死前独立写入，验收用它断言业务请求数；不是用 wrapper return 替代发送证据。cleanup 单列，不混入业务操作预算或用户动作。
- JSONL 是重建真源；event_seq/dispatch_id 校验，重复完成幂等、冲突/残尾为不完整。checkpoint 的字节位置、事件序号及前缀 hash 先核对，允许缓存落后；摘要不一致保留证据不足。随后从 journal 起点逐条验证类型并重放有效前缀，坏后缀不清除已有页面/失败。运行须有合法 start/finish，完成还需实际页面盘点。不访问设备、不重派动作。
- `ui-run.json`、journal、checkpoint 的大小/hash 在 manifest 中；新输出目录保留原证据。frontier、excluded_by_depth、逐派发事实、健康/失败/完整性与 exit 分列。业务断言未执行时显示“无可判定用例”，导航遍历退出 0 不代表业务通过。

## 离线验收索引

全部位于 `tests/test_ui_s1.py`，执行结果另附交付回执，不用本文替代实际日志。

| 等级 | 验收 | 对应测试 |
| --- | --- | --- |
| 离线 CLI + 合成进程 | 五层、域内环、兄弟路径 | five_levels_cycle_and_sibling |
| 离线 CLI + 合成进程 | H→A→X→Y 后 H→X→Y→Z4，已测边重走扣预算 | shallow_revisit_propagates_through_known_edge |
| 离线 CLI + 合成进程 | 深度 1/4 源边界零导航/未知分页手势 | depth_one_sends_no_navigation_or_unconfirmed_scroll、fourth_layer_unknown_pager_not_sent |
| 离线 CLI + 合成进程 | 同页滚动、返回顶部、复用 ID/条目变更 | confirmed_scroll_and_back_restore_item、back_item_reuse_mismatch_never_clicks_next_row |
| 离线 CLI + 合成进程 | 50 页、500 派发、缩小预算与缺测 | actual_fifty_page_and_five_hundred_dispatch_limits、page_limit_preserves_frontier、operation_limit_and_cleanup_separate |
| 离线 CLI + 真实持久化阻塞 | 预检 T−2ms，intent flush 注入 12ms 阻塞，恢复已跨 T；底层业务请求零、预扣不退、exit2 | fsync_cross_deadline_zero_bottom_requests |
| 离线 CLI + 排队阻塞 | 队列跨 T 后最终边界停止、not_sent_deadline | queue_cross_deadline_zero_bottom_requests |
| 离线 CLI + 挂死子进程 | 接收后永不返回，unknown、清理有界、隔离、exit2 | real_hung_process_unknown_and_isolated |
| 离线 CLI + 合成进程 | 外窗无原图/XML，受阻后健康兄弟继续 | foreign_window_no_content_artifacts、foreign_branch_recovers_and_other_branch_runs |
| 离线单测/CLI | 生命周期门禁零 ADB/HTTP/session、旧 schema 保留 | real_driver_denied_before_any_io、legacy_real_driver_denied_old_schema_preserved |
| 离线单测/CLI | 陈旧 checkpoint、残尾、重复/冲突完成、仅 intent、失败+中断 | checkpoint_stale_completion_and_residual_tail、duplicate_completion_counted_once、conflicting_terminal_and_sequence_corruption、intent_only_and_conflicting_duplicate、failure_and_interruption_truth_table |
| 离线 CLI/故障注入 | SIGINT、磁盘错误停止新派发、重建无源文件修改 | sigint_retains_readable_partial_report、disk_intent_failure_stops_dispatch_and_terminates_worker、rebuild_cli_no_device_or_source_mutation |

## 未验证与接续边界

- 真机、Android 五层夹具、Appium/UiAutomator2 正规驱动合规准入与窗口原子取证：未执行。当前只交付合成图 adapter，真实驱动仍受阻。不得将离线图身份/视口证明当成 Android UI 识别已完成。
- 系统覆盖层识别、业务模态的真实层级、自绘/动态 UI 指纹、真实进程崩溃/ANR、多设备租约：未作设备验证；本地挂死 worker 仅证明该离线运输的截止与隔离。
- Python 3.11/3.12 CI：需 Muse 发布后以新远端准确 SHA 运行，本地运行结果另列。
- S2 专用测试数据可读写补签保持：后续实际新建、编辑、保存、重开断言及仅清理本轮自建数据；不是 S1 只读 smoke 或本夹具通过。默认只读、既有真实数据/账号/系统设置边界不变。
- DeepSeek/dsh 本次未调用：本轮没有可核对的公开绑定回执，不输入秘密或设备信息，不冒充团队链路完成。

## 首份 S1 实现历史本地执行回执

- 环境：Darwin arm64、Python 3.12.13；没有 Python 3.11 本地执行回执。
- `python -m unittest discover -s tests -v`：142 项通过（原 113 项与新增 29 项），退出 0。旧驱动协议测试新增了准入边界 mock，其 ADB/HTTP 本来即为模拟；新增测试独立验证未 mock 的真实入口零 I/O。
- `scripts/verify_ui_s1.py`：8 个正式 CLI 归档案例，退出码依次 0/0/2/2/2/2/2/2，离线重建退出码一致；fsync/queue 两例底层业务请求均为 0，挂死例为已接收的 1 次 restart，未知状态保留且设备对象隔离。
- 三份旧归档：fixed-shelf=0/passed、fixed-help=0/not_observed、crash-repeat=1/reproduced，输入 SHA-256 全部未变。
- 本地结果不是 CI 或真机通过；提交级 CI、独立代码审查和后续正规驱动/Android 夹具证据仍待接续。

## 七项独立代码审查修复

修复输入为远端 `07530cbb80ded24d31edb73584dbda1aace96d24`，对应本地父 `b6773795c971ebcd7d57244c6b75c1c2b7c66e82`，两者 tree `9cb67fd66315c89d6cab4ac695c924ddfbd640a8` 已只读核对。修复保留原提交和已批准设计，不执行远端写入。

| 项目 | 实现约束 | 独立回归（tests/test_ui_review.py） |
| --- | --- | --- |
| 同页视口缺测 | 派发前登记全部已知同页后续视口；scroll_limit 属域内 frontier，深度不豁免 | 12视口/10次滚动退出2；两视口动作预算1保留viewport1；两视口充足预算正例 |
| 整轮/清理截止 | 盘点前后及 business_finish 持久化前后检查同一绝对业务截止；cleanup 最终写管道也检查自身绝对截止 | 最后请求后页面记录耗时500ms跨400ms截止；最终业务完成记录延迟；清理intent跨6秒断言实际 os.write 零 close |
| 回边操作证据 | 栈内跳过不写 expanded；已操作须引用完成 dispatch_id，日志重建也核对引用 | H→A/B、A/B→X、X→A 后续实际点击一次；缺完成回执的 operated 降为受阻 |
| 外窗恢复范围 | 外窗不发送 Back/tap/scroll；目标恢复另有合成适配器策略许可，不从外窗文字推断 | F 前台 Back 零；许可时 restart 后到 S；deny_target_recovery 时余下仅 cleanup |
| 重建一致性 | 验证 checkpoint 已知前缀摘要；起止/事件类型/序号逐条验证；保留有效前缀 | 等长改页ID退出2；finish-only退出2；坏coverage之后仍保留1页/1失败；滞后检查点正例 |
| 祖先兄弟继续 | 两次复位失败仅隔离当前分支，向上返回最近可验证祖先再继续；根也不成立时停止 | 仅P锚点变化时 H→S 实际发生，P的Y保留缺测 |
| 首页锚点 | start.anchor.id 必须存在于 worker 独立返回的 anchors；graph.home 自比较不足以证明前置 | Welcome无锚点退出2；错误锚点退出2；实际匹配锚点正例 |

合成适配器中的目标恢复许可来自固定 fixture profile，且可被 deny_target_recovery 收紧；它不授予任何真实 App/设备权限。window 失败响应缺少明确恢复许可时保持受阻。anchors 是夹具实际观察字段，不再根据 task 声明自动补齐。

本轮修复前新增反例实跑：初始11项中10项失败；随后强化清理底层写入断言，并以原始运输模块复现失败；以原始 DFS 模块配合定点 P 变化夹具确认 H→S 点击为零。修复后新增17项独立回归全部通过，全量159项通过（Darwin arm64 / Python 3.12.13）。扩展归档14个正式CLI案例，重建退出码一致；旧归档仍为0/0/1且输入hash未变。

上述仅离线证据。新提交的 Python 3.11/3.12 CI、独立复审、合规真实驱动正向路径和 S2 实际专用数据读写均未在本轮执行；旧提交CI不移植成新提交通过。

## 更严格的四项审查修复

输入远端 `0e482bfcec75d95cdf9a4ce9f988ae37bd940952` 对应本地父 `d3a46714a1847c2998a3c7e5c7ee487a680e00bc`，共同 tree 为 `bf8296523cd13572881575b775048696556e2085`，本轮只读核对。保留此前范围及权限边界。

- **截止与回执同一决定边界**：实际发送登记 pending；截止方在发送锁内将仍在途业务派发封存 unknown。回执处理也持同一锁，只有尚未封存且在期限内的 pending 才转 completed。决定先于日志持久化；及时回执不会因后续存储慢而被改写，迟到回执另记 late_receipt，既有 unknown 不升级。整轮超时仍退出 2。
- **清理独立看门狗**：close 开始即启动 250 ms 墙钟看门狗，回调不依赖 journal、不等待其锁，在存储仍阻塞时终止实际子进程并标隔离；存储恢复后补写健康记录中的 watchdog_at、cleanup_deadline、worker_exit。调用线程可能仍等待存储，但子进程终止不等待日志释放。清理实际发送另受绝对截止约束。
- **点击与到达分开证明**：先记录 click_completed，再验证返回目标，匹配后才记录 navigation_reached。intent 保存源页/视口和控件/条目；worker 的同一 dispatch 回执记录实际点击及源页/视口/条目，terminal 记录目标观察。重建同时匹配这些事实；observe/restart、错误源/条目/目标不再证明路径可达。错配保留页面和已有失败，输出证据不足/退出 2。
- **首次观察一次保存视口盘点**：首条 page 事件同时带当前 viewport 与全部已知 pending_viewports。重建先据此建立 frontier，再用实际视口观察逐个消除；page 中列表是当时快照，最终缺测以 frontier 为准。即使首页记录后立刻超时，已知视口也不丢失。

独立回归位于 `tests/test_ui_strict_review.py`。首批五个反例在原提交全部失败，修复后通过；另有及时回执/日志慢、未知终态冲突、真实点击/目标、restart 假引用、源/视口/条目/目标错配等正反例。使用实际匿名管道和 Python 子进程；看门狗断言发生在日志仍被 Event 阻塞时，之后才释放日志。没有设备或外部系统参与。

本轮全量169项本地测试及14组正式CLI归档/离线重建通过，旧归档仍为0/0/1且输入hash未变；环境仍为Darwin arm64 / Python 3.12.13。新SHA的CI与独立复审尚待执行；S2真实读写、Appium及真机仍未测。

## 结论证据与及时观察归档修复

输入远端 `e33794813b7c339e365afca59c9f243967337561` 与本地父 `d976662c65084048878c9189721990e2d8e978bf` 的完整 tree 均为 `dd8bfddbbe03b689f5a7d7b5e3aef5c368b2a662`，已只读核对；两个 commit 身份保持区别。

- 结论驱动证据检查：`click_completed`、`navigation_reached`、`known_expansion` 均要求 operated 状态及真实匹配的 tap；变成 observed 也需接受完整证据检查。到达结论仍核对源页、源视口、控件、条目及目标观察。错误结论转为证据不足，保留已有页面和失败，退出 2。
- 及时决定与慢归档分离：运输在同一锁内封存截止前完成的决定，terminal 落盘跨截止时仍向探索器返回已接受观察。探索器先验证首页锚点/目标，然后仅归档页面、已知视口和控件，以及已完成点击/目标事实，再检查是否还有业务时间。后续业务派发继续受绝对截止约束；整轮退出 2。迟到回执仍为 unknown，清理独立看门狗保持不变。
- 视口清除需真实 scroll 证据：viewport_observed 必须为 observed，带完整页/视口/dispatch 引用；intent、实际运输回执、目标观察须匹配同一页及所请求视口。缺字段的坏后缀在类型解析阶段截断并保留有效前缀；语义不匹配标记证据不足，待测视口不被清掉。

新增 `tests/test_ui_conclusions.py` 共 8 项（含子用例）。同一测试文件在原始本地父提交导出的源码上执行，8 项均未通过，汇总 failures=8/errors=2（含三个子用例失败）；其中 observed 假到达无既有失败时原实现错误退出 0，有既有失败时错误退出 1。修复后 8 项通过。及时首页和 tap 两例均使用实际管道/子进程，在 350ms 预算的约 325ms 接受回执，terminal 写入注入 430ms 延迟；断言页与视口保存、真实请求序列截止后只有清理、在线报告等于离线重建。坏视口后缀另经实际 rebuild-ui 子进程验证部分报告。

本轮 Darwin arm64 / Python 3.12.13 全量 177 项通过（原 113 项保留）；14 组正式 CLI/重建验收通过，旧归档退出码 0/0/1 且输入 hash 未变。只调整旧及时回执测试的返回契约：completed 观察可归档，后续 check_business 仍报 time_limit；不是放松截止。设备/Appium/S2、Python 3.11、新提交 CI 与独立复审均未执行。发布仍经 dots → Muse 更新原 Draft PR，独立 Astra 审准确新远端 SHA。

## 视口覆盖不变量与目的字段一致性

本轮公开父 `2fe0f020e34265d0434eb593a3519c94775597af` 对应本地父 `c5f407a621aaf4c0e29e995b60ef149dac5bf09f`；共同 tree `8c8d2c15ddc5ba991a776e8b98cdb60eaa659cda` 已只读核验。

覆盖语义固定为：已知视口集合来自 page 盘点，已确认集合只增不减；最终视口 frontier 为已知待测减已确认。page 和 viewport_observed 共用 matched_observation 准入，核对 completed 派发、操作及实际回执、源上下文、动作参数、允许的目标页/视口。page 新增 dispatch_id；缺引用或错绑的页事件不确认覆盖、不更新已有页。无视口字段的历史手写 page 仅为页面清单，不确认任何视口。

| 写入/重建路径 | 不变量 |
| --- | --- |
| 首次 page、浅路径重访 page、重复 page | 带视口的记录都需同一证据检查；绑定 restart 的 H/0 不证明 H/1 |
| viewport_observed 与伪装成其它 reason 的 observed 视口行 | 均进入证据准入，只有真实同页 scroll 及相同目标视口可确认 |
| viewport_pending、scroll_limit、重访视口待办 | 不覆盖已确认集合；统一从集合构造视口 frontier，不使用最后一条 coverage 代替覆盖事实 |
| 已确认视口上的路径待办 | 单列 path_work，表示路线仍可能需重走；observed_viewports 保留已确认覆盖。操作预算/时间中断仍退出 2 |
| click_completed、navigation_reached、known_expansion | 所有非空 actual_target 均须等于 terminal 实际页；成功到达还须 actual_target 与 target 都存在且相同，冲突保留故障并退出 2 |

新回归 `tests/test_ui_coverage_invariants.py` 共 8 项，含字段缺失/页视口错绑/close 引用/结论改名/点击与复用路径结论等子用例。相同文件在原始父源码上全部未通过（汇总 failures=12/errors=1，含子用例），修复后通过。三个准确反例分别断言：restart #1/close #2 且零 scroll 时坏重复页不清 H/1、保留既有失败；scroll #4 已确认 P/1 后从 H→Q→P 重访且预算 9 时仍保留覆盖；tap #7 H/1→B 的成功结论混入 W 时正式 rebuild-ui 退出 2。可信正例核对实际 terminal 与所有页、目的字段，在线与重建一致。测试使用实际子进程/匿名管道，坏日志使用有效滞后 checkpoint。

Darwin arm64 / Python 3.12.13 全量 185 项本地离线回归通过，包含原 113 项及所有截止/迟回执/独立清理看门狗回归；14 组正式 CLI 验收通过，旧归档 0/0/1、输入 hash 未变。公开新 SHA 的 CI、独立复审及设备/Appium/S2 均待后续，未发生远端写入或权限变更。
