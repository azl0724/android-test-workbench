# 在 PNG 编码前取第二份完整界面树

工作台 preview.18 的可选模式通过独立的 Appium 驱动和同签名测试包采集。标准安装不使用此接口。源代码编译、设备连接、有效首帧和覆盖分别验收。

## 第 32 项的观测

各列单位为毫秒。窗口从截图前一次 XML 在主机返回，到截图后下一次 XML 返回。额外核对是继续取样前再次检查前台。

| 窗口 | 前台 | 截图请求 | 前台 | 后置 XML | 额外核对 | 其余 | 合计 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 首采 | 625 | 8,467 | 586 | 1,947 | 0 | 33 | 11,658 |
| 补采一 | 449 | 5,426 | 544 | 2,282 | 0 | 33 | 8,734 |
| 补采二 | 624 | 3,339 | 442 | 2,115 | 488 | 41 | 7,049 |
| 补采末次 | 439 | 3,289 | 444 | 2,387 | 441 | 41 | 7,041 |

四窗共 34,482 毫秒，截图请求 20,521 毫秒，后置 XML 8,731 毫秒。四张图都未通过前后状态检查。旧日志仅记录外层请求，无法区分位图取得、PNG 编码及传输延迟。前置源另有一次耗时 8,413 毫秒，在上表起点之外。持续漂移不应靠再次新建任务解决。

## 实验契约

1. 只允许一个已核准、独占的 UiAutomator2 会话进入。主机先检查前台和预算，为本次调用生成一次性编号。只接受对应调用的回执，不重试、不复用旧图。
2. Android 适配器要求同包的受信任会话实现绑定包名、活动与预算检查、刷新缓存读取完整源和本机阻断检查。每次读源前后均核对活动窗口归属。缺包节点、跨应用、密码节点、无活动窗口、失败或超限一律拒收。禁止以恒真判断代替本机策略。
3. 通过已有 UiAutomation 取原始位图，马上读第二份源。完成两侧核验后才无损编码 PNG，退出时回收位图。两次读数仍有间隔，无法排除界面短暂切换后恢复。设备计时使用单调时钟，时限按操作返回后拒收，避免在不明确的状态下重发。
4. 返回 JSON 仅包含 schema、request_id、before、after、image、interval_ms、bitmap_ms、encode_ms。主机计时单列，禁止将两台机器的时钟直接相减。区间含位图采集，不含 PNG 编码、Base64 或结果回传。设备侧两份 XML 各限 4,000,000 字节，PNG 上限 16 MiB。
5. 主机重查绑定会话、前台、两份树归属、完整状态、阻断与图像。仅交付同一窗口前源和原图，未配对原件不得落盘。位置、权限和动作风险仍需由正式执行器在操作前重新定位、判断。合成材料不得计入真实覆盖。

## 复验和剩余依赖

在仓库根目录用 JDK 17 和 API 34 验证。CI 的 paired-capture-experiment 仅运行下列等价离线检查。

```sh
src=experiments/paired_capture
classes=$(mktemp -d)
javac -encoding UTF-8 -Xlint:all -Werror -d "$classes" "$src/PairedCapture.java" "$src/test/PairedCaptureTest.java"
java -cp "$classes" dev.workbench.capture.PairedCaptureTest
javac -encoding UTF-8 -cp "$classes:$ANDROID_HOME/platforms/android-34/android.jar" -d "$classes" "$src/AndroidCapture.java"
python3 -B "$src/timing.py"
python3 -B -m unittest discover -s tests -p test_local_capture_pair.py -v
```

## 隔离构建与真机验收

使用 Appium Android 提交 `31de0505539af35602cbe62519d95702702b8195` 的干净独立副本。工作台仓库根目录执行以下命令。变量分别代表上游源码、经过核验的原专用 Appium 目录、新空路径、原受保护驱动入口及核准的依赖目录。

```sh
d=experiments/paired_capture
python3 -B "$d/prepare_server.py" "$UPSTREAM"
(cd "$UPSTREAM/packages/uiautomator2-server" && env -u CI bash gradlew --no-daemon --max-workers=2 :vendor-xpath2:jar :app:assembleServerDebug :app:assembleServerDebugAndroidTest)
python3 -B "$d/driver/overlay.py" "$OLD_HOME" "$NEW_HOME" --driver "$DRIVER" --dependency-root "$DRIVER_DEPS" --dependency-root "$DEPENDENCIES" --dependency-root "$MODULES"
```

