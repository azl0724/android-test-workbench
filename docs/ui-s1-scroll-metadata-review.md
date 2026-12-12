# S1 未确认滚动与页面元数据修订

公开父 `85527eb4fa300439a380f262f13e9d243cc10c28`，独立本地父
`2ff8f0e6026cc11c0c6d74fda9b84f0c5e49a9cd`，共同 tree
`7b48902d950b0adcd380ca389025dc43fad09411`。仅 S1 合成离线日志与观察契约。

## 统一的观察义务

接受点击/导航回执或 page 时，已知多视口且滚动性质未确认的观察均建立
scroll_unconfirmed 义务。深度范围内该义务阻止父边 expansion_completed；
域外保持 excluded_by_depth，不派发额外滚动或点击。
已完成、待证、深度排除和冲突记录分别保留，不用 finish(true) 改写证据含义。

## 完整页面元数据

terminal 额外保存已在作用域内观察到的 anchors，从而可复算完整 synthetic snapshot
signature。原子点击生成的 page 保留 identity_version、signature、inventory、
pending_viewports；正式 page 事件须与对应观察一致，缺字段或冲突保留原有效页面
并标 journal_damaged。匹配同一 dispatch 的正式 page 可补全旧日志占位记录；
后续访问只降低 min_depth，首次 path 和与其绑定的元数据保持不变。
旧 terminal 缺 anchors 时保留原有绑定 page 的兼容路径，不把缺失信息当作新签名证明。

## 验证范围

新增独立测试复用原夹具：实际 navigation_reached 前 11 条事件，保存同一清理，
分别追加 finish(true) 或提前完成后缀；无先前失败与已有失败两种情况均保留域内
滚动待办并退出 2。深度 2、4 边界不发滚动。健康 H→A→B 逐页对照四字段，
深浅重访保留首次路径/元数据与最小深度；四字段冲突和缺 inventory 保留有效前缀。
原点击 SIGINT、深浅路径证明、截止及清理回归继续运行。

没有 Android/Appium、设备权限或 DRIVER/S2–S4 变更；独立审查待新远端 SHA。
