# 单次已在首页的范围（合同增量，非授权文件）

仅在 android-ui-device/1 和 android-ui-task/1 **同时**明确写出
`operation_scope: observed-home-once/1` 时选择。两侧均不写沿用原合同（包括
restart 列项和 observed_home 禁止实际重启）；缺一侧、未知值、仅删除 restart
均停止。旧程序对新字段按未知字段停止。没有自动迁移或退回常规任务。

- 资源、授权引用、工具链、三助手、独占和在场要求不变。只读、已有首页、
  唯一不同于首页锚点的导航选择器。TASK 明示 read_only、原 start.mode
  observed_home 及匹配的 anchor.id。无权限或协议动作，无 scroll_grants。
- allowed_operations 按顺序仅 session、activate、observe、navigate、back、cleanup。
  保留原 session 的 activate 声明，不启用 autoLaunch、重启或额外激活调用。
- TASK limits 整数 60 秒、27 次非清理 HTTP 预算（末 5 秒保留给清理），不是 27 次点击。
  仅 run，2 页、深度 1、最多 1 次导航、重复 1，启用 HTML，无规则或复测。
  不是完整 DFS；常规默认 900 秒保持不变。未观察到的页面、动作和终态仍待证。
- CLI 工厂绑定完整任务摘要和调用参数。批准人须独立从同一份受控文件和
  实际调用复算：station_deployment._encode 规范 JSON，经 SHA-256 生成
  _task_digest；含 _observed_home、_task_digest、_invocation 的完整 PROFILE
  规范编码的 SHA-256 为 intent。_invocation 形状见 driver_session.once_intent。
  不从输入文件接受这些内部字段。更换任何受控值需重新核准。
- 仍须 deployment_identity.verified 验签最终清单、OwnerIssuer._check 核对
  独立登记的 command/intent、当前租约和时限。引用文本和结构通过均不是签发。
  发送端 peer_observation.Observations 限定同实例已核控件、目标页与一次返回。
  新范围不得转作 guest 预检。缺登记时在租约或会话前停止。

## 27 次非清理请求的记账边界

建会 POST 1 + 会话格式设置 1 + 前台核验 16 + 独立元素读取 7 + 点击 1 + Back 1。
第 27 次是返回后的最后一次前台核验；DELETE 另用原清理预算。
仅选择与点击复核（观察 2、3）共用中间一次真实前台核验：
前台 → 元素 → **前台** → 元素 → 前台。两批仍分别核包、页面和对象，
点击前还有单独的前台核验。共享只在同一已绑定 reader、同一有效期、
前一核验为紧邻已完成请求时成立；证据以同一 HTTP 编号和
`shared_focus=selection` 标注。无额外重试，无跨动作或跨会话复用。
普通模式保持两个独立边界。计数来自隔离合成对端，不代表真机验收。
