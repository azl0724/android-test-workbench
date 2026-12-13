# DRIVER 原生入口接续修正

准确公开父 b6cecaf03ff1183b4a8f13c063808afa04c8ba44 / tree
45ce483b25bc966aa364ebe9e77d2a992836dc98，对应本地 babe20c79a458ead9436c26e6280643bacdadc6b。

## P2：实际 ScopedLegacyDevice 退出路径

contextmanager 在内层重新抛出同一个工作异常时，__exit__ 返回 False，而不是
向调用者再次抛异常。外层此前随即检查 clean，覆盖原错及其清理详情。
现在收到工作异常时直接保持异常传播，保留内层附加的 cleanup_errors，不以
clean 检查替换；没有工作异常时仍验证清理状态。

新回归通过正式 execute + device-profile/task-config + 实际 ScopedLegacyDevice
和 owned_session。仅运输、准入验证器、观察器为明确主机替身。覆盖正常、仅工作错、
仅清理错、双错超时及无效确认；检查实际 report.json、退出2、双错首错和独立清理
字段、隔离分支零 lease.finish。将旧 __exit__ 方法装入同一夹具后，两个双错用例
均实际出现 driver_cleanup_unverified 替换 original-work；新版本通过。

## P1：Python/候选 JS 一致性与主机绑定合同

JS guard 强制 skipServerInstallation 为布尔 true。实际 Python policy_capabilities
字典通过仓内 guard 及新构建候选 build/lib/workbench-policy.js；缺字段、false、
字符串、数字和 null 五个反例均失败。未创建 Appium 会话或启动任何设备进程。
固定上游输入构建到新的私有主机目录，原运行时/候选保持不变。仅 candidate 摘要变更：

- candidate_sha256：7c90b00cd4e4127eebff9c358c7e078b0a550e83299d4ed6ad25372d770f434f
- guard_sha256：8882aa0061f7063ec3bbccb486991b4417e7dec297bd71eb10109b25eed7dde4

参考仓内官方快照 uiautomator2-server/session.ts 的 skipServerInstallation 分支；
此开关只禁止安装步骤，不证明现存组件身份。生产 verify_preinstalled_helpers 继续
无条件 fail-closed，旧候选摘要不被新 pin 接受。

新增纯主机 validate_bound_observation 合同：可信调用方提供当前设备、活跃租约、
唯一尝试上下文及同进程单调时钟；观察必须同时匹配这三项，生存期不超过30秒、
未过期、非未来，两个组件版本/签名/授权引用仍须精确匹配。跨设备、租约、尝试、
缺组件、过期、未来及非有限时钟均失败。

这些字段本身不是可信来源或签名，绝不从用户 profile/task 接受“已验证”声明。
未来门槛：原链批准的只读身份提供方必须在实际租约内取得当前两个包的完整版本、
签名证书摘要及独立授权资源归属，绑定当前尝试并防止使用间漂移，再接入生产门禁。
本轮只测试合同，未取得真实设备身份来源，不声称 P1 正向放行完成。

## 验证与边界

Python3.11/3.12 各206项通过，旧归档0/0/1且输入摘要不变。原双错反例对照失败
记录保留。无设备命令、系统策略变更、故障注入或旧被拒活动重试；S1与治理PR不变。
新准确候选 CI、原 Astra 复审以及可信设备准入尚待原链接续。
