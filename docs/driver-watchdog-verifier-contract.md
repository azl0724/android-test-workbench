# DRIVER 看门狗证据与最小只读核验接口

公开父9085228c137e5195aef267571a45967ed7c47af8，对应本地
0d4f525e6e86816fde5c7c873858e55da7142277，共同tree
3546bfe045ee4530736e573a879c66f0040c9662。

## P2 正式入口收尾证据

工作首错保持在 errors。看门狗发现自有服务仍存活并触发终止时，追加稳定
cleanup_errors 条目：phase=server_shutdown、reason=driver_server_shutdown_deadline。
cleanup_status 独立记录 delete_confirmed、server_stopped、watchdog_expired、
quarantined、clean。因此 DELETE 已确认与服务收尾失败可以同时如实呈现。
报告错误详情只含固定原因、阶段与类型，不带私有清理输出。

如果看门狗检查时进程已退出，则不设置 expired、不杀进程、不制造收尾失败。
实际隔离仍由生命周期确认；已确认 DELETE 且正常停止的路径可 clean。
工作本身失败仍返回2，已确认成功清理时允许释放租约，不将工作失败当设备未知状态。

新的正式CLI/profile/task/ScopedLegacyDevice测试使用真实 ProcessDeadline 逻辑和
主机虚拟时钟/Timer及进程替身：工作失败、DELETE确认、服务仍活跃、时钟跨清理截止，
检查首错、稳定原因、完整状态、退出2、零lease.finish。对应进程已正常结束的正例
不追加清理错误、kill调用为零。旧DELETE双错和正常清理回归保留。

## P1 最小可信只读来源方案（尚未准入）

Appium skipServerInstallation 会跳过安装及相关检查，不替代工作台身份核验。
来源：[官方能力说明](https://appium.github.io/appium-uiautomator2-driver/latest/reference/capabilities/#skipserverinstallation)。
固定版本的安装分支还在仓内 references/appium-uiautomator2-driver/lib/uiautomator2-server/session.ts。

拟采用已由原链审定、预先部署且身份固定的只读提供方，通过 Android PackageManager
仅查询两个明确辅助包，使用 GET_SIGNING_CERTIFICATES 获取 SigningInfo，以及
PackageInfo.getLongVersionCode 取完整版本。证书按编码字节计算SHA256，独立授权清单
固定预期版本、证书和资源归属；安装者名称、包名、静态JSON和命令退出0都不作授权证明。
来源：[PackageInfo](https://developer.android.com/reference/android/content/pm/PackageInfo)、
[SigningInfo](https://developer.android.com/reference/android/content/pm/SigningInfo)。

最小首版仅支持明确单签名且无轮换歧义的已审清单；遇多签名、证书轮换、缺少可见包、
签名信息不完整等情形保持受阻。官方API的签名历史不等于当前签名，不能把历史任一
匹配误认为当前精确身份。扩展这些情况需要单独完善清单及测试。

调用顺序：取得当前排他租约 → 建立唯一尝试上下文 → 通过已认证来源只读查询 →
复核同一活跃租约/设备/尝试及有效期 → 与独立授权清单比较 → 单次消费 → 才考虑
创建禁止安装的会话。查询与使用间的包替换风险还需提供方稳定快照或临发送复核约束。
不允许先创建Appium会话再借会话验证组件，也不为核验安装新辅助包或扩大系统权限。

## 已实现的主机接口及剩余门槛

HelperVerificationAttempt 持有独立清单快照、设备/租约/尝试绑定、只读provider接口、
活跃上下文接口和同进程单调时钟。consume在锁内先标记已消费；成功、失配、过期或
来源异常均不可重复消费。查询前后检查活跃上下文；无活跃租约时provider调用为零。
纯主机正例、版本/签名/归属失配、缺件、过期、跨设备、租约变化及重复消费均有回归。

接口注入不建立信任。生产verify_preinstalled_helpers仍无条件fail-closed；未注册
任何真实provider，不从profile/task加载提供方或“已验证”声明。
最小剩余条件：原链批准提供方及其完整代码/部署身份、认证通信和设备绑定；验证实际
同租约只读输出、签名语义和使用间稳定性；证明全程零安装/替换与会话前失败；之后
才审定生产门禁接线。本轮不具备这些设备运行证据，未声称P1正向放行。

Python3.11/3.12各211项通过，旧归档0/0/1。仅主机离线与官方公开资料读取；无设备
命令、权限或在用驱动变更、旧被拒活动重试。S1/治理PR保持不变，新SHA仍待独立审查。
