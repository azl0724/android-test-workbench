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
每条事件恰有id/category/operation/target/value_digest/status六个字符串字段；
id唯一；category为user_action/observation/wait/recovery/retry；
status为completed/execution_unknown/not_sent。

只有同任务、包、起点、数据和完成条件、同证据域、双方完成且无未决事件才对比。
条件不符保留原因与分类计数，不生成成功delta。来源声明由生产者提供，比较器
不认证设备事实；缺少version_source或comparability_basis时HTML显示未提供。
不加载截图、脚本、远程资源或操作设备；转义不等于敏感数据脱敏，交付前仍需检查输入。

## 结果含义

- LCS按operation/target/value_digest对齐完成的用户动作，逐项保留旧新位置和原事件。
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
