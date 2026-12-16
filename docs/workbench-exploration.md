# 工作台 0.3.0-preview.1 · 通用探索

## T002 · #8 · 开发和验收约定

| 任务 | 主题 | R | ADR | defect | 负责人 | 动作 | 验收 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T002 | 探索 | R001 | ADR-001 | DEF-001 | Codex | 同一工作台接入只读探索及独立复测 | 合成端到端、同版真机探索、Clone App 同任务双轮 11/11、Astra 复审 |

[依据和异议](https://github.com/azl0724/android-test-workbench/blob/d42fb9fe09a401b75c51238d449916f3a610bbdd/docs/knowledge-index.md)以 main 已合入的决策为准。引用不计采纳。历史成绩不继承。冻结前只用获准的开发样本，App B 不提供流程或先验控件。保留 B-01 原提交和原机资料。

## 同一入口和队列

在同一个 `workbench console` 选择「通用探索」或「Clone App 双轮」。前者只接收应用包名和当次只读采集确认。后者保留原来的独立授权。两者共用现有 FIFO、device.lock、清理检查和手动重试。禁止抢锁、自动重试和并行会话。

- 通用探索提交为 POST /api/explore，JSON 严格为 {"package":"org.example.demo","consent":true}，返回 202 和 key。停止为 POST /api/stop/<key>，无正文，限当前探索。重试沿用 /api/retry/<key>，仅限未派发项。沿用页面来源和令牌校验。
- queue.enqueue(root,key,profile='explore',origin='console',package=...)、queue.work(root,only=key)。通用任务位于原 clone-v1 队列，profile 为 explore，独立子进程执行 blind.worker，启动至释放期间独占设备。只读模式不加载 Clone 计划、历史流程和模型，不安装或改写数据。保留原 blind.policy 的 4 层、100 动作、1200 秒作为首次对照。
- GET /api/tasks 沿用 tasks、active 和 deepseek。探索行含 key、profile、package、revision、queued、status、phase、cleanup、exit_code、error、message、retryable、artifacts、frames（帧名数组）和 progress。progress 含 pages、states、entries、actions、depth、matched、failed、uncovered、end。状态为 queued、running、completed、insufficient、stopped、blocked、failed。completed 只代表导航复测达到门槛。
- 沿用 /files/<key>/<name> 和 /download/<key>/<name>。产物 features.xlsx、cases.json、report.html 按原 blind.report.HEADER、blind.engine.cases_from 和功能 ID Fxxxx 关联。按来源状态、控件和动作去重，滚动和返回不计功能，所有已发现的未覆盖入口保留原因。冻结观察后新会话回放，匹配只说明可观察导航一致，业务规则未知。两项不同入口和目标、至少一条深度达到 2，独立会话与清理证据齐全才达导航门槛。真机回归必须来自当前构建。