核验 `dev.workbench.uiautomator2.server` 与其 `.test` 包的签名、摘要、目标和权限。禁止覆盖系统中已有的包。驱动保留原 8.7.3 的能力约束和平台保护。新驱动只在受控 Appium 进程中加载，禁止由驱动自动安装、重签或替换测试包。设备服务仅监听本机回环地址，关闭视频流与调度历史。主机专用日志仅保留服务身份和会话生命周期。对应启动、核验和清理步骤见 [Mac 交接](../../docs/mac-start.md)。

只对已绑定的同一前台应用使用 `mobile: atwCapturePair`。传输故障时不重发。一次动作后的状态漂移仅可在现有采样预算内丢弃后重新取完整配对。任何一次丢失归属或命中阻断均停止。配对时间不含 PNG 编码与回传。界面两次读数相同不能排除中途短暂变化。

最终验收要求在设备上实测窗口和总耗时，独立确认状态一致、PNG 可解码、拒收原件无残留。若仅节省编码等待仍无法匹配，保持受阻。离线测试、编译成功及假设时延均不折算为真机成功。

### 原工作台使用分离的依赖目录时

原 Mac 的 Appium 安装目录与受保护驱动分开。只复制驱动会导致模块加载失败，此时服务的 `/status` 仍可能返回成功。上述制备命令可追加以下参数。

- `--appium-peer "$APPROVED_APPIUM"` 指向经核准的 Appium 3.9.0 包目录。目录必须在已列出的依赖范围内。新目录的 `node_modules/appium` 指向此包。发现更近的同名冲突时拒绝生成。
- `--policy-profile scripts/policy_caps.mjs` 仅用于已核验的旧版能力白名单。在新副本中替换为强制禁用服务自动安装的版本。原版和新版逐字节核验 SHA-256。其他版本需重新核对，不可套用。

制备后核对原依赖摘要没有变化，空载启动必须同时具备正确的实际驱动路径、唯一加载标志与就绪回执。确认退出和释放端口后才进入真机交接。主机工作台的 ZIP 不包含独立驱动，核验 ZIP 无法代替核验驱动。

### 安装前后核对身份

使用当前用户的包名过滤结果时，主包和同名加 `.test` 的测试包可能一起返回。不能按行数推断是否存在重复安装。使用 `driver/identity.py` 的 `check_identity` 分别核对每个已安装的助手。它接受两种系统输出前缀，逐字匹配包名和独立读取的应用编号，并要求按 UID 反查仅有目标包。反查不得带包名过滤条件。身份异常不打印原始内容，保留现场并停止。这个离线检查不能证明待安装包不存在，也不能代替 APK 摘要、签名、安装范围和测试目标检查。

### 原始响应的编码标记

固定上游版本的 [NettyHttpResponse](https://github.com/appium/appium-android/blob/31de0505539af35602cbe62519d95702702b8195/packages/uiautomator2-server/app/src/main/java/io/appium/uiautomator2/http/impl/NettyHttpResponse.java#L22) 显式添加 `Content-Encoding: identity`。它表示未压缩。设备端响应允许该单一值或没有此头，拒绝空串、多值、压缩内容和非成功响应。长度、会话、请求号及完整字段检查始终执行。回归测试同时覆盖两种未压缩表示，不能只用缺失该头的模拟响应。

### 每两秒变化一次的设备测试页

将仓库自有 Probe 的构建脚本、资源、MarkerGuard 和零权限清单复制到独立临时目录，使用本目录的 [动态 Activity](dynamic/MainActivity.java) 构建。构建检查见 console 工作流。禁止覆盖已安装的 Probe 或把动态构建混入发行包。动态页仅在前台时刷新一个固定宽度的计数文本，另有一个无业务动作的入口。

同一进程设置 `ATW_CAPTURE_MODE=paired-v1` 和 `AT01_APPIUM_PORT=14723`。在已核验的独占设备与专用驱动下，仅对该临时 Probe 使用工作台的 Phone、navigation_view 和 Engine.move，启动一次。检查同一启动是否有完整的配对时间、匹配结果和有效原图。稳定等待后再用工作台原有前后台和阻断检查保护的一次只读源观测核对文本确有更新。仅回传布尔和计时，不保存这次额外读数。任何异常即停。没有更新或缺少有效图树不算动态页通过。清退验证覆盖会话、转发、临时包和原助手。不触发探索队列。夹具结果不计入真实应用覆盖。
