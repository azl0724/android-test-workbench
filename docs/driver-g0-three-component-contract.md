# G0 三组件主机合同与停止条件

业务键：`ANDROID-UI-V1-DRIVER-G0-HOST-20261205`。依据 CTO 原会话阶段决定及
已审 R2 `e8ebbb8ff204295eebbea31065c58f2d5ff42547`，仅主机有界实施。
远端基准 PR13 `3bd9a22f25fe8e55ef56b6e74b159261fc90164c`；本地等价源
`73bd648814b37c29f61a1002097bbccab3cff750`；共同 tree
`fb8b6e948280b014d2103739f6f204517988e9da`。提交身份不同，不混用。

## 最小实现及兼容性

`helper_admission.PACKAGES` 统一规定三个必需包，`driver_entry.load_scope`
使用同一集合的确定顺序。旧两包 profile 明确 `driver_lifecycle_scope`/退出2，
不隐式追加权限或把旧授权解释为 settings 授权。完整三包 profile 只通过结构检查，
随后仍在 `verify_preinstalled_helpers` 以 `helper_live_verifier_unavailable` 停止。
不改原 run/retest 的默认预算、schema1、compare、归档或固定运行时摘要。

复用现有 `validate_helper_identities`、`validate_bound_observation`、
`LeaseBoundHelperVerificationAttempt`，不另建提供方/认证框架。
三包分别对照版本、当前签名和独立归属授权；签名无需相同。
租约、尝试唯一预留、授权两次复核、查询前后时效及不重派规则保持。
这些纯合同接受的是**调用方已建立来源信任后的输入**，字典匹配不是认证。
没有生产 provider 注册入口；profile 的 live/authenticated 声明也不建立信任。

## 已有证据分域（本轮仅回读，不重复执行）

| 组件 | 静态版本/版本码 | APK SHA256 | 静态证书 SHA256 |
| --- | --- | --- | --- |
| io.appium.uiautomator2.server | 10.7.6 / 285 | b0dea678506e4a1d98bd003a3c8842ae2ff119e3d17f63c9d657c2d61d9f198d | a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc |
| io.appium.uiautomator2.server.test | manifest读数为空 / 未知 | f18ce4e6fc9ca7606875bca4f9739b2e1d3f0bf3544c432e071ff2d24f43ed31 | a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc |
| io.appium.settings | 8.4.5 / 203 | 0f8de773243d45d2ecd05613e4fcce526d674738b1979212cd2cf5e5fe83f871 | 6d1150ac03787964b71ff149f36ba730b578d90909dd26629d21f3d9a3772edb |

前两项来源为基准内 `docs/driver-lease-retry-materials.md` 的已存主机核验；settings
来源为 R2 增补中的已登记核验。源码版本、文件签名有效性、发布者身份、设备已装身份
是四个不同事实。debug证书不证明发布者或资源归属。测试APK版本未知保持未知，
不填0/1迎合当前正整数合同。以上都不是准入清单或本轮设备观察。

历史隔离模拟器 CLI 事实保留在 `docs/driver-isolated-real.md`、
`docs/driver-legacy-entry.md`、`docs/driver-isolated-scroll.md`；只绑定各自源版本。
它们不证明本候选的三包实时身份、可信通道、split完整性或当前生命周期放行。

## 真实 G0 的最小缺口及交接协议

| 证据层 | 当前状态 | 最小补齐条件 |
| --- | --- | --- |
| 制品来源 | 有上述静态读数；发布认证未充分建立 | 固定官方来源/制品摘要，单独说明来源认证与可重现性缺项 |
| 独立预期与拥有者授权 | 缺可信实时绑定 | 拥有者审定三包、设备/任务、版本/签名、生命周期允许范围；不从profile自我授权 |
| 预部署只读提供方 | 未准入 | 原链批准其代码、部署身份和认证通道；不为查询临时安装组件 |
| 实时安装身份 | 三包均未知 | 同一排他租约/尝试的当前版本、当前签名、包可见性和完整安装集合 |
| split/签名语义 | 当前简化字段不足以证明 | 提供方验证base及全部split一致性、当前单签名；缺可见性/轮换/多签名/不完整均受阻，禁止把历史签名当当前签名 |
| 观察到使用的稳定性 | 缺真实证据 | 同一设备/租约/尝试、认证输出、短有效期及包替换检测或稳定快照；仅时间戳不足 |
| 权限与生命周期 | 缺三包当前差异 | 分列声明权限、实际授予、将发生的运行时变更和系统策略变更；逐项绑定已有授权 |

现有主机接口可测版本/签名/归属/时效/绑定失配，却没有实现上述设备来源或split
查询。外部材料不足时保持会话前退出2，零租约、服务、HTTP会话、安装/卸载调用。
补齐方案须先经原链审定，再考虑生产接线；本候选不把静态来源变成实时放行。

## 验证与本轮结束条件

新六项主机测试覆盖三包精确集合、独立签名正例、每包身份失配、旧两包缺件、
正式CLI/profile/task到真实生产门禁、静态/历史/伪live声明均不放行。
CLI负例仅替换主机代码/工具链校验，保留真实ScopedLegacyDevice和报告路径；
检查退出2及DeviceLease/ManagedAppium/HTTP/subprocess调用均零。
原两包合同在新增用例上应有四项不满足，新合同六项通过；旧合同的归属失配与
生产门禁反例本已通过，不把它们列为新修复。旧租约并发、截止、清理与首错回归保留。

交准确提交、离线双Python、旧归档结果后停止扩张本轮主机合同。
CI和独立Astra须绑定发布后的新SHA，旧225项CI/旧批准不继承。
未做设备、Appium、安装/卸载、服务启动、权限修改或G0验收。
下一决定由CTO依据上表真实缺口作出；S1旧路线、PR14已审HTML、其他工作线保持冻结范围。

### Test APK：固定制品勘误及仍关闭的生产入口

上表“未知”是当时的静态 manifest 读数，不是已安装 versionCode。后续设备执行者交接的已安装值为整数 0；
本次主机复算的 Test APK SHA-256 与表中一致，未重新读取设备。纯身份合同仅对该包、
该证书、该唯一 APK 字节及独立授权匹配接受 0。两侧均须有完整的
`installed_apk_sha256s`（base 在首，固定构建无 split）；未知、空值或仅有证书都不足。
这是可信输入的比较，不是对输入来源的认证，也不把旧观察延长到下一次租约。

仓内固定驱动的 `lib/uiautomator2-server/core.ts` 在启动准备和退出路径按包名调用
`forceStop`；包名不是进程所有者证明。普通 HTTP DELETE 成功同样没有给出两包各自的终态。
因此 production 保留会话前停止：没有与本次排他租约绑定、能在每次启停前排除第三方占用
并防止归属在检查后变化的可信提供方；也没有独立观察者绑定本次 session、
DELETE 交换及两个 helper 的终态。前者缺失时零启动，后者缺失时即使外层成功仍隔离、不释放。
接入两端需要独立审查，主机夹具、历史安装记录和自填摘要均不替代这两类证据。

本轮实际回执：macOS 主机 Python 3.11.16 / 3.12.13 各231项通过；
`python -m unittest discover -s tests -v` 均退出0。
两版本各运行 `python scripts/verify_comparisons.py --output <独立目录>`，
三份归档分别0/0/1，原输入SHA256不变。父版对照在内存加载准确父的两个生产模块，
执行相同新增六用例：3 failures、1 error、2通过；新版本6通过。
测试中的模拟UI成功文字属于替身输出，不是本轮设备运行。
