# DRIVER 独立基础层（未准入真实设备）

基底为核验后的产品 main `0eadc6b9e08bda2056dcfafe6d5f64bb0895fd0b`。
提取源 `d6c12c4b03d87576c500bbc85f7e32e165c2c48f` 保留不变。
原基础层提交是 #7 的最小可审查基础层。接续候选已加入独立 legacy 正式入口，
详见 [接入范围与未验项](driver-legacy-entry.md)，仍不是完整 DRIVER 验收。
不含 #8 的 DFS、reducer、fixture transport 或其未审逻辑。

## 文件所有权和必要依赖

Codex 串行维护新增 driver_session/driver_errors、HTTP/证据描述、元素解码、
能力配置、运行时身份/进程、设备租约、生命周期记录及固定构建脚本。源码来自
提取源的对应文件；Halt 从 S1 transport 解耦到 driver_errors（行为仍为空异常类）。
driver_session 的 owned_session 从 ui_real 原样提取，外层授权/profile 解析不在本层。
JSON pin 对应原 v7 派生候选及主机工具链；候选不是官方原版或已批准设备驱动。
标准库之外的 Appium/Node/JDK/SDK/npm 产物不打包，由 pin 在进入设备租约前验证。

## 内部适配器合同

owned_session(profile, limits, root, journal) 只供已完成独立准入的调用方使用。
调用方必须验证任务授权、目标/资源归属、私有配置、操作范围和预算，提供新的
私有输出目录。函数不会将任意 profile 当作授权文件，也没有新增用户 CLI 路径。
构建闭合 capabilities，固定运行时代码验证在租约和服务启动前发生；cleanup
必须确认 DELETE 回执、传输未隔离且自有服务已退出，才释放设备租约。

journal 必须实现 append(kind, **fields)，同步持久化、异常向上传播；同一输出目录
写 journal.jsonl，供 lifecycle_final 的前缀摘要绑定。HTTP 层输出 intent/terminal、
health 等事件，不负责 page/frontier/覆盖推导。集成方负责唯一 ID、顺序、原子
检查点、损坏前缀恢复以及 UI 语义校验。禁止把本层事件直接接到不同版本 reducer
并声称覆盖正确；#8 收敛后以明确版本适配及其全部反例验收。

### 接入前的结构准入

owned_session 先验证 capabilities、预算和运行时路径结构，再验证代码与工具链，
最后才取得租约、启动服务。无效输入不会进入后面的任何阶段。能力字典及运行时
路径使用验证后的快照，避免调用方随后修改原字典改变派发目标。该结构检查不是
授权证明；外层仍须绑定私有 profile 与任务授权。它也不是新的用户 CLI 或设备验收。

## 证据与未覆盖

沿用历史真实执行源 `862b66f00736d3b3728780f304870d2a8de20325`、证据提交
`58a68e15c93f831b2537884c9a412ad9a3072173`：自有模拟器 Appium 正向会话、
滚动/Back/断言及清理。该证据属于旧集成源，不是本提取提交实际运行或批准。
旧 zip 不作为本候选版本。新候选只做离线能力守卫、运行时漂移、租约排他、
清理确认/未知创建/消费者失败与传递依赖检查；未连接真机或改变策略。

接续已加入独立 CLI profile 绑定及目标包观察/导航层，正向入口以离线替身验证。
尚缺：S1 journal/rebuild 合同集成、完整 run/retest 的候选隔离模拟器复验、
写入等后续接入、截图、准确新 SHA CI 和原 Astra 审查。可选容器滚动的准入与边界见接入文档。
本候选不宣称完成 #7，更不替代完整产品验收。
