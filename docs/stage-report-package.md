# 首次观察报告的离线交付包

此工具整理现有首看报告，供用户解压后直接打开 HTML。它复用现有结果分类器和
HTML 渲染器，不连接设备，不安装、签署或激活制品，也不改变运行入口的准入条件。
原 Mac 首次正式运行继续按 [本地首看入口](first-session-local.md) 完成。

在生成这份报告的准确候选源码中运行：

```sh
python scripts/package_stage_report.py create /path/to/run \
  --source-sha FULL_COMMIT_SHA --output /private/path/first-observation.zip
python scripts/package_stage_report.py verify /private/path/first-observation.zip
```

`create` 只接受现有分类器判定为 `complete` 的首次目标包观察记录，且当前目录没有
`report-errors.json`。它从原 JSON 重算 HTML 并逐字节比对，拒绝缺失、过期或不一致的
HTML，保留输入文件。输出必须是新路径，工具不会覆盖已有包。

包内固定包含 `report.json`、`report.html`、`manifest.json` 与中文 `README.md`。
不递归收集运行目录，也不收集设备配置、签署材料、原始日志或无关截图。
输出为本地私有文件；沿现有证据脱敏与核收流程提供给验收者，不自动上传。
`verify` 核对成员、长度、SHA-256，并再次重算 HTML，不解压、不运行 HTML。

**证据范围：** `complete` 是原报告自身的一致性及清退状态分类。
打包工具无法独立证明报告来自真实手机；合成测试可以构造一致输入。
清单始终记录 `evidence_origin=not_verified_by_packager`。
`--source-sha` 是操作者提供的源码引用，不是本工具验证过的运行版本或构建证明。
真实原机执行、准确构建、CI、独审与发布结论仍分别核收；退出 0 只表示文件检查成功。

本包仅覆盖首次可见控件投影与报告中的同会话清退，不证明首页、导航、Back、
完整页面层级、截图、业务断言或完整自动化测试目标已经完成。

设计借鉴了 [device-env-check 的发布验收](https://github.com/poll-poll134/device-env-check/blob/c8f2631dc62ea6937e8cd1d312c2fa77f2450be1/scripts/release_smoke.py)
与[本次产物打包](https://github.com/poll-poll134/device-env-check/blob/c8f2631dc62ea6937e8cd1d312c2fa77f2450be1/package.sh)机制；
本实现使用本项目的报告格式与现有模块，没有引入其设备操作流程。
