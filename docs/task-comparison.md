# 独立离线任务对比候选（UI-V1/S4）

本地工程候选，待 dots → Muse 发布与独立 Astra 审查。它准备 #11 的固定轨迹
比较核心，不代表真实回放、新功能探索、体验验收或整单完成。

## 使用入口

```sh
python -m workbench compare-task --baseline old.json --current new.json --output comparison-new
```

输出空目录内的 `task-comparison.json` 与 `task-comparison.html`。成功比较退出0；
合法但不可比、格式错误或输出错误退出2。旧 `compare` 的失败复现退出1语义不变。
输入只读，同一次有界字节读取同时供解析与 SHA-256 计算。每份输入至多2MiB、
嵌套至多32层、事件至多1000个；重复JSON键、非有限数值和错误编码报错。
既有文件、符号链接和原始验收树保持原样；发布失败回收本次已发布的文件。
这不是断电原子提交协议；进程突然终止时，两文件可能只发布其中一个。

## 输入合同

沿用 `android-task-trace/1`，不是旧运行报告 schema 1 的自动转换器。
必填：schema、task、package、start、data、completion、version、evidence_kind、
completed、events。身份字段为非空字符串；completed为布尔值。
evidence_kind为offline_fixture、android_fixture或real_device。
每条事件有id/category/operation/target/status五个必需字符串字段及可选字符串value_digest；
id唯一；category为user_action/observation/wait/recovery/retry；
status为completed/execution_unknown/not_sent。

返工后的完整性合同：`completed` 只声明任务终点完成；独立布尔字段
`action_observation_complete=true` 声明本次用户动作流完整，才进入步骤差分。
省略或false一律保留未知，即使有部分动作也退出2；不根据空/非空、终点或重试
猜测完整性。明确true的零动作轨迹可以比较。这仍是生产者声明，不是设备认证。
旧轨迹缺该字段时保留实录但不推断完整；补充声明必须来自生产者事实，不自动迁移。
本仓合成正例由夹具显式声明完整，动作序列及原预期不变。

事件允许缺省value_digest以保存不完整实录；input缺省/空/空白摘要或任意用户动作
空白target均为action_identity_incomplete，退出2、不输出增减或虚假的重复序列。
input同值判断仅用非空字段标识与非空可比摘要；摘要为不透明生产者字段，不自称
密码学认证。无值导航/关闭弹窗的重复仅表示同操作同目标，不表示输入值相同。
JSON的recorded_traces原样保留双边输入，HTML保留实录及未知原因。
重复项positions使用原始用户事件序号（包括前置未发送/未知事件），dispatch_ids
绑定实际完成事件，JSON与HTML同列，不重新按完成子集编号。

## 本轮正式 CLI / JSON / HTML 回归矩阵

`tests/test_task_review.py` 每行实际调用compare-task子进程，核对输入字节不变、
双边JSON实录及HTML；缺证行均退出2、changes空且不含user_action_delta。

| 对照 | 结果 |
| --- | --- |
| 新版空事件/仅等待重试/仅终点，完整性省略或false | 2，动作缺证，不将5步删成0步 |
| 显式完整的真零动作 | 0，可计算5→0；声明与证据来源仍分开 |
| 非空但完整性未知 | 2，实录保留 |
| input缺摘要/空摘要/空白摘要/空白目标 | 2，两次输入保留，无同值重复或序列候选 |
| 同字段同摘要/同字段异摘要/异字段同摘要 | 0，仅首种列同值重复 |
| 前置not_sent或execution_unknown，随后p1/p2 | 2，重复位置[2,3]、ID[p1,p2]双格式一致 |
| 5→8合成轨迹 | 0，新增位置4/6/7、retry 1/3独立计数 |
| 起点或完成条件不同 | 2，无成功差分 |

父版正式CLI矩阵保留原失败日志；新版本验证不作为真实回放、字段映射或视觉验收。

只有同任务、包、起点、数据和完成条件、同证据域、双方完成且无未决事件才对比。
条件不符保留原因与分类计数，不生成成功delta。来源声明由生产者提供，比较器
不认证设备事实；缺少version_source或comparability_basis时HTML显示未提供。
不加载截图、脚本、远程资源或操作设备；转义不等于敏感数据脱敏，交付前仍需检查输入。

## 结果含义

- LCS按operation/target/value_digest对齐完成的用户动作，逐项保留旧新位置和原事件。
- 可选value_digest省略与空串在无值动作比较中等价；非空摘要保持区分。
  对齐、重复交互和重复序列unit共用校验后的签名，原始轨迹仍保留省略或空串写法。
  input缺少、空或纯空白摘要仍为身份待证，退出2，不作为可比重复交互。
- 观察、等待、恢复及重试独立计数，不加入用户动作增量。
- 连续重复序列仅为候选；未知事件、恢复、重试隔断序列，不据此证明页面循环。
- input/dismiss_popup/confirm同目标同值可列重复交互；不同目标名不自动认作同一字段。
- 固定S4-01合成向量验证5→8、增量3、位置4/6/7、重试1/3；其中repeat_name
  与set_name的逻辑字段关系尚无生产证据映射，popup_dismiss保持原词，不冒充语义验收。
- S4-02起点不同返回start_mismatch、退出2且无user_action_delta。

## 依赖与验证边界

复用堆叠源d6c12c4b03d87576c500bbc85f7e32e165c2c48f的纯比较、序列和渲染算法。
独立候选以main 0eadc6b9e08bda2056dcfafe6d5f64bb0895fd0b及独立设计为父链；
新增模块只依赖标准库与上述纯模块，没有S1、DRIVER或#9候选依赖。
cli.py只新增compare-task分派；run/retest/compare参数、默认值和schema 1保持。

测试文件：test_task_compare.py、test_task_sequences.py、test_task_html.py、
test_task_report.py；覆盖真实CLI子进程、向量、不可比条件、输入字节、转义、
重复序列边界、输出保护及部分发布失败。另运行原离线全集及verify_comparisons.py。
所有本切片输入为合成轨迹或原始离线归档；未执行设备、Appium、模拟器或视觉验收。
语义映射、真实导出/回放与新增功能探索仍待后续受审集成，不继承历史堆叠运行结论。
