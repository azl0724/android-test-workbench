# S1 有限架构修订：唯一事件准入与确定性证据归约

状态：设计提案，待原独立 Astra 审准确文档提交；无实现、运行或验收通过声明。
本单交付只有本文。返工键：`ui-v1-s1-architecture-window-rework-f1f54e88-v1`。
Codex 负责设计，dots 回传 Muse，Muse 管理公开记录；设计明确
通过并经原链接续后才实施。此次不写 GitHub、不改冻结 PR #5 或 DRIVER #7。

## 1. 权威输入、准确基准及不变范围

- [CTO 架构决定](https://github.com/azl0724/android-test-workbench/issues/8#issuecomment-7374204890)。
- [冻结候选复审摘要](https://github.com/azl0724/android-test-workbench/issues/8#issuecomment-7372193584)：
  缺滚动确认字段导致假完成、畸形 dispatch_id 导致有效前缀丢失，均为待消除的 P1。
- 远端固定基准：`0b2e1ff9181ca15d8bb6cc3c2404ccced9dca698`。
- 原冻结实现的本地等价源：`b3947edd59e0c6d96f4bcdfa7ee36eb1b8716e59`。
- 两者完整 tree：`718889974b43ebf19fbdd02366504f984e4e15b9`。本轮已分别读取
  远端 Git 对象、PR head 与本地对象；只认 tree 等价，不将两个 commit 混称相同。
- 上轮设计父：本地 `8901022497709f44da5e448c54a4b8c85eaa8922`，公开
  `75c3a19a8a5a6f866d720f90f1cf0e543a7dffee`，共同 tree
  `2ebf6fd1dd2acd77b7ccc774ec4cd30455c03a17`。
  [准确父版本设计审查](https://github.com/azl0724/android-test-workbench/issues/8#issuecomment-7375323784)
  的三项修订仅影响本文合同，未实施。
- 本次设计父：本地 `1c3a60fdef7670a84f4be472e2767af95b2d3cd4`，公开
  `f1f54e88349a75e508c7407ad028ac3136f50291`，共同 tree
  `34f24fea1bc42f91c9ecbe74c351ac37f07e212b`。
  [本次设计复审](https://github.com/azl0724/android-test-workbench/issues/8#issuecomment-7375832768)
  已关闭深度及finish两项；此次仅修窗口因果合同与目的不符口径，未实施。
- 正式任务仍为 ANDROID-UI-V1-20261201 / #8，源于 #4 全产品目标；本文仅收敛
  S1 事件边界。#7 驱动、S2–S4 与 #3 设备验收保持独立。

保留用户可见语义：显式 `dfs-v1`、首页第1层、最多第4层、业务页/模态占层、
已确认同页滚动与系统覆盖层不加层；页面去重、回退、浅路径重访和预算截止继续存在。
已知同页视口在深度边界仍属域内；未知手势在边界不派发，但保留
scroll_unconfirmed/退出2。只有证实跨层的入口才列深度排除；禁派发不等于已完成。
窗口/动作授权、建会话准入、截止和清理隔离要求不放宽。

新预算只用于 dfs-v1。legacy run 的12页/深度3/40次候选操作默认、合法的零深度/
零动作、retest/compare、schema=1报告和三份旧归档不变。首页可达、退出0与业务
断言通过分开；业务分母为零仍显示“无可判定用例”。真实DFS验收另列，离线设计
或日志正确性不代替它。既有 `docs/android-ui-v1-design.md` 的产品全范围继续有效。

## 2. 固定源码诊断与有限拆分

当前 `workbench/ui_journal.py` 集中解码、重建结构校验、关联、归约、文件及报告
发布。`rebuild` 有一套外层类型检查，`reduce_events` 内仍直接取字段和字典引用；
page 的旧记录分支与点击生成页面分支对滚动元数据使用不同条件。`Journal.publish`
已经调用 rebuild，故问题不是简单增加一次调用，而是消除准入内部的分叉和默认值。
以上为本轮静态核对，两个具体反例本轮不执行，留作后续独立可重放验收。

只拆这条边界，不重写调度器、设备适配器或报告体系：

```text
bytes / producer record
  → framing + strict JSON
  → version migration (pure)
  → admit_event (pure, all nested fields)
  → transition (pure, references + atomic delta)
  → immutable State
  → project_report (pure)
  → atomic files + manifest (I/O only)
```

唯一公开合同为 `accept_record(state, record, source_context) -> Accepted | Rejected`。
内部可分函数，但不存在消费者自行调 reducer 的第二入口，也不暴露可绕开类型校验
的原始 dict reducer。source_context 只含版本、序号和已验证字节位置，不携带设备
能力。live 与 rebuild 均通过此入口；DFS只生产事实，禁止直接写报告完成状态。

## 3. 准入：先归一化，后查关联，最后改变状态

### 3.1 版本及公共形状

新写入日志使用独立 `journal_schema="android-ui-journal/2"`（start必填）。
报告继续 `android-ui-run/1`；不将日志版本变更伪装成旧报告 schema 变更。
每条外层为 `{event_seq, kind, data}`，新版本封闭字段集合；未知事件/字段版本
显式报 unsupported_journal_version 或 invalid_field，停止该后缀，不忽略后继续。

解码层逐行保存原始字节位置；严格UTF-8、JSON重复键检测、拒绝NaN/Infinity、
设置最大单行字节/嵌套深度/集合长度。具体限值常量随实现提交列明，并覆盖边界值，
超限同样产出部分报告而非裸异常。整数检查用精确类型，True不是深度、序号或视口。

所有被用作索引的值先验为有界非空字符串：dispatch_id、page/control/item/target、
identity_version、signature、reason等各按事件角色验证；不可用字段显式Absent/
Unknown，不使用列表、字典、数字、空串或null进入 hash/set/引用查找。
dispatch_id 至少覆盖 intent、terminal、late_receipt、page、各类coverage和全部
嵌套receipt引用；验证由结论类型决定，不靠 status 的某个值触发。

path 为非空字符串元组，depth由实际path推导，homepage=1；remaining由本轮固定
max_depth推导，禁止独立声明相互矛盾的深度。viewport为非负整数；同页view数量
已知时，viewport在范围内。collection逐元素验证后才冻结为tuple/frozen record。
所有事实使用深度不可变值；输入dict的后续修改不得改变已接受状态或重建结果。

### 3.2 显式 Unknown，不从缺省推导 false

归一化观察包含：window_scope（allowed/blocked/unknown）、page_identity、viewport、
anchors、controls_inventory、scroll_evidence、actual_visit，以及对应receipt。

- controls_inventory=`Known(tuple)` 或 `Unknown(reason)`；Known空列表表示确已盘点
  无控件，Unknown不是空列表。
- scroll_evidence=`KnownNone`（已确认无更多视口）、`SamePage`（已确认同页可滚动，
  带有界待测视口）、`NotSamePage`（已确认该手势不属同页）、`Unknown(reason)`。
- views、same_page_scroll、anchors等旧字段由迁移器一次解释；缺值统一Unknown。
  禁止 `.get(...,False)`、`bool(missing)`、空集合或字段存在性绕过语义验证。
- Unknown观察可形成部分事实/已到达占位，但必须原子地产生 observation_pending 或
  scroll_unconfirmed 等待办；其依赖闭包未消除前无完整结论。身份/来源也未知时仅
  保留不透明受阻证据，不登记已验证首页或视口。
- v2 必填字段缺失是损坏；生产者需主动发显式Unknown。v1允许缺失的字段按§7迁移
  为Unknown，绝不当完整false。字段存在但类型错误仍是损坏，不降格掩盖错误。

### 3.3 全部事件族的准入与效果

| 事件族（保留外部命名） | 必须验证的核心内容 | 允许的事实效果 |
| --- | --- | --- |
| start | 日志版本、package、limits、evidence_kind、任务摘要；全日志唯一且首条 | 冻结范围和预算；无页面/完成事实 |
| intent | 唯一dispatch_id、operation/category、预扣、源页/视口、actual/source path、动作与条目、截止上下文；按operation闭合variant | 记录预扣和未决派发；初始execution_unknown |
| terminal | dispatch引用、status、同操作receipt、executed状态；有观察则嵌套全校验；null点击回执不附造观察 | 锁定派发终态；点击仅建立已点及destination_pending；及时观察与子待办原子接纳 |
| late_receipt | 已有dispatch、合法已封存终态、原因及只作附件的回执 | 追加迟到证据；不把unknown翻成completed |
| window_transition | §4.1完整来源、操作关联、双窗口代次及连续事件区间；嵌套字段按封闭类型验证 | 仅提供跨窗因果证据，须与D2稳定获准观察联合核验才确认到达；单行不清待办 |
| page | 合法观察引用、路径/层级、identity_version/signature、盘点及视口状态 | 确认/补全同一事实；无独立证据不新造页面；同dispatch冲突零副作用 |
| coverage/control | record_type明确；库存、display、blocked、深度排除、click_completed、navigation_reached、known_expansion、expansion_completed各自闭合variant | 状态投影或完成证明；不由任意status取消库存 |
| coverage/viewport | 明确类型、页/视口、实际访问路径及remaining、scroll派发引用、观察及库存绑定 | 已观测全局事实与本路线工作分别处理 |
| coverage/failure | 有界稳定reason、可选且经验证的关联字段；与既有synthetic失败兼容 | 保留失败记录，不凭失败行制造操作证据 |
| error | 稳定reason及类型正确的frontier附件 | 保留首错、追加后错；不清待办 |
| health | ready/finished/quarantined合法迁移及清理证据引用 | 隔离是粘性的；单行finished不解除未知会话 |
| business_finish | bool声明、对应业务截止事实 | 仅声明业务工作结束，仍核对域内义务与截止；不等同cleanup完成 |
| finish | bool声明、单一终结边界；v2完整性另需§5绑定确认 | 仅候选终结；不覆盖派生完整性、失败或待办，单行可读不等于持久完成 |

operation至少闭合restart/observe/tap/back/scroll/close及基准已有的具体运输操作；
实施前从固定producer枚举其全集。若发现遗漏，先在合同表新增受审variant与测试，
不允许通用未知操作自动进入完成路径。coverage细分仍映射既有用户报告状态。
control ID为合法 `__viewport__` 时仍是控件，类型不得从字符串推断。

## 4. 原子归约：证据与工作义务的统一不变量

### 4.1 状态分区及关联原则

State至少独立持有：dispatch事实；按观察派发索引的不可变page事实；已确认全局
page/viewport集合；按实际路径与剩余深度索引的route_work；控件库存与子展开义务；
完成展开证据对；已知失败/首错及后续错误；预算预扣；隔离/结束状态。

任何证明完成的引用必须匹配实际派发及其因果链：源页、源视口、control、item、
operation、receipt.executed、实际访问path/depth/remaining一致。requested path和
expected_target只保留预期；actual_target及其他标为实际观察的字段须与观察回执一致。
observe/restart零点击记录不得单独证明某控件已操作。

真实Appium支持两个独立派发：click D1成功返回null，只证明命令完成，原子建立
click_completed及destination_pending(D1)；随后GET /source D2独立预扣、持久intent、
取得最终发送许可。D2显式引用caused_by=D1，固定同一attempt/session及既有授权范围，
分别绑定D1源窗口W1与D2目的窗口W2的真实native标识和代次，不要求两者代次相等。
D1绑定已核源页/视口/控件/条目锚点、动作前稳定获准窗口及完成序号；D2绑定采集
开始与结束的稳定获准窗口、观察序号及库存。窗口核验沿用取证边界；同包不自动授权。
D1与D2之间不得插入其他改变页面的动作。相同窗口时仍核对页面连续性；窗口变化时
须另有独立可回放转换事实，不从click的null回执、同包或时间先后推导因果。

转换证据为不可变window_transition事实：包含证据提供方及版本、已批准来源引用、
attempt/session、cause_dispatch_id=D1、W1/W2各自标识和代次、转换事件序号、
覆盖D1至D2的连续事件区间、与D1绑定的操作关联凭据、原始事件证据摘要和授权引用。
来源须事先获准且能够独立证明操作与窗口转换关联；字段或摘要本身不建立可信性。
准入核对关联凭据、事件无缺口/无其他致页变化动作、源为D1的W1、目的为D2稳定W2，
并在重建时用冻结的来源合同及留存事件重验，禁止仅信任布尔caused_by声明。
字段形状/引用自相矛盾按损坏处理；缺少可核因果、来源未知或事件缺口保留已点和
destination_pending/2。官方驱动若只提供click(null)和source而无上述可证关联，
跨窗口到达保持待证；不新增设备权限、辅助包或推测性转换事实。

正例：D1由W1首页打开同一目标App中已获准的业务对话框W2；转换证据与D2匹配，
才原子登记W2为第2层独立业务页及其库存，保留一次实际点击。系统覆盖层仍沿原层级
定义。跨包、不在既有授权范围，或D2读页期间窗口/代次漂移，均不确认该目的页；
保留已点与目的待证/受阻及退出2，按原取证策略不保存越界内容。来源缺证据不是
伪造日志；伪称已确认或错绑另一派发则是合同冲突。异步/外部变化未经证实不归因D1。

准入校验D1先完成、D2后发起及后完成，二者同尝试、同会话且中间动作序列无冲突；
错绑另一点击、跨尝试或矛盾实际字段为日志损坏，保留有效前缀。合法D2观察到B而
expected_target=A时，保留真实B及其库存/待办，记录destination_mismatch目的不符，
不是journal_damaged；只对B记录实际到达，不生成到达A或完成A预期的证明。
目的不符本身不计业务失败或业务分母；仅已声明业务断言实际失败才计失败并依原退出
优先级处理，原路线未完成义务仍保留。D2观察及D1目的绑定原子接纳；无充分因果证据则
保留目的待证。夹具可单回执携带原子观察，仍走同一事实关联合同，不要求真实驱动伪造它。

截止落在D1与D2之间：保留已完成点击、destination_pending和已耗额度，D2底层
GET /source请求数为零，退出2；不借“补取证据”越过业务截止。D2已发而迟到沿用unknown。

点击完成、目的到达、库存已确认、子树展开完成四种事实分列：已点不等于已到达；
已到达不等于已盘点；已盘点不等于展开完毕。known_expansion复用的remaining与
完成dispatch_id成对更新，只有整条展开成功才提升；受阻浅路线不得替换健康深路线
完成证据。复用须剩余深度足够且条目/页身份一致，禁止只用“曾经点过”消除新义务。

### 4.2 单事件事务与中断点

`transition(S,F)`只在临时不可变candidate上计算引用检查与delta；全部成功才返回
新State。错误返回Rejected(code,seq,offset,field_path)，S字节等价不变。外层记录
terminal damage诊断并停止后缀，禁止部分update后捕获异常继续下条。

携带观察的terminal中合法、及时的观察接纳为一个原子事实组：已达页面/视口＋此次已知控件
库存＋待测视口＋actual route义务；未知库存则产生明确inventory_pending。page/
navigation_reached后续行只确认相同事实，不能成为“若SIGINT没写就丢待办”的窗口。
viewport_observed可确认全局覆盖，但只有同时建立其库存子义务后，才消除同路线
的视口获取义务；晚写inventory不再是清除旧待办的前提漏洞。

原子性是“每条完整持久记录”的逻辑事务，不承诺业务动作与磁盘同时发生。完整
terminal尚未落盘时，已有intent仍为unknown、预算已耗；不凭进程内知道的结果
恢复成功。terminal已在业务截止前被运输协调器接受，仅磁盘归档晚于截止时，允许
归档该已确定事实；禁止新的业务派发。现有最终发送许可、迟回执及5秒有界清理
合同保持，新的日志层不另造时钟规则。

### 4.3 重复、冲突与覆盖单调性

- event_seq是严格连续持久顺序，不因事实幂等而忽略序号重复/跳号；语义同事实可
  在新的合法序号重发。以事实键及规范化内容识别重复，预算、失败和覆盖只计一次。
- 同dispatch的receipt/page事实重复完全一致为no-op；冲突先报错，原identity、
  signature、inventory、pending_viewports、coverage、visits与frontier均不变。
- 后续独立观察可在同页聚合降低min_depth；first_path保留首次合法到达路径。
  不覆盖既有观察的四字段；报告保留逐观察事实，聚合摘要带明确来源。
- 全局已确认视口不退回pending；路径重访仍可能有route_work。深路线第4层盘点
  不清浅路线第3层的未展开控件；同深度已完成证据重复可复用，不重列无效待办。
- 环检测是当前栈的调度事实，不是点击/展开证据；另一条合法路径重访重新评估。
- 域外深度排除、显示控件不计域内frontier。未知手势在边界不发操作；同页已确认
  的滚动预算限制仍保留域内待测视口，不用excluded_by_depth掩盖缺测。Unknown即使
  首屏空且max_depth=1也保留scroll_unconfirmed；仅证实跨层才可深度排除。
- `finish(true)`前所有域内义务必须已有可追溯证明；父展开完成不能跨越未盘点或
  未完成子边。提前完成声明视作语义冲突，保留前缀及exit2，而不是last-write-wins。

## 5. 持久化、最后有效前缀与报告发布

Journal.append首先通过同一accept_record做预检；通过后写单条记录、flush/fsync，
再提交内存State与checkpoint。finish适用下述额外终结确认，普通checkpoint不作完成证明。
预检Rejected不发动作或写伪正常记录，封存错误并
从已持久前缀发布部分报告。若flush/fsync状态未知，停止本轮；不重发动作，不回退
预算，再读磁盘得到确定可解码前缀，标记storage_unknown/exit2。

checkpoint只作索引/加速，保存seq、原始字节offset、prefix_sha256及合同版本；
领先/越界/非行边界/摘要错配都显式失败。落后checkpoint校验通过后重放完整后缀，
禁止只取checkpoint的旧intent覆盖已落盘terminal。序号等长改写也须摘要校验。
checkpoint摘要冲突时无从定位哪字节被改写：不信任该checkpoint，保留可解码、
语义自洽前缀的原证据和失败/待办，但统一标integrity_unverified，禁止完整结论。
该情况不宣称内容已被认证；原文件保持只读，不自动“修好”摘要。

坏JSON、坏嵌套类型、未知版本或引用矛盾：在第一坏记录之前停止；保存原始日志、
坏记录位置和原因，不让KeyError/TypeError打断报告写出。损坏后缀不清零先前页面/
失败/待办。残尾也不执行其部分字段；完整行后的EOF而无finish属于incomplete_run，
退出2；半行属于journal_damaged，退出2。未读到合法start时只发布零可信事实和错误。

报告文件采用新临时文件＋fsync＋原子替换，最后发布manifest绑定journal/checkpoint/
ui-run摘要；中断不得用一份新报告配旧manifest伪装一致。输出不覆盖输入原日志或旧
验收档案。manifest仍不是授权或真实性签名。日志目录写不出报告时清楚报告I/O失败，
保留原文件及进程退出2，不声称已生成完整结果。

### 5.1 v2 最终持久化确认（定版）

只增加一个终结侧文件final-confirmation.json，不增加每条事件的确认链。其封闭字段
为schema、finish_seq、end_offset、prefix_sha256；摘要覆盖原始日志开头至完整finish
行（含换行），offset指该行后首字节。finish须为最后一条事件，尾随事件/残尾或字段
不匹配均不认可完整性。侧文件是持久化证明索引，不是授权或防篡改签名。

严格顺序：①追加合法finish完整行，flush及日志fsync成功；②更新覆盖该finish的普通
checkpoint临时文件，fsync文件、原子rename、fsync父目录均成功；③写确认临时文件，
fsync文件、原子rename到最终名、fsync父目录；④共同确认读取器核对字段、日志边界、
摘要及终结语义，再发布报告。步骤①或②失败或中断时根本不进入③。每轮独立新输出
目录，无旧确认复用；临时文件永远不算确认。普通动作checkpoint滞后仍可正常重放。

相同可读finish字节：日志fsync失败，或日志fsync成功后checkpoint更新前SIGINT，
均无最终确认；live/rebuild保留全部有效事实及首错/待办，附finalization_unconfirmed，
complete=false、退出2。有finish不再由可读性推定同步成功。健康完成上述顺序且其余
条件满足才可退出0（有效业务失败仍为1）。原始持久化异常作为独立诊断保留；重建
仅凭日志无法分辨上述两种历史原因时诚实报告“未确认”，不臆造原始异常。

确认自身故障分界：写入/文件fsync/rename前失败只留下临时文件，退出2；rename后
目录fsync失败或进程中断时，最终名可能可见但持久性尚未证实。live与rebuild均使用
同一确认读取器：对可见最终文件重新核验内容，并成功fsync确认文件及父目录后才
承认当前恢复完成，记录finalization_recovered；失败则保留事实、退出2。只读介质或
I/O失败不以“看见文件”代替同步。该恢复仅固化已有匹配确认，不创建缺失确认、不
补写finish，不将历史失败说成当时成功；不同故障时间的结果明确分开。后续重启若
确认文件消失仍退出2。报告manifest只绑定该确认摘要，不充当它的替代品。

## 6. live/rebuild 共用方式与退出真值

live producer → 同一accept_record → 持久前缀 → 同一State投影；rebuild字节读取 →
同一accept_record → 同一State投影。`Journal.publish`继续以持久日志为权威，可重读
或使用已核对同一offset/hash的State；禁止使用DFS临时集合补写“成功”。
两者的事实、错误码、frontier、path_work、四字段、预算和退出码对相同持久前缀
必须一致。v2输入还包括同一最终确认状态；两端共享§5.1核验/恢复口径，不由live
内存中的fsync返回值单独宣称成功。运行时间/输出目录等外围呈现差异显式排除。

优先级为 incomplete/damaged/quarantined → 2；完整且有效失败 → 1；完整且无失败
→ 0。错误和有效失败并存时退出2但失败保留。complete指本次选定范围完整，不等于
所有业务通过，不等于全产品完成。域外排除单列，业务率仅计算真实业务断言。

| 持久事实 | 预期 |
| --- | --- |
| H首页无控件，明确KnownNone，首页锚点/清理均核验，合法finish及v2确认 | 范围完整/0，业务率无可判定用例 |
| 第4层至第5层仅域外入口，域内全部完成 | excluded_by_depth；源页下一层操作0；可0 |
| max-pages=1留下域内H→A，或同页滚动超预算 | 保留frontier/2 |
| Unknown滚动或库存、未决intent、缺finish或v2终结确认 | 保留未知及待办/2 |
| 有效失败后畸形dispatch_id或SIGINT | 页面/失败/待办保留；首错不被后错覆盖；2 |
| 合法全范围有业务断言失败，无未决/损坏 | 1，分母保留通过+失败 |

## 7. 历史日志兼容与迁移

新日志不静默写成v1；旧报告不回写。迁移仅在内存进行，显式记录源日志摘要、版本
和迁移reason，原始字节与checkpoint哈希按原文件校验。无版本字段只在满足固定
v1外层语法时识别为历史v1；不是任何未知对象都按legacy接受。

1. 完整v1事实：验证其全部现有字段及关联，归一化后保持可证实语义与已有报告格式。
2. 合法但稀疏v1 page/observation：显式Unknown，保留原声明为unverified附件及范围
   待办；没有获准观察时不创造已验证首页。缺same_page_scroll/views不能推导无需滚动。
3. 字段类型错误、矛盾副本、错dispatch、状态与结论不匹配：不是兼容缺省，停止后缀。
4. 旧coverage无record_type：仅通过完整、匹配派发的特定视口合同证明viewport；
   普通控件ID为`__viewport__`仍作为control。歧义不能消除任何一类待办。
5. 同dispatch占位补全：只能填Absent值且有相同已验证terminal；已确认值冲突报错。
   完成事实被新版terminal原子持有后，历史page确认行仍按此规则幂等接纳。
6. 更严格判定可把旧“成功”改判证据不足，须输出迁移说明；保留原报告文件不改写。
   legacy业务三份归档不经过该DFS迁移器，输入及原compare语义保持不变。
7. v1没有v2最终确认：保留可证事实和历史声明，标legacy_durability_unconfirmed，
   新合同重建不授予持久完整结论，退出2；不反向制作确认。既有旧报告文件不变。

## 8. 精确文件责任与实施顺序（待批准）

| 文件 | 有限责任 | 禁止承担 |
| --- | --- | --- |
| 新 workbench/ui_events.py | v1迁移、v2封闭类型/嵌套准入、不可变Facts、错误结构 | I/O、设备调用、凭status清待办 |
| 新 workbench/ui_reducer.py | 唯一accept_record编排、关联验证、原子transition、State和纯报告投影 | 文件读取、默认补false、动作派发 |
| 既有 workbench/ui_journal.py | framing、严格JSON、持久化/checkpoint及§5.1确认读取器、同合同重建发布；兼容旧公开函数壳 | 独立第二套语义验证或可变reducer |
| 既有 workbench/ui_transport.py | 保持预扣/最终发送许可/截止/迟回执，按新合同构造完整terminal | 自定完成/覆盖结论 |
| 既有 workbench/ui_dfs.py | DFS调度；按同一事实合同生产page/coverage及显式Unknown | 直接修改Report、以调度集合补证据 |
| 既有 workbench/ui_fixture_worker.py | 合成实际路径/视口/条目/滚动状态回执 | 根据caller期望伪造actual路径 |
| 既有 workbench/ui_run.py | 显式dfs-v1入口、参数/输出、持久结果退出码 | legacy默认改动、隐藏无证据成功 |
| 新 tests/test_ui_event_contract.py | 每事件variant结构与嵌套正反例、迁移矩阵 | 仅按单个漏洞特判 |
| 新 tests/test_ui_reducer_properties.py | 原子性/幂等/保守前缀/确定性/覆盖与路线分离属性 | 把被测reducer当预期oracle |
| 新 tests/test_ui_publish_rebuild_contract.py | 每持久边界故障注入、真实临时文件和正式CLI一致性 | 设备命令或修改旧归档 |
| 所有既有 tests/test_ui_*.py | 原场景不删，按新合同补明确事实、解释迁移变更 | 删除失败反例以求通过 |

阶段A枚举producer与历史fixture事件全集，冻结variant表和独立参考预期；阶段B实现
纯准入/原子归约并接上重建；阶段C接上live写入，移除旧分支；阶段D全量离线、
两版CI与独立准确SHA复审；阶段E在单独准入的驱动/资源上验收真实DFS。每阶段
保持旧CLI运行；无双写生产报告、无“新代码关闭时偷偷退回旧宽松reducer”。
DRIVER文件所有权独立，不在此S1提交引入任何真实会话准入候选或私有设备材料。

## 9. 系统性契约矩阵与独立预期

下面均为拟执行验收，本文未运行。每行要求live publish与独立rebuild同前缀结果
一致，底层动作以实际夹具管道回执计数，非只看wrapper返回；错误位置前有效失败/
待办必须保留。对旧版缺陷须先记录旧失败、新通过；已正确的历史正例保持语义。

| 组 | 场景/变换 | 独立判定 |
| --- | --- | --- |
| P1-A | 同一获准观察删除same_page_scroll，再分别删除views/anchors；page旧分支及click生成子页两入口 | v1显式Unknown+待办/2；v2缺必填停止；零动作不变0完成 |
| P1-B | 有效页+失败+待办前缀后，将所有可引用位置dispatch_id替换为list/dict/null/空串/int/bool | 第一坏记录前状态不变，journal_damaged/2，无裸TypeError，部分报告实际写出 |
| 结构全集 | 每个事件及coverage/operation variant逐个缺必填、错根/嵌套类型、超限、未知枚举、重复JSON键、非有限值 | 唯一门禁同一错误，不进入索引；合法variant正例对应通过 |
| 滚动三态 | 明确无滚动、有同页滚动、Unknown；空库存Known与Unknown；有/无字段组合 | 完成/待测/未知分离；缺字段不等于false |
| 同一深度边界前缀 | max_depth=1，H首页及空首视口已核；分别缺同页字段、证实跨层、证实同页但预算不足 | 都零越界派发；依次scroll_unconfirmed/2、excluded_by_depth且其余完成可0、保留视口/2；live/rebuild一致 |
| 真实两派发因果 | click D1回null、GET /source D2；同尝试/会话/授权范围，各自稳定窗口代次及源条目/顺序；保留同窗正例 | 已点与实际到达分列；错误引用损坏保留前缀；连续性未知保留目的待证 |
| 获准跨窗口正例 | W1首页按钮打开同App获准业务对话框W2；独立转换事件、操作关联凭据及D2稳定W2观察完整 | live/rebuild均保留一次点击、第2层W2到达及库存；native代次不同不构成冲突 |
| 跨窗口欠证 | 同样W1→W2，只有同包与先后，无独立转换证据；另测来源未知、事件缺口 | 已点保留、destination_pending/2；不制造W2导航证明，官方驱动欠证亦同 |
| 窗口边界与错绑 | 跨包/未获准窗口、D2采集中窗口漂移；另测转换引用另一点击或错误源/目的代次 | 前者不确认目的及越界内容、保留受阻/2；后者损坏并保留有效前缀；两端一致 |
| 预计与实际目标 | 预期A，合法绑定D2确证B；有/无已声明业务断言分别对照 | 保留B库存/待办及目的不符，无journal_damaged，无到达A证明；仅声明断言实际失败计业务失败/分母 |
| 点击后截止 | D1完成后、D2发送前到期 | D1已点保留、目的待证、GET /source底层0次、2；正例截止前D2可确认 |
| v2终结相同字节 | 完整finish可读，分别注入日志fsync失败及日志fsync后checkpoint前SIGINT | 都无确认、有效事实/首错保留、live/rebuild complete=false且2 |
| v2确认自身边界 | 确认临时写/文件fsync/rename前失败；rename后目录fsync失败或SIGINT；健康确认 | 临时文件不认可；可见最终名须共同读取器重核验并重新同步，失败2，恢复成功明确标恢复；健康无失败0 |
| 普通checkpoint滞后 | 非终结checkpoint后已有合法terminal，终结确认缺失或健康存在分别对照 | 回执均恢复；缺确认2，有正确最终确认且域内完成可0；坏确认序号/offset/digest保留事实2 |
| 零准入 | 首次restart allowed=false后追加稀疏page与finish(true) | 已验证页面0、保留受阻、2 |
| 重复/冲突 | 每事实原样重发；同dispatch改四字段、目标、源视口、条目、实际路径/depth/remaining | 原样幂等且无重复预扣；冲突零状态写入，停止后缀 |
| 结论变体 | navigation_reached仅改status，tap引用observe/restart，actual_target单独改值 | 同一证据合同拒绝伪结论，零点击不算operated |
| SIGINT全集 | intent前后、terminal写前/半行/完整fsync后、page后、viewport_observed后、inventory前后、click_completed与navigation_reached之间、checkpoint替换前后 | 未持久终态保持unknown；完整观察原子带全部库存/子待办；恢复不重派 |
| 父边提前完成 | H→A→B→C前缀，仅追加expansion_completed/finish(true) | 子义务仍在；失败保留；2，不被一条尾记录翻0 |
| 浅重访 | H→A→X→Y后H→X→Y→Z；深浅深P多视口；深路线#7成功/浅路线#14受阻后复用 | 更大remaining经实际已知边传播；Z合法第4层；全局观测不清浅路线工作；成功证据成对 |
| 深度/环/预算 | 五层带环，域内A→H回边；max-depth=1/4，12视口超过滚动限额，max-actions=1，max-pages=1 | 超层源操作0；同页预算缺测保留；环跳过不伪造操作 |
| 条目与恢复 | Back回列表顶部、重复resource-id、条目锚点改变；坏深分支与健康兄弟 | 不点错行；受阻分支隔离，核验祖先后健康兄弟继续 |
| 截止/运输 | fsync从T−2ms跨到T+10ms、队列跨T、实际挂死子进程、及时回执慢归档、迟到回执 | 截止后底层新业务请求0；预扣不退；not_sent_deadline/unknown正确；清理有界/2 |
| 前缀/损坏 | 每个有效事件边界截断；后缀坏字段、坏JSON、半行、checkpoint落后/越界/等长改写 | 保存最后有效前缀；不丢首错/已知失败；摘要冲突无完整结论 |
| 兼容 | 完整v1、稀疏v1、显式v2、合法ID __viewport__、未知未来版本 | 明确迁移/未知原因；无隐式兜底；三份旧归档0/0/1且原hash不变 |

属性测试固定seed并输出最小反例：对每个合法事件树自动枚举缺字段/类型替换，
对每条合法序列逐prefix比较；交换无依赖事实只比较规范化语义，禁止交换有因果依赖
的派发/回执。预期使用小型手写图和独立义务计数表，而非再次调用被测归约器产生。
断言Rejected前后State哈希相同；失败事实单调；每清除一项义务均有完成证明；
完成事实经同一合法重复不改变报告；frontier/path_work不是只靠最终布尔检查。

历史必跑集合：test_ui_s1、review、strict_review、conclusions、coverage_invariants、
page_admission、page_atomic、atomic_visit、click_atomic、route_work、expansion_proof、
scroll_metadata，以及完整unittest discover。测试实际名称以冻结树文件清单核对，
新增/删改须在实施交付说明，不以测试数量替代场景覆盖。

## 10. 审查门禁、分级验收及本次检查

离线纯合同、主机真实子进程/管道、磁盘CLI、Python3.11/3.12 CI、Android合成夹具、
真机各有独立证据列。真实五层带环夹具须以Appium操作、实际首页/点击/回退/滚动
及第四层截断证据验收，另核对权限/窗口和清理，不沿用离线fixture的allowed声明。
设备准入来自#7独立批准，不由本设计创造权限。截图/业务CRUD/多设备/体验比较
仍归原全产品分期，不列为本次S1日志架构已完成。

本次仅：回读CTO原文/审查摘要/PR和Git对象；静态核对固定源码及历史文档；
检查本文单文件diff、无代码改动、相同父tree映射及脱敏。未执行反例、全量测试、
CI、设备、模型委派或实现；未复审自己、未发布。文档commit/parent/tree/blob及
SHA256由交接清单记录，不在正文自引用未来哈希。原Astra批准精确文档版本后，
再由原链签下一跳实施；届时仍需要新实现准确SHA独立审查，设计批准不继承为产品验收。
