# Software Approval local-test：仅离线依赖复核

这是单独选用的审查工具，不是新签署路径。产品没有引入软件凭据、
降级开关或从检查结果激活的入口。只在原构建机、原构建位置执行：

```sh
python3.12 -I -S -B scripts/review_local_approval.py --review-software-approval-local-test \
  "${HOST_BUILD:?}" "${OWNER_BUILD:?}" "${HOST_LOG:?}" "${OWNER_LOG:?}"
```

后两个输入是同批 build_station_host.py 和 build_custody_service.py 的原始日志。
退出 0 只表示本次测量完成；authorized 恒为 false。退出 2 无测量结论。
原始日志不是信任根。Host 的 generation 包含本地文件身份，复制到新目录须重新核源。
工具用系统 otool 读取 arm64 直接依赖，不启动目标，不查询证书或私钥。
路径常量命中只证明存在相应字节，不证明运行时实际加载。
系统依赖仅计名称，未核验其代码；Python.framework 摘要不覆盖标准库、
动态扩展、工作进程执行的其他程序或运行中的映像。

## 放行前的三项独立决定（均未由本工具实现）

1. **代码要求和闭包**。对两个最终角色分别收齐独立核准的签署标识、
   证书链与版本、实际 DR、每架构 CDHash、整文件摘要。现行
   adapters/macos/custody_peer.h 的 `anchor apple generic and cdhash H"…"` 是对端
   动态要求，不是完整 DR；deployment_identity.image 也未给出每角色 DR。
   需把独立审定的每角色 DR 与实际运行对端、核准最终摘要共同验证。
   只有 ad hoc、只有账户或只有路径均不够。连同 station_main.c 的
   worker/Python home、station_bootstrap.py 的 payload、custody_owner.m 的
   stdlib/lib-dynload、冻结模块和实际加载的外部代码逐一固定版本及来源，
   核实发起者无替换权限，实际加载不符即停。未封闭的解释器不持审批能力。
2. **当前批准独立于调用者**。软件本地试验也须另案选用、另行独审；
   硬件 lookup 失败仍停止。批准记录应由独立操作者在独立受保护的执行主体
   依据当前有效版本、撤销记录及原任务作出，运行账户不得自己恢复旧记录、
   替换批准程序或读用审批密钥。若只有一个可改写双方程序与记录的主体，
   先停在这里。需要可核验的既有主体隔离与当前记录来源，不以本地文件模式、
   旧签名或一次弹窗代替。发行批准与 Owner 会话签发分离。
3. **版本与一次启动**。先核对 Host/Owner 与 Android 各角色的版本化
   证书登记和发行范围，再比较最终 deployment.json 与独立 deployment.sig。
   按 deployment_identity.android_set，server、test、observer 同签，
   Settings 另核固定字节及签者；核 Observer 的 issuer.spki 与签名权限。
   未签摘要不是最终身份。独立资源批准再绑定准确任务、原设备与有效租约；
   临时启动批准只覆盖 owner_activation.Boot 当次原文（最终清单摘要、代次、
   策略、PID、随机挑战、单调时窗），不能转给新实例。每次从 inactive 开始，
   旧记录不复活，撤回后关业务，只对已归属实例作有限清退；未知保留隔离。

## 后续获批批次的验证次序（本轮不执行）

先由独立审查核准源码、构建来源、上述主体与版本边界。再在原私有暂存目录
核对正式登记、私有链接、最终签署实物及批准材料。以下逐项核对，任一失败即停；
进行签名验证和运行实物本身也需事先获准：

```sh
env -u PYTHONPATH -u PYTHONHOME python3.12 -E -S -B -m scripts.verify_deployment_inputs "${FINAL:?}" "${SDK:?}" "${JAVA_HOME:?}" &&
  "$FINAL/workbench-host" --check-build &&
  "$FINAL/workbench-host" --check-deployment
```

通过仍需审定部署、资源、当次启动和在场确认。独立对照错角色、版本变更、
同一主体代批、旧记录重放、过期与撤回均无业务派发。部署前保留原版本与
清单；中止时撤回本次批准，核同实例清退后才按已批准版本恢复，禁止回滚
撤销记录和复用旧启动票。未部署只需搁置本次隔离输出。
