# 0.1 报告试用（离线）

在仓库根目录执行 `python3 scripts/reader_report_trial.py trial-output`，输出目录须尚不存在。
打开 `trial-output/buggy/report.html` 和 `trial-output/fixed-shelf/report.html`。
两份是历史实录的重新排版，不是本轮操作设备。首页原始尝试分别失败两次、通过两次；
其规则分类缺少现代生产者凭据，唯一业务用例通过率均显示“无可判定用例”。

已有 schema 1 归档可连同原 evidence 目录复制到新目录，再执行
`python3 -m workbench report 新目录/report.json`。入口只新建同目录 report.html，
保留原 JSON、证据相对位置和原运行退出码；渲染成功的进程退出码不是测试通过。
HTML 含输入的环境、文本和错误，公开前单独脱敏。

试用脚本也会用空 PATH 执行正式 run，验证未准入驱动在调用 adb 前停止、保留失败报告及零 UI 动作；
这是刻意构造的主机失败，不是实际设备故障。报告重建不需要设备。
真实会话、控件发现、点击后观察、返回、正式 retest 与收尾仍待同版本真机验证。
