# DRIVER 授权读取后的截止复核

返工键：`ui-v1-driver-1d166028-deadline-repair-v1`。
受审公开父 `1d166028cda1a353fcef1843eac18bd7e77b6721`，本地等价父
`17d0ad1608b7d3a3d63135d08c7fca1390658e28`，两者 tree 均为
`af539f9fb261e9d14d5ed60bb1eb8fa10576831f`。提交身份不同，树等价。

## 有限修复

首次 authority 返回后重新采样单调时钟，达到尝试绝对截止即终止，provider 零调用。
末次 authority 返回后采样同一 now，同时验证尝试截止及观察有效期；完成判断不再
沿用授权读取之前的时间。观察验证改为受保护的方法，普通单次核验仍保留原合同。
持久 reservation 及排他锁保持原样；任何结果均保留预留，重建对象也不重新派发。
异常原因区分 verification_deadline、helper_observation_expired、授权变化；原始
提供方异常继续传播，提供方调用计数由主机替身独立记录。

## 可重复的主机验收

新增七例，均使用真实临时租约目录和独立虚拟时钟，无设备访问：

| 时序 | 预期 |
| --- | --- |
| 截止20，首次授权21返回 | provider 0次，verification_deadline |
| 10发起，provider 21返回，截止20 | provider 1次，verification_deadline |
| provider及时，末次授权21返回，截止20 | provider 1次，verification_deadline |
| 观察15失效，末次授权16返回，截止40 | provider 1次，helper_observation_expired |
| 19完成，截止20且观察仍有效 | 成功一次 |
| 末次授权恰在尝试截止20返回 | verification_deadline |
| 末次授权恰在观察失效15返回 | helper_observation_expired |

每例核对预留文件仍在且字节未变；同对象及新对象重试均无额外 provider 调用。
新测试加载修复前准确父的 helper_admission 源码时，14例中6例失败、8例通过；
健康对照及原七项仍通过。新源码结果与双版本全量、旧归档证据见本次交接清单。
测试入口：`python -m unittest discover -s tests -v`；归档入口：
`python scripts/verify_comparisons.py --output OUTPUT`。

## 边界

本次仅主机离线工程；未启动实际 Appium 会话、未操作设备、未变更系统策略。
生产 verify_preinstalled_helpers 仍 fail-closed，可信实时来源、独立归属授权、
认证通道与包可见性仍为外部门禁。主机替身不构成真实放行或产品验收。
S1 冻结分支及架构设计交付保持独立；新准确 SHA 待原 Astra 复审，无合并。
