# 独立 local-test v2 审核候选（未登记、未授权、未部署）

只用于审查。下列独立比较器不是签发端。文末为显式集成候选；无自动选用路径。
单独编译命令（Mac arm64、项目已核 SDK 34 和 JDK 17，输出目录须不存在）：

    sh scripts/build_local_review.sh --software-local-test-v2 "${REVIEW_OUT:?}"
    "$REVIEW_OUT/approval-review" --review-software-local-test-v2 </dev/null
    python3 -B -m unittest discover -s tests -p test_local_review_v2.py -v

第二条在当前源码应退出 2，independent_enrollment_missing。仅记录自身已加载的
映像数和系统路径前缀，非 DR、代码身份或后续加载证明。此工具不执行 Host、
不读取钥匙串。即使未来比较通过也没有授权输出。编译器链接结果不作发布身份。

## 有限审查协议（待独审）

一轮一实例；大端。每条固定正文后接一字节签名长度 8..72 和 DER ECDSA
P-256/SHA-256 签名，三个角色的公钥均为不同的 65 字节未压缩点。
只收以下顺序，末尾须结束，整个输入 673..865 字节：

1. WBA2 当前记录：4 字节域，8 字节正 epoch（最高位为零），依次是准确最终
   manifest 摘要、范围摘要、当次 Owner boot 绑定摘要、审核进程新挑战（各 32），
   4 字节总有效毫秒数 1..60000，临时 Owner 公钥，原意图与预留承诺各 32。
   摘要为 SHA-256；范围须绑定 local-test 版本、原资源、动作、租约和撤销代次。
   boot 绑定须覆盖完整 owner_activation.Boot.body。独立当前记录方必须从自己的
   有效清单和撤销状态取值，而非给调用方旧记录换挑战重签。
2. WBC2 启动证书：仅替换 WBA2 的域；其余逐字节相同。审核进程从已验 WBA2
   唯一重建待核正文，先显示清单及范围摘要，操作者须从独立原件核对并在本机
   终端输入该正文摘要，随后才接受单独批准根签发的 WBC2。键盘确认本身不认证
   操作者，不给签发权限；独立批准人须另核完整记录、动作、时限、临时公钥
   归属及未撤销状态。没有通用消息签署入口。
3. WBR2 当次凭据：域 + WBC2 正文摘要 + 两项原承诺，由该临时 Owner 签署。
   Host 侧独立原生比较器及 Android 比较器均核三签及绑定。Android 的 reserved
   必须来自本次已认证的独立预留，不得从上述帧构造。验证一次消费，撤回时
   close；本轮比较不绑定真实服务、不发 Bundle。旧格式、混合版本均不回退。

## 上线前仍需独立决定

- 由已有独立发行批准角色提供真实当前记录来源、独立批准程序及两个不同的
  稳定公钥登记。批准者必须独立于 Host/Owner 的可写主体，能查验当前有效
  epoch **和**摘要；缺源即停。本机同 UID 恢复旧清单、旧登记与新挑战，
  不应获得 WBA2。若当前记录方本身也可被一起回滚，两端验签无从证明当前性；
  此项需独立验证，不把结构负例计作关闭。完整输入流仅作离线比较，
  未实现在线撤销传递、跨端预算转移或操作者身份认证。
- 核每个角色最终实际 DR、版本、CDHash、整文件与受保护加载闭包，
  核实际进程依赖、Library Validation 和不可替换性，不只验证文件名或系统路径。
  审核主体不得继承 Host 的外置 Python 信任。若只有同一可写主体，停在这里。
- 若独立批准未来迁移，须在已审发行的 Host 和 Android 制品**共同固定**
  v2 模式和两根，另核证书版本、部署清单与权限关系，原 v1 资产不复用。
  由真实独立资源批准提供相同预留及连续撤回；各端采用原剩余绝对截止和本地
  上限较早者，传输时间计入，不从收到证书重新起算。临时 grant 不替代原
  租约、发送关闸、一次核销及清退。未知状态保留隔离。此前不得启用。
- 接入前须以独立批准的有效链验证正常一次、错角色、旧登记重放、撤销、
  过期和迟到交付。现有测试仅覆盖无签名结构比较、错配及缺登记。
  当前回退只需搁置独立构建目录；无服务、凭据或系统配置需要恢复。

## 集成候选：软件模式是独立选择，不是硬件错误分支

在隔离目录从根目录执行以下构建；均无 job 注册、签发或设备操作。Host
沿用同一个封装器，无模式开关。Owner 和 Observer 各为独立编译目标：

    python3.12 -I -S scripts/build_station_host.py ../host
    python3.12 -I -S scripts/stage_custody_owner.py build-software-local-test-v2 "$OUT"
    python3.12 -B -m scripts.build_observer_apk --software-local-test-v2 --sdk "$SDK" ../observer
    PYTHONPATH=tests python3.12 -B -m unittest -v test_software_boot

