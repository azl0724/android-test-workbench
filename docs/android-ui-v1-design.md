# ANDROID-UI-V1-20261201：Android UI 自动化首版设计

状态：按 Astra changes_requested 修订，待同一审查者复审；本文是提案，不是实现或验收证明。

## 1. 输入、责任与范围

- 权威任务：[产品 Issue #4](https://github.com/azl0724/android-test-workbench/issues/4)，创建时间 2026-12-01T12:36:18Z；首次设计阶段通过产品连接器回读正文及空评论列表。本次修订输入为 dots 转交的 Astra 审查和 Muse 21:09 补签，未重新请求网络。
- 固定启动基线：`0eadc6b9e08bda2056dcfafe6d5f64bb0895fd0b`。
- 固定基础 tree：`69bc3f70e0f7f2e046d8478c277c2b2461366791`。
- 收件角色 Codex，输入链 Muse → dots → Codex；不以角色署名推断服务端模型身份。
- 内容责任：CTO 定范围/验收，Codex 设计/实现/验证，独立 Astra 审查；结果沿 Codex → dots → Muse。dots 安排独立 `gpt-6.2-astra/max` 审准确提交，明确通过并通知后才实施。作者不自批、不合并。
- 本次仅修订本文。设计保留整单：探索、数据授权、跨应用、自动与手写用例、异常韧性、多设备、HTML 与新旧版体验对比。首切仅单设备有预算四层 DFS 及结果留存，不用首切替代整单。
- 修订父映射：远端 PR #5 head `daad97ad5d037102305bfb1d962689a92847c8b6` 对应本地 `856fff7e3306cf79675a0cd8bdc4a57ebedb7889`，两者 tree 均为 `7030feb0b76a195096bf88e297bd544ce57829ad`。远端映射来自交接，本地对象已回读。本次本地增量以该本地提交为父，保留前版；Muse 在同一 PR 的准确远端父上更新，分别登记新 SHA，不混称同一 commit。
- #1 的离线 compare 保留兼容；#3 的真机验收、混合辅助包、设备安全策略、资源归属独立。本任务不借其现场状态宣称验收，也不修复或使用该设备环境。
- 本轮没有设备命令、安装、会话启动或真机测试；没有调用 dsh/DeepSeek。后续仅经既有公开绑定交付脱敏有限子任务，回执绑定输入/输出 hash；秘密及真实设备标识不进入模型输入。

## 2. 固定源码观察与接入决策

本地独立工作副本来自已核验浅仓对象；启动基线有 3476 个 tracked paths，设计版另加本文。浅边界在固定启动基线，历史父对象缺失不用于重写基线。origin 为产品仓 URL；不混用其他候选工作树。

| 固定版本位置 | 当前事实 | 本任务接入方式（拟议） |
| --- | --- | --- |
| `workbench/explore.py:explore` | deque/popleft；默认 12 页、3 个路径动作、40 次候选操作；滚动也进入 path | 保留旧 explore；新增独立 DFS 状态机，复用解析但不沿用动作数作层级 |
| `workbench/explore.py:_screen` | 指纹含 text、控件状态；权限和外部包整体受阻；导航白名单与风险分类 | 版本化页面/视口身份及操作策略；未知保持受阻，不靠扩展“允许”关键词自动放行 |
| `workbench/android.py:AndroidDevice` | ADB 元数据/退出记录、Appium UI 操作 | 注入时钟、超时、会话边界与设备健康结果；不将生产 ADB 暴露给离线夹具 |
| `workbench/cli.py:execute/status` | schema=1；完成后写报告；有页面且无 issues 时可能退出 0 | 新策略单独汇总完整性和判定；0 不表示业务通过；增量落盘 |
| `workbench/rules.py`、`probes.py` | 手写规则、导航建议及特定收藏检查 | 兼容原规则；新回放增加前置、策略、断言类型和数据归属 |
| `workbench/report.py`、`compare.py` | Markdown/JSON；compare 只对一个旧问题与一次 retest | 保留旧输出契约；新 HTML 与任务对比另设版本化输入，不偷换旧 compare 语义 |

新入口拟议：`python -m workbench run --package com.example.fixture --strategy dfs-v1 --max-depth 4 --max-pages 50 --max-seconds 900 --max-actions 500 --task-config TASK.json`。基线已有 package/max-depth/max-pages/max-actions；新增 strategy/max-seconds/task-config 及其分派尚未实现。本轮不执行此命令。

- 未传任何新配置的旧调用保留 legacy 默认 12 页/3 深度/40 次候选操作与 schema=1，旧 `--max-depth 0 --max-actions 0` 仍合法。出现 task-config 或 max-seconds 却省略 strategy 时连接前报配置错误、退出 2，不落回 legacy；显式 legacy 同样不接受这些新配置。
- dfs-v1 的 max-depth 仅允许 1..4，首页为 1；max-pages 为 1..500，max-seconds 为正数且上限 86400，max-actions 为 1..10000。缺省 4/50/900/500。冲突或未知配置在连接前报错。
- 首切不支持的请求（如 multi-device）在预检列明并停止启动，绝不忽略参数后声称覆盖。
- 模块边界：`dfs.py` 纯状态机；`policy.py` 动作决策；`journal.py` 事件/检查点；后续 `replay.py`、`scheduler.py`、`task_compare.py`。Adapter 返回结构化观察/错误；报告层只消费记录，不再次操作设备。

### 2.1 一句话任务与最小配置

“只读探索测试夹具首页起最多四层”编译为下例。所有值为合成示例，authorization_ref 仅指向既有批准记录，字符串本身不授予权限；运行方须验证其签发来源、有效范围与设备/驱动许可。省略 data_scope 等同 read_only。普通权限/协议需额外明确授权，编译器不推断或代批。

```json
{
  "schema": "android-ui-task/1",
  "task_id": "fixture-navigation",
  "strategy": "dfs-v1",
  "package": "com.example.fixture",
  "start": {"anchor": {"id": "com.example.fixture:id/home_title"}},
  "data_scope": "read_only",
  "authorization_ref": "APPROVED_FIXTURE_SCOPE",
  "driver_profile_ref": "APPROVED_DRIVER_PROFILE",
  "permissions": [],
  "agreements": [],
  "limits": {"max_depth": 4, "max_pages": 50, "max_seconds": 900, "max_actions": 500},
  "completion": {"kind": "bounded_navigation_frontier_exhausted"}
}
```

CLI 显式值与配置同字段须相等；冲突不设隐式覆盖优先级，连接前退出 2。缺项才应用本策略默认值。未知字段/未识别授权来源同样不启动。S1 显式 dfs-v1 遇到 `--check-saved-item`、任何 `--rules`（包括写规则）、非只读 scope、普通权限/协议自动处理或跨应用请求，预检受阻/退出 2；创建会话数为零，不借 legacy 执行收藏。S2 才开放经统一 gate 的规则/写入/提示。无新参数的 legacy 规则解析与旧报告保持兼容，但所有设备入口（包括 legacy run/retest）均受下述驱动准入约束，兼容不豁免平台策略。

### 2.2 建会话前的驱动准入（S1 门禁）

固定基线 `AndroidDevice.__enter__` 直接创建会话；仓内参考 UiAutomator2 在 API 28+ 的初始化/清理可能写 hidden API 全局策略（`references/appium-uiautomator2-driver/lib/uiautomator2-server/session.ts`、`lib/driver.ts`）。零点击及只读 data_scope 都不足以证明设备策略未变。

准入在 POST session 之前完成，校验受信批准的驱动/服务端版本和产物摘要、设备 API/策略描述、完整 capability、辅助包及初始化/运行/清理副作用清单；许可须覆盖生命周期，且不依赖本轮写全局策略。仅使用测试夹具适配器或已批准、符合现有策略的正规驱动。准入信息缺失、版本漂移、启停副作用未证实合规时，环境受阻、退出 2，创建会话调用为零；不通过创建“探测会话”来验证，不修改 hidden API 策略、不补开权限、不替换平台取证通道。清理也服从同一策略；部分创建/清理未确认则隔离，不将“恢复默认值”视为天然获准。旧离线 compare 不创建设备会话，不受此门禁影响。

## 3. 首切：确定性四层 DFS

### 3.1 页面、视口、边和深度

页面记录 `page_id, identity_version, package, activity, stable_structure, state_markers, first_path, min_depth`。完整 SHA-256 作为索引并保留规范化签名以核查碰撞；运行内不含真实输入值的公开副本用于报告。

- 去除时钟、几何、焦点及明确动态字段；保留选中 tab、业务状态和稳定标题/资源结构，防止同框架不同内容合并。仅有相似布局不算同页。无法确定身份时记录 `identity_uncertain`，按保守新状态计数受预算限制，不声称唯一页覆盖。
- 仅已确认同一逻辑页容器内的滚动改变 `viewport_id` 而不加深度；横向分页/换文章属于导航，未知手势按可能导航处理。实际 max_depth 边界仅允许已确认的同页容器滚动，未知滚动也截断，先判定后派发，绝不先滑到下一页再回退。滚动每页最多 10 次，连续两次相同视口且无新控件即停。不同文章不因布局相同合并，数据条目标识使用运行内别名。
- 导航到新逻辑页增加 1 层；返回、恢复、系统权限/协议覆盖层、等待、同页滚动不加层。标签页切换若产生不同逻辑页按导航计层。非系统业务对话框按独立页计层，避免隐藏第五层。
- 跨应用任务的中间页照常计导航层；系统选择器覆盖层通过声明的 excursion 状态管理。达到深度上限而终点尚未完成时标截断，不跳过终点却判通过。
- 去重分离页面盘点与剩余深度展开。令 r=max_depth-depth，记录页面 best_remaining_depth 和每条边 expanded_remaining。实际重访产生更大 r 时，已测只读边也重新具备传播资格：先重新定位/授权并通行到已知子页，再以 r-1 调度子页未完成展开；子页获得更大 r 才继续传播。传播不是纸面标可达，缺实际通行证据仍受阻；重复通行计派发预算/时间，记录 framework_revisit 而非新用户动作。普通探索一次限制不拦截这类有更大 r 的重访。每个 page/edge 的 r 最多提升 max_depth 次，当前栈回边仅登记不递归，防环仍受总预算约束。
- 控件记录包括非点击控件，至少含包、resource-id/class、脱敏 text/desc、可见/可用状态、定位候选、所属页面/视口。无唯一选择器可盘点但不点击；定位多义不降级成盲坐标。

### 3.2 状态机和遍历顺序

状态：`PRECHECK/DRIVER_ADMISSION → WINDOW_GUARD → OBSERVE → INVENTORY → SELECT → AUTHORIZE → DISPATCH → WINDOW_GUARD → OBSERVE_CHILD → DESCEND/RETURN`；异常进入 `GUARDED_CAPTURE → RECOVER`，预算/中断进入 `CHECKPOINT → FINALIZE`。观察授权与动作授权分开，按 §4.1 约束观测/取证。

栈帧保存 `page_id, depth, path, pending_edges, viewport_seen, next_index`。候选稳定按资源 ID、语义标识、树内序排列；某边下探完再处理同页下一边，确保 DFS 而非 BFS。每次动作前重新读取页面、重新确认定位和授权，页面变化时刷新候选。

1. 从声明首页观察并记录第 1 层；起点不符或有未知覆盖层，记录前置受阻，不把覆盖层当首页。
2. 先盘点允许观测的本页控件，标记已发现；风险动作先分组受阻。到实际 max_depth（包括 1 或 4）仍盘点，滚动须满足 §3.1；所有可能进入下一逻辑页的操作均在源页截断，记录 depth_limit。
3. 边有许可且预算充足时，先写 intent，执行一次，写实际观察。只有看到匹配目标才标路径可达；页面未变记 `no_change`，同一 page/viewport/selector/action 最多一次普通探索尝试。
4. 新页入栈；已知页面记录环/跨边并按剩余深度传播。回退 Back 后同时校验父逻辑页、目标 viewport 和条目锚点（条目别名/稳定内容键+局部结构），resource-id 唯一仅是定位条件，不是条目身份。列表回顶部时，先在已确认同页容器内有界复位并重验条目；仍有歧义则该边受阻，绝不点击复用 ID 对应的另一行。必要时仅保留数据重启并重走经批准只读路径，同样校验页面/视口/条目；每边最多 2 次恢复，消耗总预算。
5. 写动作不自动重放；重放需要显式幂等证明或通过结果核对证明未执行。恢复失败将当前分支受阻；若首页仍可重新定位，继续其他兄弟分支，否则隔离该设备并保留缺测。
6. 对实际深度边界可能只是同页变化的未知点击/手势保守截断；首版接受少覆盖而不试探下一层，此限制出现在清单。

### 3.3 预算与部分结果

- 使用 monotonic 整轮 deadline，从预检结束、开始设备会话前计时；包括建立会话、观察、等待、恢复、规则与收尾前的业务执行。设备 wall-clock 仅作证据时间。动作调用超时取 `min(单调用上限, 剩余预算)`；不启动超过剩余额度的等待/重试。
- 页数包括首页，计逻辑 page_id。达到上限时当前页已发现控件保留；不再发起未知目的地导航。已发生的跳转产生额外边观察时，将目标记为未索引观察，不加入超额已盘点页数。页限停止探索而非继续点击直到耗尽其他预算。
- `operation_count` 按每次实际 ADB 子进程或 HTTP/WebDriver 请求派发计数，默认上限 500，不按复合 source/tap 方法计一次。定位、前台复核、重复 source、会话创建及内部重试都各算一次；语义步骤、用户动作、观察、等待、framework_revisit/恢复分别计。底层库自动重试关闭或接入同一派发门，未覆盖的内部请求导致驱动准入失败。
- 唯一 coordinator 管理 monotonic deadline 和派发许可；每次发出前在同一串行门内复核 deadline、预扣操作预算、持久化 dispatch intent，再派发。HTTP/ADB timeout 逐次取 min(请求上限, 剩余时间)，不继承基线 30/120 秒常量；复合方法下一请求必须重新取许可。等待同样检查剩余时间但不虚增用户动作。预算不足不发出请求，未决请求按已耗额度保留，不回补后再试。
- coordinator 独立于可终止 worker，在硬截止关闭所有业务派发门（含观察/重试），封存未完成 dispatch 为 execution_unknown，并写部分结果/退出 2。请求可能已被服务端接收，杀 worker 不宣称撤销动作。独立清理期最多 5 秒，仅允许已批准生命周期清理请求，以 cleanup 类别单列预算/时间，绝不恢复业务派发。清理阻塞时到期终止本地 worker，标 quarantined；会话结束未经确认则设备租约保留隔离，禁止分配给新 attempt。进程终止/OS 调度异常也单列实际超额与隔离状态。
- journal 为唯一重建真源：每条事件有单调 event_seq，每次派发有全局唯一 dispatch_id 并关联稳定 semantic_step_id；intent/completion 绑定同一 dispatch_id。coordinator 追加完整 JSONL 后 flush/fsync，checkpoint 原子替换且记录已消费 event_seq、字节位置和前缀 hash。恢复校验前缀后只重放完整后缀；checkpoint 不匹配则由完整 journal 从头重建，绝不由旧 checkpoint 覆盖新完成事件。
- 以 dispatch_id 幂等折叠：intent 和 completion 各只消费一次；完成已追加但 checkpoint 尚旧仍只计一次完成；只有 intent 的派发为 execution_unknown 且计已耗预算。残尾不作完整事件，隔离留存并标尾部缺失/不完整；序号断裂、冲突完成或前缀损坏标证据不足、退出 2，不自动续跑。重建仅处理日志，不访问设备或重发动作；写动作未知时持续保留未知。
- SIGINT、超时、异常写最终 `complete=false`；SIGKILL 仅保证已落盘事件可重建，标尾事件可能缺失。磁盘失败立即停止新动作，保留已有文件及 stderr，不以空报告报成功。
- 输出为唯一新运行目录；不覆盖原验收。每设备 journal、checkpoint、manifest 及摘要均独立，manifest 记录长度/hash、版本和 finalization 状态；临时文件使用同目录原子替换。恢复入口重新校验 app 版本、起点、策略 hash、任务 hash 和数据前置，变化时建立新 attempt 而不是续旧结论。

## 4. 操作策略与数据授权（全切片共用）

每个动作在执行前经统一 policy gate，返回 `allow | block | needs_authorization` 和 reason、作用域、策略版本及依据。受控配置引用经验证的既有授权，不是授权来源本身；一句话编译结果、界面文案及普通权限提示都不扩大批准范围。自动探索、手写规则、自动规则及恢复都经过相同 gate；平台生命周期先经 §2.2 准入。

| 模式/对象 | 决策 |
| --- | --- |
| 省略 data_scope 或 read_only | 只读导航；疑似写动作集中进入 pending_actions，保留路径、意图及需要的范围 |
| run_created_only | 仅写本轮登记创建的数据；登记对象 ID/运行 ID/创建回执；归属不明停止该动作 |
| dedicated_test_data | 仅配置中明确的数据集/账号和允许操作；不推断整台设备都属测试数据 |
| 普通系统运行时权限 | 只有受控测试配置声明请求 App、权限集合、用途与动作对应，且识别可信系统窗口/唯一按钮时选择允许；优先本次使用范围 |
| 首次协议/隐私提示 | 仅配置声明的测试 App、版本/文案标识和测试用途匹配时同意；首次提示不等于任意确认按钮 |
| 未知、超范围或用户否决 | 停止该动作，原因分别记录 unknown/out_of_scope/user_denied；返回受控父页后继续其他分支 |
| 账户、支付、持久全局权限 | 不自动放行；账户仅专用测试账号的明确登录用例；真实支付与持久全局权限列受阻并交人工，不用普通弹窗策略处理 |

不打开全局 autoGrantPermissions，不进行策略绕过。重复弹窗按包/类型/权限/触发边计数，最多 2 次允许尝试，之后 `dialog_loop` 受阻并退出该分支。否决/未知弹窗不点击“允许”来摆脱循环。

沿用登录态时记录匿名会话前置，不导出 token；过期时受阻，不自动切换账号。专用测试登录用例引用本地秘密句柄而非明文，输入值仅留数据别名。授权接续是新的策略 revision + attempt，保留旧受阻历史，不覆盖为“当时通过”。

跨应用 excursion 声明允许包/角色、入口、测试资产别名、返回锚点、终点断言及超时；只操作这条任务链。例：头像变更须具备写范围，系统相册选择已准备测试图、返回目标 App 后检查头像预期；只有选图回执不足以判成功。帮助中心抽查固定一篇可读正文再返回；只打开帮助入口不算该任务完成。非白名单外部 App 退出当前动作，保留缺测。

### 4.1 最小观察与证据保存边界（S1 起生效）

先经平台允许的最小窗口身份观测确认目标包/窗口角色及当前许可；不将全量外窗 XML 当身份探针，不持久化外窗正文。身份未明、未声明外窗、系统否决或受保护内容只留脱敏缺项码；不改用其他平台通道补取。目标树解析、截图和日志保存权限分别检查，声明跨应用并不等于允许该 App 全部内容取证。

证据采集复核当前窗口；source 与 screenshot 是独立请求，早先 XML 不证明随后 PNG 归属。只有驱动能力能证明捕获与允许窗口/窗口代际绑定且期间未切换时才持久化；前后身份检查是必要而非充分条件，无法证明原子归属（含切走再切回）则该次 PNG/XML 不保存，记 capture_attribution_unknown。返回的待校验字节仅短暂内存持有，验证失败丢弃，不写临时原图；若工具自动落盘外窗原文则该取证能力不准入。截图不可证时保留已许可的结构化步骤和明确缺项，绝不用旧页图冒充现场。

验收夹具在许可 XML 与截图之间切到未声明相册/账号窗，再含切走切回反例；外窗原图/XML（包括临时文件）数量必须为零。保护内容/系统否决无补采调用，仍能终止该边并继续可恢复的其他分支。

## 5. 记录契约、回放与结论

新策略生成 `ui-run.json`（独立 `schema: android-ui-run/1`），不伪装 schema=1。legacy 路径仍原样输出 report.json/coverage.md/issues.md；旧 retest/compare 对其原输入保持原语义。新产物通过新解析器进入 HTML/任务比较，未知 schema 显式报错；不把新 JSON 直接喂给旧 compare。

| 实体 | 必备字段 |
| --- | --- |
| Task | task_id、目标包/版本、起点、完成条件、数据模式与 fixture 标识、策略 hash、预算、规则 hash、规划版本 |
| Run/DeviceAttempt | run_id、commit、evidence_kind、匿名 device_id、设备规格、时间、健康状态、complete、stop_reason、缺测范围 |
| Page/Control/Edge | 身份版本、min_depth、视口、选择器、路径、动作类型、策略决定、前后 page_id、实际结果、status、reason |
| Step/Dispatch/Event | 稳定 semantic_step_id、唯一 dispatch_id、单调 event_seq、case_id、attempt、user_action/observation/wait/framework_revisit/recovery/cleanup 分类、预期/实际、开始/结束、预算扣款、重试归属、证据索引 |
| Case/Assertion | source=generated/manual、assertion_kind=navigation/business、前置、数据别名、步骤/规则 hash、完成条件、逐次 outcome |
| Evidence/Issue | hash、相对路径、捕获时间、失败缺项、归属 App/environment/insufficient_evidence、关联动作/异常信号 |

覆盖状态和断言 outcome 分开：

- 已发现 = 盘点到控件；已操作 = 有动作完成证据；已验证 = 明确断言已执行（须旁列 passed/failed）；受阻 = 具体前置/策略/环境阻碍；未测 = 尚未执行或预算/深度截断。
- 路径可达只产生 navigation 断言，不推导业务成功。业务预期来自规则或声明的测试任务 oracle；模型猜测仅为待审建议。
- 一用例一次 attempt 的 outcome 为 passed/failed/blocked/not_run；assertion 细节独立保存。总体用例：任一有效失败保留 failed，缺步另标 incomplete；无失败但有缺步为 blocked；仅全部必需断言达成才 passed。
- 通过率按选定报告范围内用例计数：passed/(passed+failed)，同时显示有效分母、blocked/not_run/incomplete。navigation 与 business 分列；零分母显示“无可判定用例”。多次 attempts 显示逐次统计与混合结果，不挑成功一次覆盖失败。
- dfs-v1 退出码拟为：完整且无有效失败 0，完整但有有效失败 1，缺测/受阻/中断/无效输入 2；失败与不完整共存取 2，同时保留失败列表。完整仅表示配置覆盖域的队列已处理，深度外截断始终可见；业务用例数为零时 0 仍不代表业务通过。

退出规则由同一 journal 离线重建，深度外边记 excluded_by_depth，域内未完成边记 pending/blocked，不将两者混为“已处理”。真值例：

| journal 最终事实 | complete / exit | 必留内容 |
| --- | --- | --- |
| 域内全遍历，无失败，仅余 C4→D5 域外边 | true / 0 | 深度截断清单；业务分母为零时“无可判定用例” |
| 域内全完成但有有效断言失败 | true / 1 | 失败证据及次数 |
| max-pages=1，首页 H→A 仍属深度域内 | false / 2 | frontier H→A、page_limit，禁止将它当域外边 |
| 有效失败并且随后中断 | false / 2 | 失败事实与中断/缺测同时保留 |
| 只有 intent，或准入受阻/窗口受阻/残尾损坏 | false / 2 | execution_unknown 或具体受阻/证据不足原因 |

同一日志重建两次输出除重建时间元数据外应相同，已耗 dispatch 和完成次数不变；通过率不由退出码推导。

回放导出确定性步骤、唯一定位候选、前后锚点、前置/后置、授权范围、测试数据句柄和 hash。动态选择器缺可靠定位标 non_replayable；不得保存私密内容作为选择器。自动导航用例与手写业务用例并存，ID 命名空间隔离；同名冲突预检失败。每次重放验证起点、步骤和实际终点，选择器漂移为受阻，不修改断言去“适配成功”。

## 6. 异常、恢复与多设备

崩溃/ANR 采集：单调时序和 UTC、目标包/版本、动作路径、最近稳定页、截图尝试、可获得退出历史/系统对话框/异常窗口日志。只有可归属目标包且落在本轮窗口内的新信号归 App；仅 source 超时或 Appium 错误归环境/证据不足，不凭表象断言 ANR。截图失败注明缺失及错误，最后稳定截图标“非现场”。

每条异常先持久化，再有限重启并核对首页，最多每分支 2 次恢复；故障边隔离，兄弟分支继续。异常日志仅保留相关时间窗与目标进程，正常流程保留结构化最小步骤和必要页面截图；不常开全量日志。权限/平台版本使退出历史不可读时显式标证据缺项。

多设备后续切片：调度器为每设备分配独立 worker、会话、Appium 端点/端口租约、输出目录及预算，manifest 映射匿名设备别名；资源不从 #3 借用。禁止两个 worker 争用同设备。两种模式：

1. mirror：同版本用例/数据前置在各设备执行，按机型显示结果；任一设备缺测保留空格而非从其他设备补通过。
2. shard：按稳定 case_id 分片，记录分配/执行/完成账本；设备失联后的 in-flight 为 unknown，未开始用例才可移交健康设备；有写副作用的未知动作不自动重派。重派用例保留原设备受阻记录与新 attempt。

健康状态 ready/running/degraded/quarantined/finished；断连或会话不可恢复进入 quarantined，有限探测消耗该设备预算。健康 worker 不等待坏设备无限重试；总任务完成以各 worker 完成/隔离汇总，缺测保持 incomplete。框架退出不清除 App 数据、不卸载辅助包、不修改全局权限。

## 7. HTML、截图与新旧版任务对比

HTML 按设备/任务/页面展示控件—功能清单，功能名注明来源（规则或推测）；完整路径、控件标识、动作、实际结果、覆盖状态与断言结论并列。截图按需要去重链接，缺失有原因；输入与界面文本转义，禁脚本/任意 URI，证据路径限定当前输出根目录。公开副本脱敏，截图未完成隐私检查时只公开证据索引，不默认上传原图/XML。报告生成失败也保留 journal，离线重建不启动设备。

新命令拟为 `python -m workbench compare-task --baseline OLD/ui-run.json --current NEW/ui-run.json --output NEW_DIR`，只读输入，独立输出 task-comparison.json/HTML，不改变既有单问题 compare。

比较门槛：同 task_id 和完成条件 hash、同起点定义、可比数据 fixture 版本/重置证明、同策略/规则版本、设备规格/语言等差异显式列出。包版本允许变化；任务语义/数据不相容时结果 `not_comparable`，不输出“体验改善”。同一 task_id 本身不足以建立可比性。

新版先回放旧版用例，再探索新功能。步骤按语义 action_id/控件角色和前后页对齐，使用保序差分，保留插入/删除/修改及两侧位置；歧义匹配标 unresolved，禁止强行一一对应。新增功能另列，不混入旧任务回归率。

用户动作、弹窗确认、重复输入分别计数，框架重试/恢复与 wait 另计并标触发位置。例如旧 [点击打开, 输入, 点击下一步, 点击保存, 点击查看结果] 共 5 个用户动作，新 [点击打开, 输入, 点击确认, 点击下一步, 弹窗允许, 再输入, 点击保存, 点击查看结果] 共 8 个用户动作；结果页自动呈现和断言另记 observation，不计用户动作。精确标新增位置 3/5/6 和重复输入对应旧位置 2；额外驱动重试 2 次不把 8 改成 10。重复输入只比较数据别名/字段，不留明文。

新增确认页使旧回放受阻时保留该次失败/受阻回执，不擅自跳页补成功；在同一起点、可比数据与同业务完成条件下取得真实完成的新版轨迹后，才给出 5→8 体验比较。新版尚未完成则标 comparison_incomplete，仅展示已见差异，不预测完成步骤数。

## 8. 分切交付与固定验收矩阵

所有项均为计划，尚未执行新功能验收。离线状态机、设备夹具、真机和 CI 分列，不互相替代。

| 切片 | 可独立交付内容 | 必测/验收 |
| --- | --- | --- |
| S1 首切 | dfs-v1、驱动/观察准入、只读 gate、预算与 journal | 五层 H1→A2→B3→C4→D5，并设域内回边 A2→H1；精确 DFS 顺序；源 C 发往 D 的操作数为零，C 控件已盘点；环终止且 H 兄弟有结果 |
| S1 准入/入口 | 生命周期、窗口边界、显式分派 | API28+ 参考驱动启停策略副作用未获证实时 session 创建数零、环境受阻/退出 2；切外窗及切走切回夹具原图/XML文件零；TASK 省略 scope 只读，新配置缺 strategy、CLI 冲突、收藏参数/规则均在 session 前退出 2；旧 0/0 参数仍可解析 |
| S1 边界 | 剩余深度传播、视口和条目恢复 | 先 H1→A2→X3→Y4 再 H1→X2，实际再经 X→Y 到 Y3→Z4，重复通行扣预算；max-depth=1/4 时源边界页向下一层操作零（含横向分页）；Back 到列表顶部/ID复用时复位并验条目，歧义不点击；同页滚动不加层，业务弹窗加层 |
| S1 预算留存 | 逐派发门、独立截止、唯一重建 | 900秒/50页/500派发边界及缩小预算；使用真正永不返回的测试子进程模拟最后请求已接收及清理挂起，截止后新业务请求零、清理最多5秒、设备隔离不再租用、部分结果可读/退出2；完成已落盘而checkpoint旧、残尾、重复事件、仅intent、磁盘失败及 §5 真值例逐项离线重建 |
| S2 | 数据模式/普通提示受控处理、跨应用、生成回放+手写、HTML | 三种数据模式、未知/超范围/用户否决、账号/支付/全局权限分别断言；弹窗环退出；相册选择后头像验证、帮助正文返回；自动+手写清单及零分母/混合失败/HTML 注入测试 |
| S3 | 异常隔离、恢复和设备调度 | 注入已知 crash/ANR，故障路径证据可定位且健康兄弟分支完成；现场图失败明确；两设备一台断连另一台完成；mirror/shard 各测一次且不丢失缺测；超时非 ANR 反例 |
| S4 | 旧版回放优先、新功能探索、可比体验差分 | 5→8 逐项定位新增确认/弹窗/重复输入；框架重试/等待不计用户动作；起点/数据/完成条件不匹配给 not_comparable；歧义对齐不宣称精确改善 |

用户入口验收：每切通过 CLI 配置到 planner、adapter fixture、journal、报告的窄端到端链路；检查实际结果内容，不仅检查退出码。S1 使用 fake adapter 与虚拟时钟先完成确定性离线测试，再在独立受控 Android 五层夹具执行，记录截图、层级、动作轨迹及未测入口。真实 App 验收另行准备资源和范围，不使用 #3 当前设备。纯 fake 的“两设备”结果仅标离线调度证明；固定两设备验收还需独立设备环境证据。

### 8.1 同单后续正式读写验收（S2 起，不属于 S1）

据 Muse 21:09 补签，产品每次可选策略与省略时默认只读保持不变；本单后续正式 Appium/UI 验收明确选择 dedicated_test_data。在驱动准入及既有批准范围成立后，用唯一测试标识实际新建条目、编辑、保存，离开并重开后断言持久化内容与唯一对象一致；记录创建回执和对象归属，允许清理本次自己创建的数据并验证清理结果。普通指定写入按这份范围连续执行，不逐项请示；既有真实数据、账号/系统设置及代批均在范围外。账号/全局权限的旧限制不因该补签变化。

报告分别列 S1 离线、S1 只读 smoke、后续正式真实读写证据；只读入口可达或 fake 写入不替代该验收。新建/保存/重开断言任一缺失则读写验收未完成，清理失败独列；不为实现前的设计修订提前上机，也不借用 #3 资源。驱动合规未证实时依 §2.2 零 session、如实受阻，补签不授权变更平台策略。

工程回归：Python 3.11/3.12 离线 unittest；旧 run/retest/compare、旧三份归档 0/0/1 的内容与退出码回归；旧规则 hash 和受保护验收文件保持不变。CI 记录准确 commit/tree/运行链接；CI 夹具通过不等于真机通过。新设计提交只运行既有离线回归，不新增实现测试冒充已完成。

## 9. 审查焦点、回滚与交接

需 Astra 按精确提交审查：四层与视口/浅路径重访语义、页数满额前停止策略、操作总量与时间收尾边界、写动作不确定性、所有执行路径的 policy gate、旧接口/schema 兼容、断言分母及不完整性、任务可比性、多设备隔离与资源归属。

主要限制：无障碍树缺失/纯画布、动态身份歧义、未知业务 oracle、登录/外部服务数据前置会降低覆盖；全部在清单暴露，不以模型推断填通过。页面身份算法先保守再优化，变更 identity_version 时不沿用旧去重缓存。

实施按切片提交并附 fixture 输入、执行命令、输出 manifest/hash、实测边界、准确 SHA。策略可回退 legacy，但生命周期准入仍生效，不以回退绕开门禁；新产物独立保存，回滚代码不删除旧运行证据。原始 references/ 和验收材料保持原样。

本轮交回：纯设计增量、父/tree/commit SHA、唯一文件 blob/SHA256、完整脱敏文件、最小 diff、文档自检及未验证项。Codex 不执行远端写入或申请发布权限；Muse 更新同一 draft PR #5，随后同一 Astra 审新远端 SHA。发布与本地 SHA 分别登记并核对 tree，在显式复审通过前停在设计门。

### 历史首份设计检查（仅固定基线回归，非本次新执行）

- `python3.12 -m unittest discover -s tests -v`（本机解释器路径已脱敏）：113 tests，OK。设备适配测试使用 mock；输出中的 test 设备标签是夹具文字，不是真机连接证明。
- `python3.12 scripts/verify_comparisons.py --output OUTPUT_DIR`（本机解释器及输出路径已脱敏）：fixed-shelf=0/passed、fixed-help=0/not_observed、crash-repeat=1/reproduced；输入归档 SHA-256 未变。
- `git fsck --connectivity-only`、固定 HEAD/tree 回读成功；只新增设计文件。新 DFS、HTML、两设备、崩溃/ANR 注入、5→8 对比均尚未实现/验收；本轮无 CI 运行回执，无独立审查结论。
- 网络 clone 因 DNS 失败，审批调用在收到离线来源后终止；未重试网络。受管 worktree 接口未接受裸仓路径，使用本地 `git clone --no-hardlinks` 新建独立普通工作副本；donor 不变，未修改全局 Git 配置。

### 本次修订映射与验证边界

| Astra 项 | 修订与可验收反例 |
| --- | --- |
| 1 生命周期策略 | §2.2、S1 准入：含创建/清理副作用，证据缺失零 session |
| 2 观测与取证竞态 | §4.1：最小身份、原子归属证据、外窗及切走切回零原文件 |
| 3 浅路径重访 | §3.1、S1 边界：已测边传播更大剩余深度，实际到 Z4 并扣预算 |
| 4 滚动与回退 | §3.1–3.2：实际深度边界、同页滚动证明、视口/条目复位 |
| 5 硬截止 | §3.3：逐请求预扣、独立派发门、未知请求封存、5秒清理与隔离 |
| 6 唯一重建 | §3.3、§5：dispatch/event ID、日志位置/后缀、残尾和退出真值 |
| 用户入口与5→8 | §2.1、§7：最小配置、旧参数勘误、策略冲突、真实用户点击计数 |
| Muse 读写补签 | §8.1：S2 后续正式专用数据新建/编辑/保存/重开断言，与 S1 分列 |

本次只做本地文档自检和 Git 对象/差异核对，未运行产品测试、设备命令或网络发布；新行为未实现，全部新增反例仍待实施后验收。历史 113 项和旧 CI 仅证明旧回归，不覆盖本修订提议。审查 changes_requested 仍有效，作者不自行改写为通过。
