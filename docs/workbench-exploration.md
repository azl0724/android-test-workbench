# 工作台 0.3.0-preview.2 · 通用探索

## 在 Mac 上试用

1. 使用本次提交对应的 0.3.0-preview.2 解压包。使用已有交接配置时按[启动器](mac-start.md)先选 4 核对，再选 2 打开。原设备锁已空闲、Appium 就绪时可直接使用包内 Start.command。不要并行启动两个工作台。
2. 选择「通用探索」，输入已安装、已授权采集的应用包名，确认只读范围并开始。无需提供页面、控件或测试脚本。界面列出已发现入口、页面与状态、深度、动作、匹配数和未覆盖项。停止会等待本次会话清理。关闭浏览器不会取消任务。
3. 选中历史记录查看报告，下载功能需求表和可复测用例。报告中的导航一致仅证明同一路径在独立会话观察到相同状态。账号、授权、支付、发送和未知动作均跳过或受阻。原件和 HTML 可能包含私人信息，只在本机查阅。未能确认清理时不得再次提交。
4. 结束后按原交接流程恢复。探索不发送模型请求。双轮模式的付费复核仍单独勾选。

离线复核请在同一解压包下运行。ROOT 是本地工作台根目录，KEY 为探索任务号。复核一致与否看退出码，运行结论看任务终态和报告。退出码 0 仅代表材料核对一致。含失败或未达标的完整记录也可能一致。

```sh
python3 -B -m workbench.blind.verify "$ROOT/clone-v1/$KEY"
```

## T002 · #8 · 开发和验收约定

| 任务 | 主题 | R | ADR | defect | 负责人 | 动作 | 验收 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T002 | 探索 | R001 | ADR-001 | DEF-001 | Codex | 同一工作台接入只读探索及独立复测 | 合成端到端、同版真机探索、Clone App 同任务双轮 11/11、Astra 复审 |

[依据和异议](https://github.com/azl0724/android-test-workbench/blob/d42fb9fe09a401b75c51238d449916f3a610bbdd/docs/knowledge-index.md)以 main 已合入的决策为准。引用不计采纳。历史成绩不继承。冻结前只用获准的开发样本，App B 不提供流程或先验控件。保留 B-01 原提交和原机资料。

## 现场采集边界

每个新会话第一次启动只记启动动作回执和目标应用出现后的证据，不读取启动前的其他应用。后续操作保留前后两组原件。采集前后核对目标包名、界面树归属和状态，无法确认时停止采集。Appium 全屏截图与前台查询是分开的请求，不能保证隔绝瞬时系统浮层。仅在专用、已授权采集的测试机上使用。

Astra 对初版提出异议，启动前可能保留其他应用原件，无归属子节点可能漏掉风险，普通时间可能被误当倒计时，建会请求返回错误可能误记为未建会。CTO 接受这四个反例。按上面范围采集，控件归属不明就跳过，保留无明确计时含义的数字，建会结果不明时保留待核标记并阻断后续设备任务。以合成反例、同版实机和独立复审分别验收。

## 同一入口和队列

在同一个 `workbench console` 选择「通用探索」或「Clone App 双轮」。前者只接收应用包名和当次只读采集确认。后者保留原来的独立授权。两者共用现有 FIFO、device.lock、清理检查和手动重试。禁止抢锁、自动重试和并行会话。

- 通用探索提交为 POST /api/explore，JSON 严格为 {"package":"org.example.demo","consent":true}，返回 202 和 key。停止为 POST /api/stop/<key>，无正文，限当前探索。重试沿用 /api/retry/<key>，仅限未派发项。沿用页面来源和令牌校验。
- queue.enqueue(root,key,profile='explore',origin='console',package=...)、queue.work(root,only=key)。通用任务位于原 clone-v1 队列，profile 为 explore，独立子进程执行 blind.worker，启动至释放期间独占设备。只读模式不加载 Clone 计划、历史流程和模型，不安装或改写数据。保留原 blind.policy 的 4 层、100 动作、1200 秒作为首次对照。
- GET /api/tasks 沿用 tasks、active 和 deepseek。探索行含 key、profile、package、revision、queued、status、phase、cleanup、exit_code、error、message、retryable、artifacts、frames（帧名数组）和 progress。progress 含 pages、states、entries、actions、depth、matched、failed、uncovered、end。状态为 queued、running、completed、insufficient、stopped、blocked、failed。completed 只代表导航复测达到门槛。
- 沿用 /files/<key>/<name> 和 /download/<key>/<name>。产物 features.xlsx、cases.json、report.html 按原 blind.report.HEADER、blind.engine.cases_from 和功能 ID Fxxxx 关联。按来源状态、控件和动作去重，滚动和返回不计功能，所有已发现的未覆盖入口保留原因。冻结观察后新会话回放，匹配只说明可观察导航一致，业务规则未知。两项不同入口和目标、至少一条深度达到 2，独立会话与清理证据齐全才达导航门槛。真机回归必须来自当前构建。

## 两种任务连续使用

preview.1 在开发样本中复测至「关于」后返回，紧接的业务任务只唤醒了原页面，首页未出现。L01 受阻，业务基线未建立。保留原结果，使用[只读核对步骤](mac-start.md)处理已独立核实的旧任务。

preview.2 通用模式在导航复测全部一致后，同一会话内按首次启动入口重新打开应用，不重置数据。保存归位前后证据，在独立回执中核对页面与状态均和初始帧相同。归位不计作探索覆盖或业务步骤。缺少回执、末帧不符或越界时不能据此进入下一项验收。只在两会话清理、归位和报告均经核验后切换至双轮。旧任务仍用其原版本复核。
