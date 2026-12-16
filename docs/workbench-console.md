# Clone App 双轮工作台 · 0.2.0-preview.1

本版供本机体验。仅针对 Clone App 4.1.0（763）与仓库的 ATW Probe。上一版两次通过分属不同任务，不能用于本版验收。本版尚待原机完成同任务双轮，页面识别与清理仍有实机兼容风险。旧报告中的同包重建读到旧标记问题仍单列保留。

## 在 Mac 上开始

1. 从本提交对应的 GitHub Actions「Clone App console candidate」下载产物。外层压缩包内是保留启动器权限的 `workbench-console-0.2.0-preview.1.zip`。解压后可在 `SOURCE_COMMIT` 查看原始提交。
2. 使用原来的工作台目录、已接通的测试手机和本机 Appium UiAutomator2。需要 Python 3.11 或更高版本、adb 和已启动的 Appium，默认端口 4723。只连接获准的测试机。请确认没有其他测试或手动操作。
3. 双击 `Start.command`，选择含原有 `device.lock` 和 `exploration` 的工作台根目录。程序只读核对原机登记与版本，不导入旧成绩。可通过 `AT01_ROOT` 预设。页面只监听本机回环地址。启动器不会自行测试，也不会接管其他服务。
4. 核对范围，勾选确认，点「开始配对测试」。每次提交只新建一个任务。查看两列 L01–L11、当前步骤、任务号、截图与 XML。完成后可打开 HTML、下载功能需求表和用例。要保留所有证据，请保留原任务目录，单独下载 HTML 无法携带相对路径指向的原件。
5. 关闭浏览器不会取消运行。保留终端直至任务结束。再次打开同一目录可查看历史。旧工作台或更早任务持锁时不抢占，只能重试未派发的排队项。运行中断或清理未知时保留现场，先核对，禁止删除锁或重放动作。

## 执行范围

每轮都要先证实临时包和同名分身不存在，再安装同一份无权限测试包。只操作新建分身。旧数据、其他分身、授权、账号、支付、发送及全局设置均不可操作。包管理和设备身份核对使用 adb，页面操作和原件采集使用 Appium。遇到未知弹窗、列表不完整或归属不明确立即阻断。只支持唯一主用户。清理后再次检查包、首页与会话，未经确认不能复测。

当前仅评估 11 个业务步骤，原 32 个入口另行统计。首轮与复测必须在同一工作台构建、同一设备、同一 APK 和同一计划下完成。两轮各自使用新的会话、分身、标记和进程。退出码 0 表示通过双轮复核，1 表示明确断言失败，2 表示受阻或证据不足。核对任务终态和清理回执，单独的步骤数无法证明整体验收。

## 可复跑命令

解压目录也支持直接运行。ROOT 为既有工作台根目录。KEY 为界面显示的任务号。第二条命令只读核对当前版本的任务原件。

```bash
python3 -B -m workbench console --root "$ROOT"
python3 -B -m workbench.clone.pair_verify --console "$ROOT/clone-v1/$KEY"
```

从全新检出构建需要本地 JDK 与 Android SDK，详见 `.github/workflows/clone-console.yml`。CI 在临时目录中解压，用 Chrome 与匹配的 ChromeDriver 操作启动按钮，验证无设备登记时安全阻断、刷新及打开报告。离线测试使用合成数据，不能代替实体手机。

```bash
python3 -B -m unittest discover -s tests -v
python3 -B fixtures/clone_probe/build.py
python3 -B scripts/package_console.py
python3 -B scripts/check_console.py
```

请只运行可信来源的完整构建，安装包摘要用于核对两轮字节一致性。工作台任务目录含隐私信息，请勿上传原始截图、XML、动作记录、标记或会话信息。
