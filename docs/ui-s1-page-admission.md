# S1 有界收敛：页面事实准入

本次仅修改 publish/rebuild 共用 reducer 的 page 准入，不含 DRIVER 或 S2–S4。
公开父为 `27b2f462fae1347789eea342395f76f128e0a1f5`，等价本地父为
`fe4bee055d4f7d0846dcdc85219b5203f8c63f99`，二者完整 tree 均为
`f72dbcd00691bb63a0adf66825ec60d1fbde7c5f`；提交身份不同。

## 不变量

- 页面、访问、库存、视口与 frontier 的任何 page 更新，先校验完整页面事实与
  已完成且 allowed=true 的真实观察、操作类型、源/目的及访问路径绑定。
  简略 page 缺证据时保留有效前缀，标 journal_damaged、退出 2。
- 用 dispatch 索引保存不可变原始页面事实，独立于页面汇总的 min_depth。
  同一 dispatch 的矛盾副本在任何覆盖修改之前停止后缀归约；相同副本幂等。
- 点击回执产生的占位页面只补充匹配观察的缺失字段。独立证实的浅回访降低
  min_depth，保留首次路径和原已验证 metadata。库存/导航的既有绑定保持。
- 带 anchors 的新日志重算四项 metadata；旧完整观察日志仍核对 controls、
  路径、视口及已知待滚动范围，同 dispatch metadata 固定。旧稀疏未绑定行
  不再充当成功页面；它保留为原始证据而非追认覆盖。

## 实际离线验证

Python 3.11.16 与 3.12.13 各 224 项通过。包含原截止、清理看门狗、迟回执、
中断、滚动、深浅重访及实际子进程/匿名管道回归。
新测试文件的 5 项在旧等价父上出现 4 个失败断言：真实 denied 首页稀疏后缀，
以及 signature、identity_version、pending_viewports 的同 dispatch 冲突。
新版本 5 项均通过；正式 rebuild-ui 与共用 reducer 结果逐字段一致，旧 checkpoint
保持原样，冲突前的失败与待办保留；缺字段、相同副本及浅回访正例一并覆盖。

5 个原存储测试的正常前缀由无依据简略 page 换成绑定 restart 观察的空页面；
原损坏后缀、摘要滞后、未知回执与重复完成断言保留。两个计数断言增加 1，
仅对应新增观察 intent 的真实预扣，重复 terminal 仍不增加额度。

实际 CLI 验收脚本 14 场景通过，运行/rebuild 退出码一致；三个旧归档为 0/0/1，
输入 SHA-256 不变。没有设备、Appium、权限变更或新模拟器执行。
上述是本地离线结果；新远端 CI、原 Astra 精确 SHA 复审与完整产品验收待完成。
