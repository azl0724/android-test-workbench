# Clone App 探索与重启的四个反例

以下建议用于[全链路契约](../workbench/clone/contract.json)的实现和检查。每条都给出一个会误判的输入。

| 检查点 | 建议采用的判据 | 反例与预期 |
| --- | --- | --- |
| 页面和状态 | 参考 [DroidBot 双图](https://github.com/honeynet/droidbot/blob/master/droidbot/utg.py)，以控件结构聚合页面，另存选中态、可用态和分身身份。只归一化已辨明的动态字段，原证据保持不变。 | 时钟从 11:59 到 12:01 仍算同一状态。勾选变化、两个只差数字的分身都要区分。 |
| 回溯 | 参考 [DroidBot 的 get_navigation_steps](https://github.com/honeynet/droidbot/blob/master/droidbot/utg.py)，仅沿已证实的安全导航边找短路径。每次返回后比对预期的父状态，遇到更短路径，重新计算剩余深度。 | 返回键只收起输入法，页面仍在搜索框。此时禁止按首页坐标执行下一步。若无法安全恢复，保留未走的分支和原因。 |
| 定位和删除 | [UiAutomator2 定位规则](https://appium.github.io/appium-uiautomator2-driver/latest/reference/locator-strategies/)支持精确匹配完整资源 ID 或无障碍描述。发出操作前，重新查找唯一测试标识所在行，把操作限定到该行，确认弹窗再次核对归属。 | 两行都有同一个删除按钮 ID，列表发生重排。若操作按钮无法关联到本次新增分身，或确认对象有歧义，停止并记录残留。 |
| 停止和持久化 | [UiAutomator2 应用命令](https://appium.github.io/appium-uiautomator2-driver/latest/reference/execute-methods/#mobile-terminateapp)以包为单位。仅当独立包唯一属于本次分身时，才可用正超时的 `mobile: terminateApp`，确认 `mobile: queryAppState` 为整数 1。共用宿主时只走分身专属停止入口并取证。重开同一分身，核对新进程启动标识和原持久标记。 | 状态 3 表示仍在后台。只见宿主退出、回到首页或重新打开后读到旧值，都不足以证明分身进程已经停止。无法证实单个分身停止时，L10 记受阻。 |

## 离线复核

在仓库根目录运行以下命令。

```sh
python -B -m unittest discover -s tests -p test_blind.py -v
```

本次退出码为 0，13 项通过。该组使用合成数据，覆盖时钟与选中态、重复控件、深度预算、复测路径偏差和操作超时。分身删除、进程停止及持久化仍须由工作台在真机采证。
