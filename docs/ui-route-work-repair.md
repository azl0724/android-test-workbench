# S1 路径待办与记录类型修复

审查对象：公开 `71f018885e060c0a8921ffd055aa9bf812bdb519`，对应本地 `c0d0c3acce73bef76348442538f417638bcb283d`，共同 tree `0883e5cc46114de9a891b358cb1e19d6864f72a4`。原 Astra 结论 changes_requested；上一轮三个反例已关闭，本次只修后续 P1/P2。

## P1：覆盖事实与路径工作分离

全局 observed_viewports 仍然单调，仅由匹配实际派发的观察增加。coverage 的最新状态键额外包含记录类型、完整路径和深度：其它路线的深层盘点不再覆盖较浅路线的 pending、blocked 或 not_run。path_work 保留已覆盖视口上的未执行路线，且参与完整性/退出码判定。控件待办同样按路径/深度区分，避免域外截断掩盖另一条域内未测路径。

反例为 H→L→M→P、H→C→P、H→R→S→P，P/0→X、P/1→Y。P 的返回条目变化时，保留 H→C→P、depth=3 的 P/1 待办；后续第 4 层观察只确认覆盖，不清该待办。底层 Y 点击 0；无变化正例 Y 点击恰为 1，路径工作清空。

## P2：事件类型不是控件 ID

新控件记录带 record_type=control，视口记录带 record_type=viewport。合法控件 ID `__viewport__` 不再决定其类型。视口专用记录还须满足字段、原因与观察证据契约。

旧 journal 缺类型时，只在完整的旧视口事件形状（control/item 标识加 viewport_pending、viewport_observed 或 scroll_limit 原因）下推断视口类型；普通 inventory/导航记录按控件处理。旧的含混 observed 标识仍走严格证据门禁，保留上一轮伪造观察的失败语义。未知类型/损坏字段终止重建后缀，保留有效前缀的页面与失败。

新增独立回归 `tests/test_ui_route_work.py`：准确两反例、无条目变化正例、旧记录格式、同名控件及坏类型前缀留存。原 S1 截止、清理、回执、导航与覆盖证据校验保留。该修补不含真实驱动候选、设备资料或其它 Goal 接入代码；公开父映射与本地父分别报告，发布仍沿 dots → Muse，原 Astra 审准确新 SHA。

## 本轮实际执行

Darwin arm64、Python 3.12.13。从固定 c0d0c3a Git 对象提取的旧树运行相同 5 项新增回归，退出 1、4 次失败（含子用例）；两项准确负例均复现，健康 Y 点击正例通过。仅含本修补的独立 tree 全量 190 项通过，保留原 185 项；继续开发的完整 Goal 工作树全量 242 项通过。两者树和提交分别交付，不混作同一版本。

在独立修补树通过正式 `python -m workbench run` 和 `rebuild-ui` 重放准确三路线反例，两者退出 2，完整 JSON 一致，H→C→P 的 P/1 待办仍为 1 条。原 14 组 CLI/重建验收及旧归档分别另行执行；不把成功退出当业务通过。Python 3.11/3.12 新 CI、设备或 Appium、本修补的新 Astra 复审均未执行。
