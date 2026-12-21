"""Run functional exploration or recheck one finding from a previous run."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from uuid import uuid4
import xml.etree.ElementTree as ET

from .android import AndroidDevice
from .explore import explore
from .rules import load_rules, run_rules


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fingerprint(rule):
    encoded = json.dumps(rule, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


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
    run = commands.add_parser("run", help="探索已安装应用，可附加业务规则")
    run.add_argument("--package", required=True)
    run.add_argument("--check-saved-item", metavar="TITLE",
                     help="根据探索到的详情、收藏和书架入口，自动组装并执行持久化业务检查")
    run.add_argument("--max-pages", type=bounds(1, 500))
    run.add_argument("--max-depth", type=bounds(0, 20))
    run.add_argument("--max-actions", type=bounds(0, 10000))
    run.add_argument("--strategy", choices=("legacy", "dfs-v1"))
    run.add_argument("--max-seconds", type=float)
    run.add_argument("--task-config", type=Path)
    run.add_argument("--ui-fixture", type=Path, help="S1 synthetic offline fixture; never opens Android")
    replay = commands.add_parser("retest", help="复测上一次报告中的一个问题")
    replay.add_argument("--report", type=Path, required=True)
    replay.add_argument("--issue", required=True)
    compare = commands.add_parser("compare", help="离线对照旧报告与一次单问题复测")
    compare.add_argument("--baseline", type=Path, required=True)
    compare.add_argument("--current", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True, help="独立的空输出目录")
    rebuild = commands.add_parser("rebuild-ui", help="从 S1 journal 离线重建，不访问设备")
    rebuild.add_argument("--journal", type=Path, required=True)
    rebuild.add_argument("--output", type=Path, required=True)
    for cmd in (run, replay):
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
    def __init__(self, directory, device):
        self.directory = directory
        self.device = device
        self.notes = []
        self.count = 0

    def __call__(self, label, xml=None):
        self.count += 1
        prefix = f"{self.count:03}-" + re.sub(r"[^A-Za-z0-9_-]", "-", label)[:70]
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
    if args.command == "run":
        if args.strategy == "dfs-v1" or args.task_config or args.max_seconds is not None or args.ui_fixture:
            from .ui_run import execute_ui
            return execute_ui(args)
        for key, default in (("max_pages", 12), ("max_depth", 3), ("max_actions", 40)):
            if getattr(args, key) is None:
                setattr(args, key, default)
        if args.max_actions > 2000:
            raise ValueError("legacy max_actions exceeds 2000")
    from .report import write_report
    rules = load_rules(args.rules) if args.rules else []
    generated = []
    old = issue = None
    if args.command == "retest":
        old, issue, rules = replay_input(args, rules)
        package = old.get("package")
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
    root.mkdir(parents=True, exist_ok=False)
    result = dict(schema=1, started_at=now(), package=package, environment={}, mode=args.command,
                  exploration=dict(pages=[], coverage=[], issues=[]), validation=dict(coverage=[], issues=[]),
                  issues=[], errors=[], evidence_notes=[], rule_hashes={r["id"]:fingerprint(r) for r in rules})
    if old is not None:
        result["baseline"] = {"issue": args.issue, "started_at": old.get("started_at"),
                              "version": old.get("environment", {}).get("version")}
    try:
        if device_factory is AndroidDevice:
            raise ValueError("driver_lifecycle_unverified: no session created")
        with device_factory(package, serial=args.serial) as device:
            result["environment"] = dict(device.metadata)
            capture = Evidence(root, device)
            result["evidence_notes"] = capture.notes
            if args.command == "run":
                result["exploration"] = explore(device, package, max_pages=args.max_pages,
                                                max_depth=args.max_depth, max_actions=args.max_actions,
                                                evidence=capture)
                if args.check_saved_item:
                    from .probes import library_probe
                    rule, reason = library_probe(result["exploration"], args.check_saved_item)
                    if rule:
                        generated.append(rule)
                        rules.append(rule)
                        result["rule_hashes"][rule["id"]] = fingerprint(rule)
                    else:
                        result["validation"]["coverage"].append({
                            "rule_id":"auto.library-persistence", "name":"收藏后重启仍可见",
                            "status":"blocked", "attempts":[{"attempt":1, "status":"blocked",
                                                            "steps":[], "actual":reason}]})
            elif issue["kind"] != "business_assertion":
                from .explore import replay_fault
                result["exploration"] = replay_fault(device, package, issue, repeats=args.repeats, evidence=capture)
            if rules and (issue is None or issue["kind"] == "business_assertion"):
                checked = run_rules(device, package, rules, repeats=args.repeats, evidence=capture)
                for field in ("coverage", "issues"):
                    result["validation"][field].extend(checked[field])
    except (Exception, KeyboardInterrupt) as error:
        result["errors"].append(str(error) or type(error).__name__)
    result["issues"] = result["exploration"]["issues"] + result["validation"]["issues"]
    result["finished_at"] = now()
    result["exit_code"] = status(result)
    write_report(root, result)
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
        if args.command == "compare":
            from .compare import execute_compare
            code, folder = execute_compare(args)
        elif args.command == "rebuild-ui":
            from .ui_journal import rebuild, atomic
            from .ui_run import check_output
            check_output(args.output)
            data = rebuild(args.journal)
            args.output.mkdir(parents=True, exist_ok=False)
            atomic(args.output / "ui-run.json", data)
            code, folder = data["exit_code"], args.output
        else:
            code, folder = execute(args)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"配置或结果写入失败：{exc}", file=sys.stderr)
        return 2
    print(f"报告目录 {folder.resolve()}  退出码 {code}")
    return code
