"""Run functional exploration or recheck one finding from a previous run."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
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
    root.mkdir(mode=0o700 if getattr(args, "page_evidence", False) else 0o777,
               parents=True, exist_ok=False)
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
    try:
        opts = {"appium_port": port} if port != 4723 else {}
        if required_by_parent and (not args.serial or any(c.isspace() for c in args.serial)):
            raise ValueError('复跑须显式重填 --serial')
        for field in ('serial', 'rules', 'report', 'issue', 'check_saved_item'):
            if retry is not None and str(getattr(args, field, None)) == 'REENTER_' + field.upper():
                raise ValueError('复跑参数尚未重填：--' + field.replace('_', '-'))
        context = device_factory(package, serial=selected, **opts)
        with context as device:
            entered = True
            result["environment"] = dict(device.metadata)
            capture = Evidence(root, device, bound_only=getattr(args, "page_evidence", False))
            result["evidence_notes"] = capture.notes
            if args.command == "run":
                if getattr(args, "page_evidence", False):
                    from .page_evidence import PageEvidence
                    pages = PageEvidence(root, device, package)
                    result["page_evidence"] = pages.rows
                    result["navigation_dispatches"] = []
                result["exploration"] = explore(device, package, max_pages=args.max_pages,
                                                max_depth=args.max_depth, max_actions=args.max_actions,
                                                evidence=capture, page_event=pages,
                                                dispatches=result.get("navigation_dispatches"),
                                                partial=result["exploration"], unstarted=unstarted)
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
            if not entered:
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
