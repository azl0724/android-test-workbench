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
- JSONL 是重建真源；event_seq/dispatch_id 校验，重复完成幂等、冲突/残尾为不完整。checkpoint 含字节位置/前缀 hash，目前重建总从 journal 起点重放，旧缓存不覆盖新事实。不访问设备、不重派动作。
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

## 本次本地执行回执

- 环境：Darwin arm64、Python 3.12.13；没有 Python 3.11 本地执行回执。
- `python -m unittest discover -s tests -v`：142 项通过（原 113 项与新增 29 项），退出 0。旧驱动协议测试新增了准入边界 mock，其 ADB/HTTP 本来即为模拟；新增测试独立验证未 mock 的真实入口零 I/O。
- `scripts/verify_ui_s1.py`：8 个正式 CLI 归档案例，退出码依次 0/0/2/2/2/2/2/2，离线重建退出码一致；fsync/queue 两例底层业务请求均为 0，挂死例为已接收的 1 次 restart，未知状态保留且设备对象隔离。
- 三份旧归档：fixed-shelf=0/passed、fixed-help=0/not_observed、crash-repeat=1/reproduced，输入 SHA-256 全部未变。
- 本地结果不是 CI 或真机通过；提交级 CI、独立代码审查和后续正规驱动/Android 夹具证据仍待接续。