1. 发行与资源批准须一致。软件专用 grant 必须以 software-local-test-v2:
   开头且有非空后缀。它必须与已签 policy、独立登记及 software_boot._ROOTS
   对应。两根为依序固定的当前记录、启动证书公钥点，与发行及站点公钥均不同。
   只允许 observed-home-once/1、run、60 秒和 27 次。部署签名原像额外包含
   software_local_test_v2（points 为两点串接摘要，designated 为 Host、Owner
   各自 codesign 指定要求行的摘要）。仍校验签署链、映像摘要、实际对端
   audit token 与 CDHash。静态 DR 不证明已加载依赖或独立操作人身份。
2. 专用 Owner 只查经批准的本机非同步软件 P-256 项，核 tag、非 token 和
   公钥；硬件二进制仍只查原硬件项。软件 issuer.spki 与相应 scope 单独核准，
   不复用硬件发行资产。原 reserve / redeem / cancel 和内部 WBR1 仍为
   必需的站点回执，不替代软件临时 grant。初始 Boot.body 使用 WBLA2 域。
3. 在已核有效 Boot 和同一活租约内，Owner 产生仅内存单次密钥。原 journal
   目录内独占写 local-<前108字节摘要>.request：WBC2 前108字节、临时点、
   两个承诺。范围摘要为 SHA256(ASCII workbench/software-local-test/2
   加零字节加两承诺)，承诺为规范原租约请求及 reserve 签名的各自 SHA256。
   独立批准方须从自己的当前原件验证发布、时间、撤销、资源、预留和临时点归属；
   请求文件本身无授信作用。原审核程序的挑战和人工核对不由 Host 生成。
   同名 .approval 必须一次性完整交付已验 WBA2、WBC2 两条记录，正文有效期
   60000 ms；原准入截止仍更早（最多 10 秒，包含签发与兑换），不续期。
   若实际独立批准来不及，取消并隔离，不能把这条路径算作已可现场运行。
4. Owner 验两签后一次性签 WBR2。WBLA2 的前 109 字节与原布局一致，仅域不同。
   后接完整预期证书正文；站点签名前 382 字节。接一字节签名长及签名、
   WBA2 记录、证书签名长及签名、WBR2 记录。省掉重复证书，原 1133 上限不变。
   Host 与软件 Observer 从认证站点原像独立取得预期值；核本轮摘要、原承诺、
   boot、传输 transcript 和三签。软件 Observer 的两个点只能来自它自己的
   workbench/local-v2.points 资产。无该资产即停止。两种 Observer 不协商。
   Owner 持续核批准文件身份与时限，失效走原 STOP 和独立清退；不重试未知。

公开构建未登记任何公钥、签署项或任务，不含有效的独立批准输入。
结构测试替换密码边界时只验证字节和状态，不能作为有效链或设备验收。

### 显式 operator-once 子模式（待部署审查）

仅限 `software-local-test-v2:operator-once:` 后接原选择摘要。信任原 Mac
操作者及本机 OS，不声称防同一操作者篡改或系统回滚。保留不同用途的软件
公钥和原 Android 双验签格式，不代表两人批准；硬件及原外部审批模式不回退。

* Host 的 `--prepare-local-once` 读取原配置、原私有日志与组件回执，
  核对受控选择、锁和已确认启动组件；只生成候选绑定，不证明当前在线。
  私有构建使用 `scripts/stage_operator_build.py` 的 prepare、measure、
  overlay 三步。先补经核的 PROFILE、TASK、两份公钥 PEM、station.tag、
  local-v2.points 和 exchange.o，再核对测量值，在独立源副本叠加输出。
  测量值不是批准；正式发布签名、实际映像清单和原站点检查仍生效。
* 已登记 Host 的 `--approve-local-once` 在上述三个输入后接 PROFILE、TASK。
  仅允许一次 60 秒、27 次请求、单导航及 Back 的 run。操作者在前台终端
  核对目标、动作、部署与意图并确认；私有目录独占创建 local-current-摘要。
  Owner 使用本机软件签署项（标签为 SHA256(ASCII workbench.operator-once/1
  拼接对应 65 字节公钥点)），先独占落盘 .spent，再激活及核准实时租约。
  墙钟和单调钟共同限制 90 秒总窗口；余量不足即停止，绝不续期。
* 移除当次 current 文件使后续核验失效；保留 .spent 和日志，不重用本轮。
  仅在已兑换、原租约、原代次、在场核实后向私有子进程提供唯一目标策略。
  断连、撤销或证据不全仍走原清退和隔离；既有隔离须独立核实后处理。

在 prepare 和 measure 之间，原操作者可以用相同四个私有输入将模式切到
`bind`。程序只在前台终端接收已核对的 runtime、candidate、node、sdk、
java 路径，排他 system_port，以及首页和唯一只读目标两组选择器。
不从终端接收设备地址、授权引用、任意能力或任务预算。工具从原选择与组件
回执派生关联，核实固定运行时和工具链，使用正式 load_scope、once_intent
回读 PROFILE/TASK。已有文件不覆盖；部分输出不得使用。该步骤不观察手机，
不验证当下端口占用、控件或身份，不签署或清除隔离。操作者须核实现场值；
未取得实际值时保持未准备状态，禁止从合成用例或历史地址补值。
