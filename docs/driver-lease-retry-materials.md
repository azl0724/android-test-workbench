# DRIVER 租约受理幂等与现有材料核验

公开父de2c2d4af98f0b013b691ab91002a4d0bc8432c7 / tree
2bbac4168807184e399176a4086450a42aae1763，对应本地5e834deef5db20004e162318af7623ee720a1406。
旧看门狗报告修正保持不变；本次未访问任何设备。

## 实际租约写入边界

此前单次消费只在核验对象内。本次在现有 DeviceLease 私有目录增加按设备哈希及
尝试哈希定位的 reservation 文件，以 O_EXCL|O_NOFOLLOW 创建，写入租约代次和
授权/资源绑定摘要，文件 flush/fsync 及目录 fsync 完成后才允许调用只读提供方。
写入失败保留部分文件；既有 reservation 无论成功、失败或未知均不重派，不把历史
回执重用为新会话准入。文件不自动删除；存储清理策略需另行审定，当前优先保守。

同一租约的线程锁覆盖核验受理及提供方调用；finish/release 与其串行。跨租约对象
沿用现有 flock 排他，跨对象重建和后续租约复用同一尝试键仍被 reservation 阻止。
授权清单独立快照在查询前后与活跃authority接口核对；变化即受阻。时间在持久化
前后及观察完成时复核，写盘跨截止时零提供方调用。

LeaseBoundHelperVerificationAttempt 接入真实租约方法，但生产验证入口仍关闭。
provider/authority在测试中均为主机替身，不授予设备访问或真实会话许可。

新增七项离线测试覆盖双对象、八路并发、未知提供方失败、fsync失败、写盘跨截止、
资源/授权及新租约变化、查询前后authority变化；直接读取真实临时目录reservation，
验证最多一次提供方调用。Python3.11/3.12各218项通过，旧归档0/0/1，原输入摘要不变。

## 已有主机制品实读（不是已安装身份）

现有固定运行时嵌套依赖 appium-uiautomator2-server 版本10.7.6，package.json 的
gitHead为31de0505539af35602cbe62519d95702702b8195。已从[上游固定源码](https://github.com/appium/appium-android/blob/31de0505539af35602cbe62519d95702702b8195/packages/uiautomator2-server/package.json)
回读包名和版本一致。版本源码一致不等于发布二进制可重现或制品发布者认证。

| 已有APK | 大小 | SHA256 | manifest读数 |
| --- | ---: | --- | --- |
| appium-uiautomator2-server-v10.7.6.apk | 17968722 | b0dea678506e4a1d98bd003a3c8842ae2ff119e3d17f63c9d657c2d61d9f198d | io.appium.uiautomator2.server；versionCode=285；versionName=10.7.6 |
| appium-uiautomator2-server-debug-androidTest.apk | 197183 | f18ce4e6fc9ca7606875bca4f9739b2e1d3f0bf3544c432e071ff2d24f43ed31 | io.appium.uiautomator2.server.test；versionCode/versionName为空，真实安装版本未知 |

主机 SDK apksigner verify --print-certs 对两文件均退出0；证书SHA256均为
a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc。
SDK aapt dump badging 仅读这些已有文件。无ADB、安装、卸载、会话或系统操作。
签名校验仅证明文件内签名有效；相同证书不证明部署授权、资源拥有者或当前设备身份。

最初根依赖位置读取为FileNotFound，随后按驱动实际嵌套依赖定位；未安装或取回新包。
现有lock中该包无resolved/integrity；公开npm版本端点通过网页工具不可读，上游最近
100项release列表无对应版本。未把这些缺项改写成来源已认证；未重试被拒设备流程。

## 最小外部材料缺项

| 条件 | 本轮证据 |
| --- | --- |
| 主机两APK及证书摘要 | 如上；静态文件，不是设备观测 |
| 当前设备两组件版本/签名 | 缺实时证据；测试APK版本尤其待定义并验证，当前正整数合同不放宽 |
| 预部署只读提供方、完整代码及部署身份 | 缺，现有自有模拟器UI报告未证明存在该提供方 |
| 拥有者签发的组件/设备/任务授权清单 | 缺独立可信绑定，不从profile声明自我授权 |
| 提供方认证通道、设备归属和租约内实时输出 | 缺真实证据；主机接口只证明消费规则 |
| 包可见性、证书语义及查询到使用间稳定性 | 缺设备实证；未知/歧义继续受阻 |

下一步最小输入是原链审定的提供方及认证部署方案、独立资源授权清单、允许的只读
验收范围；接线时先验证同租约两包身份和时效，再复审准入，非先建会话再核验。
不以历史报告、主机签名、自有模拟器或通用替身宣称可信正向完成。生产fail-closed
保持；S1/治理PR/main未变，新准确SHA仍待原Astra复审。
