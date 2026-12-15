"""Read a pinned B-01 task locally. Only structural diagnostics leave the importer."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
from xml.etree.ElementTree import ParseError

from workbench.blind.common import sha
from workbench.blind.engine import cases_from, feature_rows
from workbench.blind.screen import interpret

_CONTRACT = json.loads(Path(__file__).with_name("contract.json").read_bytes())
_BASE = _CONTRACT["baseline"]
_CATEGORIES = {
    "风险操作或涉及数据变更": "unsafe",
    "上层控件有风险": "unsafe",
    "用途不明，未证实为只读导航": "unknown",
    "容器含多个控件，独立判断子项": "unknown",
    "控件定位不唯一": "unknown",
    "需输入或可能修改选项": "inputs_or_mutations",
    "深度达到上限": "depth_limit",
    "未观察到可验证的状态变化": "no_observable_change",
}
_HINTS = {
    "unsafe": "旧规则判定有数据变更风险，不能凭导航外观放行",
    "unknown": "控件用途或目标不唯一，不能凭图标或容器类型判定",
    "inputs_or_mutations": "仅可尝试临时搜索和本次测试分身专属选项",
    "depth_limit": "旧深度上限截断，须从同一来源重新定位",
    "no_observable_change": "点击后来源状态未变化，动作回执不能证明业务成功",
}


class InvalidBaseline(ValueError):
    """Safe to present without a private path, selector, or screenshot."""


def _check(value, message):
    if not value:
        raise InvalidBaseline(message)


def _file(path):
    _check(not path.is_symlink() and path.is_file(), "缺少原件或原件类型错误")
    return path


def _records(folder):
    data = {}
    for name, digest in _BASE["sha256"].items():
        path = _file(folder / name)
        if name.endswith(".json"):
            raw = path.read_bytes()
            _check(sha(raw) == digest, "冻结 JSON 摘要不一致")
            data[name] = json.loads(raw)
        else:
            with path.open("rb") as f:
                _check(hashlib.file_digest(f, "sha256").hexdigest() == digest,
                       "冻结导出摘要不一致")
    task = json.loads(_file(folder / "task.json").read_bytes())
    _check(task["commit"] == _BASE["commit"] and task["manifest"]["build"] == _BASE["build"]
           and task["status"] == "completed" and task["cleanup"] == "confirmed"
           and task["exit_code"] == 0 and task["artifacts"] == _BASE["sha256"],
           "任务版本、完成状态或摘要清单不一致")
    run, plan, cases = (data[name] for name in ("run.json", "frozen.json", "cases.json"))
    _check(task["target"] == plan["target"] == cases["target"]
           and _CONTRACT["target"].items() <= task["target"].items()
           and run["plan_sha256"] == cases["frozen_sha256"] == _BASE["sha256"]["frozen.json"]
           and plan["cases"] == cases["cases"] == cases_from(feature_rows(run)),
           "目标或冻结用例与原始记录不一致")
    sessions = run["sessions"]
    _check(len(sessions) == len({s["alias"] for s in sessions}) == 2
           and all(s["alias"] and s["cleanup"] == "confirmed" for s in sessions),
           "探索和复测会话不独立或清理未确认")
    return run, cases["results"]


def _frames(folder, run):
    names = ["frame-%04d" % i for i in range(1, _BASE["pairs"] + 1)]
    _check([f["name"] for f in run["frames"]] == names and
           {p.name for p in folder.iterdir() if p.suffix in (".png", ".xml")} ==
           {name + ext for name in names for ext in (".png", ".xml")},
           "原始帧数量或编号不匹配")
    frames = {}
    for f in run["frames"]:
        name = f["name"]
        xml = _file(folder / (name + ".xml")).read_bytes()
        png = _file(folder / (name + ".png")).read_bytes()
        _check(sha(xml) == f["xml"] and sha(png) == f["png"] and
               png.startswith(b"\x89PNG\r\n\x1a\n") and b"IEND" in png[-16:],
               "原始 XML 或 PNG 摘要、格式不匹配")
        view = interpret(xml.decode("utf-8"), _CONTRACT["target"]["package"], f["front"])
        _check((view.page, view.state) == (f["page"], f["state"]),
               "原始 XML 与页面或状态不匹配")
        frames[name] = view
    seen = set()
    for e in run["events"]:
        before, after = e["before"], e["after"]
        _check(before < after and frames[before].state == e["source"] and
               frames[after].state == e["target"], "事件前后帧不匹配")
        seen.update((before, after))
    _check(seen == set(names), "存在不属于操作轨迹的帧")
    return frames


def _check_row(row, frames, events, results):
    fid, proof, entry = row["id"], row["proof"], row["entry"]
    view = frames[proof[0]]
    _check(re.fullmatch(r"F[0-9]{4}", fid) and row["from"] == view.state and
           entry in view.choices and row["path"][-1]["entry"] == entry and
           row["depth"] == len(row["path"]), "入口定位与来源证据不匹配")
    if row["status"] in ("observed", "unchanged"):
        matching = [e for e in events if e["stage"] == "探索" and e["kind"] == "tap"
                    and [e["before"], e["after"]] == proof and e["label"] == entry["label"]]
        _check(len(matching) == 1 and not matching[0].get("error") and
               matching[0]["target"] == row["to"] and
               (row["from"] == row["to"]) == (row["status"] == "unchanged"),
               "已执行入口缺少匹配动作或断言")
    else:
        _check(row["status"] == "skipped" and len(proof) == 1, "跳过入口状态异常")
    if fid in _BASE["verified"]:
        replay = row["replay"]
        actions = [e for e in events if e["stage"] == "C" + fid[1:]]
        _check(row["status"] == "observed" and replay == results[fid] and
               replay["status"] == "passed" and replay["actual"] == replay["expected"] == row["to"]
               and len(actions) == 1 + row["depth"] and actions[0]["kind"] == "launch"
               and all(not e.get("error") and not e.get("barrier") for e in actions)
               and replay["proof"] == [k for e in actions for k in (e["before"], e["after"])]
               and all((e["source"], e["target"], e["kind"]) ==
                       (s["source"], s["target"], s["entry"]["kind"])
                       for e, s in zip(actions[1:], row["path"])),
               "复测证据或断言不匹配")
    else:
        _check("replay" not in row and results[fid]["status"] == "uncovered"
               and row["reason"] in _CATEGORIES, "未验证入口原因不明确")


def uncovered(rows):
    """Emit only fixed labels, numeric depth, synthetic IDs and structural flags."""
    counts = Counter(r["entry"]["key"] for r in rows)
    findings = []
    for row in rows:
        if row["id"] in _BASE["verified"]:
            continue
        category = _CATEGORIES[row["reason"]]
        entry = row["entry"]
        selector = entry["selector"]
        attrs = selector["attrs"]
        shape = {key: bool(attrs.get(key)) for key in ("text", "content-desc", "resource-id")}
        shape["child_label"] = bool(selector.get("child"))
        shape["source_count"] = counts[entry["key"]]
        hints = [_HINTS[category]]
        if shape["source_count"] > 1:
            hints.append("同一控件键出现在不同状态，不能只用控件键归并")
        if not any(shape[k] for k in ("text", "content-desc", "child_label")):
            hints.append("无可读标签，不能按位置猜测动作")
        findings.append(dict(id=row["id"], depth=row["depth"], category=category,
                             shape=shape, counterexamples=hints))
    return findings


def load(folder: Path) -> list[dict]:
    """Return raw local tap rows only after checking the complete frozen task."""
    try:
        folder = Path(folder)
        run, results = _records(folder)
        frames = _frames(folder, run)
        rows = feature_rows(run)
        _check(len(rows) == len({r["id"] for r in rows}) ==
               len({(r["from"], r["entry"]["key"]) for r in rows}) == _BASE["tap"]
               and {r["id"] for r in rows} == set(results)
               and sum(r["status"] in ("observed", "unchanged") for r in rows) == _BASE["executed"],
               "点击入口分母、唯一性或已执行数不一致")
        for row in rows:
            _check_row(row, frames, run["events"], results)
        gaps = uncovered(rows)
        expected = _BASE["unverified"]
        counts = Counter(item["category"] for item in gaps)
        _check(len(gaps) == expected["total"] and
               all(counts[k] == expected[k] for k in ("unsafe", "unknown", "inputs_or_mutations",
                                                        "depth_limit", "blocked")) and
               [g["id"] for g in gaps if g["category"] == "no_observable_change"] ==
               expected["no_observable_change"], "未验证入口分类或数量不一致")
        return rows
    except InvalidBaseline:
        raise
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, ParseError):
        raise InvalidBaseline("冻结原件缺失、不可读或结构异常") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description="只读校验 B-01 原件并导出脱敏的未验证入口")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path, help="任务目录以外的新文件，默认标准输出")
    args = parser.parse_args(argv)
    try:
        rows = load(args.folder)
        findings = uncovered(rows)
        data = dict(scope="B-01 历史基线", pairs=_BASE["pairs"], known=len(rows),
                    executed=_BASE["executed"], verified=len(_BASE["verified"]),
                    counts=dict(Counter(g["category"] for g in findings)), uncovered=findings)
        payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            _check(not args.output.resolve().is_relative_to(args.folder.resolve()),
                   "禁止写入冻结任务目录")
            with args.output.open("x", encoding="utf-8") as out:
                out.write(payload)
        else:
            sys.stdout.write(payload)
        return 0
    except InvalidBaseline as exc:
        print(str(exc), file=sys.stderr)
    except (OSError, RuntimeError):
        print("无法创建新输出文件，请检查路径及是否已存在", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
