"""Run functional exploration or recheck one finding from a previous run."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from os import write as _write_receipt_bytes
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4
import xml.etree.ElementTree as ET

from .android import AndroidDevice
from smoke_settings import ConnectRefusedBeforeSend, DeviceSelectionError
from .explore import explore
from .rules import load_rules, run_rules, rule_kind
from . import retry_contract


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fingerprint(rule):
    encoded = json.dumps(rule, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def retry_recipe(args, require_serial):
    """Argv, not shell code. Persist synthetic reader labels only; prompt for private inputs."""
    argv = [args.command]
    needed = []
    def private(flag):
        argv.extend([flag, 'REENTER_' + flag[2:].upper().replace('-', '_')])
        needed.append(flag)
    if args.command == 'run':
        argv.extend(['--package', args.package])
        for flag in ('max_pages', 'max_depth', 'max_actions'):
            argv.extend(['--' + flag.replace('_', '-'), str(getattr(args, flag))])
        if args.check_saved_item:
            if args.package == 'dev.workbench.fixture.reader' and args.check_saved_item in ('Atlas', 'Harbor'):
                argv.extend(['--check-saved-item', args.check_saved_item])
            else:
                private('--check-saved-item')
    else:
        private('--report')
        private('--issue')
    argv.extend(['--repeats', str(args.repeats)])
    for flag in ('rules', 'serial'):
        if (require_serial if flag == 'serial' else getattr(args, flag, None)):
            private('--' + flag)
    if getattr(args, 'html_report', False):
        argv.append('--html-report')
    return {'argv': argv, 'reenter': needed}


def bounds(lo, hi):
    def convert(raw):
        value = int(raw)
        if not lo <= value <= hi:
            raise argparse.ArgumentTypeError(f"expected {lo} through {hi}")
        return value
    return convert


def parser():
    p = argparse.ArgumentParser(description="Android 黑盒功能探索、业务验证和问题复测")
    commands = p.add_subparsers(dest="command", required=True)
    report = commands.add_parser("report", help="离线读取归档，在同目录新建 report.html（不覆盖）")
    report.add_argument("archive", type=Path)
    recover=commands.add_parser('inspect-quarantine',help='在原恢复锁下保存私有证据；不解除隔离')
    recover.add_argument('--guest-read-config',type=Path,required=True)
    reads=recover.add_mutually_exclusive_group()
    reads.add_argument('--attended-resource-nomination',action='store_true',
                       help='新系统确认：在原恢复锁内仅核对机主指认与现存传输；不建会话')
    reads.add_argument('--attended-helper-signals',action='store_true',
                       help='同锁在场确认一次：只观察三个固定助手名的 PID 信号，不确认归属或解除隔离')
    reads.add_argument('--observe-automation-process',action='store_true',
                       help='同锁被动核对默认自动化监听进程；不请求服务或设备')
    reads.add_argument('--attended-launcher-component',action='store_true',
                       help='本机在场单次查询：仅当前 Android 用户 0 的固定包桌面组件')
    reads.add_argument('--observe-selected-transport',action='store_true',
                       help='同锁仅记录现存 ADB 服务的单连接选择回执；不发送设备命令')
    reads.add_argument('--read-installed-identity',action='store_true',
                         help='仅向受信调度器申请固定包当前用户的身份字段；不会启动应用或解封')
    reads.add_argument('--attended-installed-identity',action='store_true',
                       help='候选：仅在已绑定通道和原恢复锁内申请 macOS 本人在场的单次读取')
    init = commands.add_parser('init-guest-read',help='初始化原机 Clone App 专用只读配置（不连接设备）')
    init.add_argument('--serial-file',type=Path,required=True,help='原操作者已核定的私有单行设备选择文件')
    init.add_argument('--sdk',type=Path,required=True)
    init.add_argument('--output',type=Path,required=True,help='私有目录中的新配置文件')
    run = commands.add_parser("run", help="探索已安装应用，可附加业务规则")
    run.add_argument("--package", required=True)
    run.add_argument("--check-saved-item", metavar="TITLE",
                     help="根据探索到的详情、收藏和书架入口，自动组装并执行持久化业务检查")
    run.add_argument("--max-pages", type=bounds(1, 500), default=12)
    run.add_argument("--max-depth", type=bounds(0, 20), default=3)
    run.add_argument("--max-actions", type=bounds(0, 2000), default=40)
    replay = commands.add_parser("retest", help="复测上一次报告中的一个问题")
    replay.add_argument("--report", type=Path, required=True)
    replay.add_argument("--expected-package", help="报告复跑时绑定原目标；普通手动复测可省略")
    replay.add_argument("--issue", required=True)
    compare = commands.add_parser("compare", help="离线对照旧报告与一次单问题复测")
    compare.add_argument("--baseline", type=Path, required=True)
    compare.add_argument("--current", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True, help="独立的空输出目录")
    for cmd in (run, replay):
        cmd.add_argument("--page-evidence", action="store_true",
                         help="仅收集已绑定的页面证据；未绑定的异常现场只留结果，不取全屏")
        cmd.add_argument("--appium-port", type=bounds(1, 65535), default=4723,
                         help="本机 127.0.0.1 Appium 服务端口（默认 4723）")
        cmd.add_argument("--report-retry", metavar="CONTRACT", help="报告生成的复跑入口：核对选择约束与原规则执行顺序")
        cmd.add_argument("--html-report", action="store_true", help="附加本地静态 HTML 报告（不自动脱敏）")
        cmd.add_argument('--guest-read-config',type=Path,help='仅限只读预检的私有配置')
        cmd.add_argument('--guest-qtscrcpy-peer',action='store_true',
                         help='仅核对固定 QtScrcpy 3.3.3 arm64 内含的 ADB；不是设备授权')
        cmd.add_argument("--guest-read-preflight", action="store_true",
                         help="只核对受控 Mac 既有 ADB 基线，出报告后停止，不建会话")
        cmd.add_argument("--driver-route", choices=("A","B"), default="B",
                         help="A: 专用官方驱动（当前策略冲突，启动前停止）；B: 既有保护型入口")
        cmd.add_argument("--device-profile", type=Path, help="私有且明确绑定任务的驱动配置")
        cmd.add_argument("--task-config", type=Path, help="绑定目标、授权引用与运输预算")
        cmd.add_argument("--rules", type=Path, help="业务规则 JSON")
        cmd.add_argument("--serial", help="ADB 设备序列号")
        cmd.add_argument("--repeats", type=bounds(1, 20), default=1, help="业务规则或问题的复测次数")
        cmd.add_argument("--output", type=Path, default=Path("artifacts/runs"), help="每次生成独立子目录")
    return p


def replay_input(args, rules):
    old = json.loads(args.report.read_text(encoding="utf-8-sig"))
    if not isinstance(old, dict) or old.get("schema") != 1 or not isinstance(old.get("issues"), list):
        raise ValueError("不支持的报告格式")
    matched = [v for v in old["issues"] if isinstance(v, dict) and v.get("id") == args.issue]
    if not matched and any(isinstance(r, dict) and r.get("id") == args.issue
                           for r in old.get("exploration", {}).get("suggested_rules", [])):
        raise ValueError("该 ID 是探索生成的导航建议，不是已记录问题；retest 未执行")
    if len(matched) != 1:
        raise ValueError("未找到唯一的问题 ID")
    issue = matched[0]
    if issue.get("kind") == "business_assertion":
        rules = [r for r in rules if r["id"] == issue.get("rule_id")]
        if not rules or fingerprint(rules[0]) != old.get("rule_hashes", {}).get(rules[0]["id"]):
            raise ValueError("请通过 --rules 提供与原报告匹配的业务规则")
    elif issue.get("kind") not in {"ANR", "app_error", "process_crash", "process_anr"}:
        raise ValueError("无法识别的复测类型")
    return old, issue, rules


class Evidence:
    def __init__(self, directory, device, *, bound_only=False):
        self.directory = directory
        self.device = device
        self.notes = []
        self.count = 0
        self.bound_only = bound_only

    def __call__(self, label, xml=None):
        return self.capture(label, xml)

    def capture(self, label, xml=None, *, on_saved=None):
        if getattr(self.device,'observed_home',False) is True:
            self.notes.append("本轮仅保存已观察的结构投影，未另读页面或采集屏幕像素。")
            return []
        self.count += 1
        prefix = f"{self.count:03}-" + re.sub(r"[^A-Za-z0-9_-]", "-", label)[:70]
        if self.bound_only:
            self.notes.append(f"{prefix}: fault_window_unbound；保留实际结果，未采集异常现场")
            return []
        paths = []
        destination = self.directory / "evidence"
        destination.mkdir(exist_ok=True)
        for ext in ("xml", "png"):
            try:
                if ext == "xml":
                    tree = ET.fromstring(xml if xml is not None else self.device.source())
                    for node in tree.iter():
                        if node.get("password") == "true":
                            for key in ("text", "content-desc"):
                                if key in node.attrib:
                                    node.set(key, "[redacted]")
                    data = ET.tostring(tree, encoding="utf-8", xml_declaration=True)
                else:
                    data = self.device.screenshot()
                    if not isinstance(data, bytes) or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                        raise ValueError("无有效 PNG 数据")
                file = destination / f"{prefix}.{ext}"
                file.write_bytes(data)
                paths.append(file.relative_to(self.directory).as_posix())
                if on_saved is not None:
                    on_saved(list(paths))
            except Exception as error:
                self.notes.append(f"{prefix} 采集 {ext} 失败 ({type(error).__name__})")
        return paths


def status(data):
    if data["errors"]:
        return 2
    from .observed_trace import initial_result
    first=initial_result(data)
    if first is not None:
        return 0 if first=='complete' else 2
    exploration=data["exploration"]
    if (data.get('environment',{}).get('start_mode')=='observed_home'
            and exploration.get('limits',{}).get('max_actions')==1):
        from .observed_trace import page_evidence
        index = page_evidence(data)
        if index is not None:
            if index.get('back',{}).get('outcome')!='home_observed':
                return 2
        elif not any(row.get('return_observation',{}).get('home_observed') is True
                     for row in exploration['coverage']):
            return 2
    if data["issues"]:
        return 1
    if any(rule["status"] in {"blocked", "mixed"} for rule in data["validation"]["coverage"]):
        return 2
    if not data["exploration"].get("pages") and not data["validation"]["coverage"]:
        # Navigation replay can complete without indexing any pages.
        if not any(r["status"] in {"not_reproduced", "not_observed"} for r in data["exploration"]["coverage"]):
            return 2
    return 0


def execute(args, device_factory=AndroidDevice):
    from .report import write_report
    rules = load_rules(args.rules) if args.rules else []
    # Snapshot the validated input before retest selects a rule or exploration adds one.
    handwritten = {r["id"]: fingerprint(r) for r in rules}
    retry = getattr(args, 'report_retry', None)
    # Incoming contract admits this invocation; outgoing recipe describes this
    # invocation, including a selector supplied by the current environment.
    env_serial = os.environ.get('ANDROID_SERIAL')
    selected = args.serial or env_serial
    required_by_parent = False
    if retry is not None:
        rules, required_by_parent = retry_contract.resolve(retry, rules, handwritten)
    explicit = bool(selected) or required_by_parent
    order = [handwritten[r['id']] for r in rules]
    generated = []
    old = issue = None
    if args.command == "retest":
        old, issue, rules = replay_input(args, rules)
        package = old.get("package")
        if getattr(args, 'expected_package', None) not in (None, package):
            raise ValueError('复跑归档包与预期目标不符')
    else:
        package = args.package
        if args.check_saved_item is not None:
            if not args.check_saved_item.strip() or len(args.check_saved_item) > 160:
                raise ValueError("请指定 1 至 160 个字符的测试条目标题")
            if any(r["id"] == "auto.library-persistence" for r in rules):
                raise ValueError("已存在同名内置规则 auto.library-persistence")
    if not isinstance(package, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*", package):
        raise ValueError("请输入有效的 Android 包名")
    root = args.output / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:12])
    root.mkdir(parents=True, exist_ok=False, mode=0o700)
    result = dict(schema=1, started_at=now(), package=package, environment={}, mode=args.command,
                  exploration=dict(pages=[], coverage=[], issues=[]), validation=dict(coverage=[], issues=[]),
                  issues=[], errors=[], evidence_notes=[], rule_hashes={r["id"]:fingerprint(r) for r in rules})
    result['validation']['execution_started'] = False
    if args.command == 'retest' and getattr(args, 'page_evidence', False):
        result["page_evidence_scope"] = "issue_retest_without_navigation_observer"
    recipe = retry_recipe(args, explicit)
    recipe['argv'].extend(['--report-retry', retry_contract.encode(order, explicit)])
    recipe['package'] = package
    if args.command == 'retest':
        recipe['argv'].extend(['--expected-package', package])
    result['rule_classifications'] = {
        r['id']: dict(rule_hash=fingerprint(r), kind=rule_kind(r, package), source='validated_rule_definition/1')
        for r in rules}
    if old is not None:
        result["baseline"] = {"issue": args.issue, "started_at": old.get("started_at"),
                              "version": old.get("environment", {}).get("version")}
    pages = None
    entered = False
    context = None
    unstarted = {}
    port = getattr(args, "appium_port", 4723)
    scoped = bool(getattr(args, 'device_profile', None) or getattr(args, 'task_config', None)
                  or getattr(args, 'guest_read_preflight', False) or getattr(args, 'guest_read_config', None))
    protected = scoped or device_factory is AndroidDevice
    try:
        if scoped and (port != 4723 or getattr(args, 'page_evidence', False) or retry is not None):
            raise ValueError('driver_scope_option_conflict')
        opts = {"appium_port": port} if port != 4723 else {}
        if required_by_parent and (not args.serial or any(c.isspace() for c in args.serial)):
            raise ValueError('复跑须显式重填 --serial')
        for field in ('serial', 'rules', 'report', 'issue', 'check_saved_item'):
            if retry is not None and str(getattr(args, field, None)) == 'REENTER_' + field.upper():
                raise ValueError('复跑参数尚未重填：--' + field.replace('_', '-'))
        narrow=getattr(args,'guest_read_config',None)
        qt_peer=getattr(args,'guest_qtscrcpy_peer',False)
        if qt_peer and not (narrow and getattr(args,'guest_read_preflight',False)):
            raise ValueError('guest_qt_preflight_scope_required')
        if narrow and not getattr(args,'guest_read_preflight',False):
            raise ValueError('guest_read_config_preflight_only')
        if getattr(args,'driver_route','B') == 'A':
            raise ValueError('driver_route_a_not_admitted: official UiAutomator2 8.7.3 requests global '
                             'policy changes on API >=28; no device queried or session created')
        if getattr(args,'guest_read_preflight',False):
            if (args.serial or getattr(args,'check_saved_item',None) or
                    (bool(args.device_profile or args.task_config) if narrow else
                     not (args.device_profile and args.task_config))):
                raise ValueError('driver_explicit_scope_required')
            from .driver_entry import load_scope
            from .mac_guest_preflight import read_preflight
            try:
                if narrow:
                    from .reader_config import load
                    profile,limits=load(narrow,package)
                else:
                    profile,limits=load_scope(package,args.device_profile,args.task_config)
                    if 'operation_scope' in profile:
                        raise ValueError('driver_once_guest_scope')
                from .reader_config import verify_original_resource
                grant=verify_original_resource(package,profile,qt=qt_peer)
                facts=read_preflight(profile,limits,qt_release=qt_peer,grant=grant)
            except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
                raise ValueError('guest_preflight_io_unverified') from exc
            result['guest_read_preflight']={'packages':facts,'session_created':False}
            raise ValueError('guest_read_preflight_only: no session created')
        if getattr(args, 'device_profile', None) or getattr(args, 'task_config', None):
            if not args.device_profile or not args.task_config or args.serial or getattr(args,'check_saved_item',None):
                raise ValueError('driver_explicit_scope_required')
            if issue is not None and issue['kind'] != 'business_assertion':
                raise ValueError('driver_fault_evidence_unavailable')
            from .driver_entry import ScopedLegacyDevice
            # This public embedded host has a station module but no custodian.
            # Fail before consulting real operator state; a provisioned host
            # still traverses all original resource and exclusive lease gates.
            if '_workbench_station_v1' in sys.builtin_module_names:
                from .station_deployment import _builtin, _NAME
                from .first_site import enabled
                if enabled():
                    if args.command!='run' or _builtin(_NAME).custodian_linked() is not False:
                        raise ValueError('local_first_mode_conflict')
                elif _builtin(_NAME).custodian_linked() is not True:
                    raise ValueError('station_custodian_not_linked')
            def device_factory(package, serial=None):
                device = ScopedLegacyDevice(package,args.device_profile,args.task_config,
                                            root.with_name(root.name+'-driver-private'))
                if '_workbench_station_v1' in sys.builtin_module_names and enabled() and not device.initial_only:
                    raise ValueError('local_first_scope')
                device.validate_rules(rules)
                device.validate_start(args,rules)
                device.profile['_invocation']=dict(command=args.command,repeats=args.repeats,
                    issue=fingerprint(issue),rules=fingerprint(rules),limits=dict(device.limits),
                    exploration=[args.max_pages,args.max_depth,args.max_actions] if args.command=='run' else None)
                return device
        if device_factory is AndroidDevice:
            raise ValueError('driver_lifecycle_unverified: no session created')
        context = device_factory(package, serial=None if scoped else selected, **opts)
        with context as device:
            entered = True
            result["environment"] = dict(device.metadata)
            if getattr(device,'observed_home',False) is True:
                result['observed_trace'] = device.observer.trace.report
            capture = Evidence(root, device, bound_only=getattr(args, "page_evidence", False))
            result["evidence_notes"] = capture.notes
            if getattr(device,'initial_only',False) is True:
                from .observed_trace import initial_inventory
                device._check_once()
                observation=initial_inventory(device.observer)
                result['initial_observation']=observation
                result['exploration']['pages']=[dict(id=observation['event']['page'],
                    title='首次观察（非首页判定）',path=[])]
                result['exploration']['limits']=dict(max_pages=1,max_depth=0,max_actions=0)
                result['evidence_notes'].append('仅目标包平铺投影；控件值仅保留摘要，未截图。')
            elif args.command == "run":
                if getattr(args, "page_evidence", False):
                    from .page_evidence import PageEvidence
                    pages = PageEvidence(root, device, package)
                    result["page_evidence"] = pages.rows
                    result["navigation_dispatches"] = []
                progress = {}
                if 'observed_trace' in result:
                    progress['checkpoint'] = lambda partial: result.update(exploration=partial)
                result["exploration"] = explore(device, package, max_pages=args.max_pages,
                                                max_depth=args.max_depth, max_actions=args.max_actions,
                                                evidence=capture, page_event=pages,
                                                dispatches=result.get("navigation_dispatches"),
                                                partial=result["exploration"], unstarted=unstarted, **progress)
                unstarted.clear()
                if args.check_saved_item:
                    from .probes import library_probe
                    rule, reason = library_probe(result["exploration"], args.check_saved_item)
                    if rule:
                        generated.append(rule)
                        rules.append(rule)
                        result["rule_hashes"][rule["id"]] = fingerprint(rule)
                        result['rule_classifications'][rule['id']] = dict(
                            rule_hash=fingerprint(rule), kind=rule_kind(rule, package), source='validated_rule_definition/1')
                    else:
                        result["validation"]["coverage"].append({
                            "rule_id":"auto.library-persistence", "name":"收藏后重启仍可见",
                            "status":"blocked", "attempts":[{"attempt":1, "status":"blocked",
                                                            "steps":[], "actual":reason}]})
            elif issue["kind"] != "business_assertion":
                from .explore import replay_fault
                result["replay_steps"] = []
                result["exploration"] = replay_fault(device, package, issue, repeats=args.repeats,
                    evidence=capture, replay_steps=result["replay_steps"],
                    progress=lambda snapshot: result.update(exploration=snapshot))
            if rules and (issue is None or issue["kind"] == "business_assertion"):
                result['validation']['execution_started'] = True
                prior = {field: list(result['validation'][field]) for field in ('coverage', 'issues')}
                def retain(checked):
                    for field in ('coverage', 'issues'):
                        result['validation'][field] = prior[field] + list(checked[field])
                checked = run_rules(device, package, rules, repeats=args.repeats, evidence=capture, progress=retain)
                retain(checked)
    except (Exception, KeyboardInterrupt) as error:
        if unstarted:
            result["exploration"]["coverage"].extend(unstarted.values())
        if not entered:
            result["startup_failure_stage"] = "device_context_entry"
        if not entered and not protected:
            if isinstance(error, ConnectRefusedBeforeSend):
                result.update(session_creation="not_sent", connection_failure_stage="tcp_connect")
            result["retry_input_rule_hashes"] = handwritten
            result["retry_input_order"] = order
            result["retry_requires_serial"] = explicit
            if getattr(context, "session_creation", None) == "unknown":
                result["session_creation"] = "unknown"
                result["evidence_notes"].append("会话创建结果未知，原会话待核实；未生成复跑命令")
            elif port == 4723 and not getattr(args, "page_evidence", False):
                result["retry_recipe"] = recipe
                result["retry_recipe_digest"] = fingerprint(recipe)
        interrupted = any(a.get('interrupted') for r in result['validation']['coverage']
                          for a in r.get('attempts', []))
        if interrupted:
            result['errors'].append('KeyboardInterrupt')
        if not interrupted or not isinstance(error, KeyboardInterrupt):
            message = str(error) or type(error).__name__
            if not entered and not protected:
                if isinstance(error, FileNotFoundError) and error.filename == 'adb':
                    message = 'adb executable not found'
                elif isinstance(error, DeviceSelectionError):
                    message = '设备选择阶段: ' + error.reason
                else:
                    private = [getattr(args, f[2:].replace('-', '_'), None) for f in recipe['reenter']]
                    private.extend((args.serial, env_serial))
                    if any(v and str(v) in message for v in private):
                        message = type(error).__name__ + ': device initialization failed (private details omitted)'
            result["errors"].append(message)
        if getattr(error,'driver_provider_release',None):
            # Reservation release is independent of local lease quarantine.
            result['provider_release'] = error.driver_provider_release
            result['cleanup_status'] = dict(clean=False,quarantined=True)
        if getattr(error,'driver_cleanup_errors',None):
            result['cleanup_errors'] = error.driver_cleanup_errors
        if getattr(error,'driver_cleanup_status',None):
            result['cleanup_status'] = error.driver_cleanup_status
    # A context exit may itself raise after reconciliation. Keep the actual
    # verdict even then; never overwrite an exception's quarantine decision.
    if 'observed_trace' in result:
        trace=result['observed_trace']
        for action in reversed(trace.get('action_errors',())):
            reason=action['reason']
            if reason not in result['errors']:
                result['errors'].insert(0,reason)
        for detail in trace.get('accounting_errors',()):
            if detail not in result.setdefault('cleanup_errors',[]):
                result['cleanup_errors'].append(detail)
        status_receipt = getattr(device, 'state', {}).get('cleanup_status')
        if status_receipt:
            result['cleanup_status'] = {**status_receipt, **result.get('cleanup_status', {})}
    if entered and getattr(device,'initial_only',False) is True:
        result['cleanup_status']={**(device.state.get('cleanup_status') or {}),
                                  **result.get('cleanup_status',{})}
    cleanup = getattr(context, "cleanup_result", None)
    if cleanup:
        result["session_cleanup"] = cleanup
        if cleanup != "delete_acknowledged" and cleanup not in result["errors"]:
            result["errors"].append(cleanup)
    if (any(a.get('interrupted') for r in result['validation']['coverage'] for a in r.get('attempts', []))
            and 'KeyboardInterrupt' not in result['errors']):
        result['errors'].append('KeyboardInterrupt')
    result["issues"] = result["exploration"]["issues"] + result["validation"]["issues"]
    result["finished_at"] = now()
    result["exit_code"] = status(result)
    write_report(root, result, html_report=getattr(args, "html_report", False), rule_definitions=rules,
                 **({"live_frames": pages.frames} if pages and getattr(args, "html_report", False) else {}))
    suggestions = result["exploration"].get("suggested_rules", [])
    if suggestions:
        (root / "suggested-rules.json").write_text(
            json.dumps({"rules": suggestions}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if generated:
        (root / "generated-checks.json").write_text(
            json.dumps({"rules": generated}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result["exit_code"], root


def main(argv=None):
    try:
        args = parser().parse_args(argv)
        if args.command == "report":
            from .business_html import render
            folder = args.archive.parent
            data = json.loads(args.archive.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or data.get('mode') not in ('run', 'retest'):
                raise ValueError('expected a run or retest report')
            html = render(data, run_root=folder)
            with (folder / "report.html").open("x", encoding="utf-8") as out:
                out.write(html)
            print(folder / "report.html")
            return 0
        if args.command=='inspect-quarantine':
            from .reader_config import load,PACKAGE
            from .device_lease import DeviceLease,LeaseBlocked
            from .lease_recovery import inspect_quarantine
            try:
                profile,_=load(args.guest_read_config,PACKAGE)
                grant=None
                if '_workbench_station_v1' in sys.builtin_module_names:
                    from .reader_config import verify_original_resource
                    if not args.attended_launcher_component:
                        raise LeaseBlocked('station_command_scope')
                    grant=verify_original_resource(PACKAGE,profile,component=True,qt=True)
                reason=inspect_quarantine(DeviceLease(profile['serial']),
                                          component_grant=grant,
                                          nomination=profile['serial'] if args.attended_resource_nomination else None,
                                          helper_serial=profile['serial'] if args.attended_helper_signals else None,
                                          observe_process=args.observe_automation_process,
                                          read_installed_identity=args.read_installed_identity,
                                          component_serial=profile['serial'] if args.attended_launcher_component else None,
                                          selection_serial=profile['serial'] if args.observe_selected_transport else None,
                                          attended_serial=profile['serial'] if args.attended_installed_identity else None)
                if args.attended_launcher_component:
                    from .component_journal import ComponentDecision
                    if not isinstance(reason,ComponentDecision):raise ValueError('component_decision_missing')
                    # Separate private result stream. No positive opening
                    # is printed until the journal decision has succeeded.
                    try:
                        # Drain prior buffered I/O before releasing anything.
                        # One unbuffered fd write of the very bytes interpreted
                        # by the journal: no text codec, BOM, or later flush.
                        sys.stdout.flush()
                        data=reason.receipt
                        if _write_receipt_bytes(sys.stdout.fileno(),data)!=len(data):
                            raise OSError('short binary receipt')
                    except (OSError,ValueError,KeyboardInterrupt):
                        phase=reason.outcome['send_phase']
                        if phase=='confirmed':phase='committed_unconfirmed'
                        print('quarantine_retained: component_receipt_delivery_unknown; send_phase='+phase,file=sys.stderr)
                        return 2
                    reason=reason.outcome.get('reason','launcher_component_observed')
                summary='；部分观察：包名、入口、版本已获取；桌面标签未获取' if reason=='identity_partial_launcher_label_unavailable' else ''
                print('quarantine_retained: '+reason+summary,file=sys.stderr)
            except LeaseBlocked as exc:print(str(exc),file=sys.stderr)
            except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
                print('lease_recovery_input_unavailable',file=sys.stderr)
            return 2
        if args.command=='init-guest-read':
            from .reader_config import initialize
            try:
                initialize(args.serial_file,args.sdk,args.output)
            except (ValueError,OSError) as exc:
                print('guest_read_config_exists' if isinstance(exc,FileExistsError)
                      else 'guest_read_config_init_failed',file=sys.stderr)
                return 2
            print('guest_read_config_created: no connection or session')
            return 0
        if args.command == "compare":
            from .compare import execute_compare
            code, folder = execute_compare(args)
        else:
            code, folder = execute(args)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"配置或结果写入失败：{exc}", file=sys.stderr)
        return 2
    print(f"报告目录 {folder.resolve()}  退出码 {code}")
    return code
