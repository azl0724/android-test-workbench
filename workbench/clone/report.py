"""Local Clone App exports. All three views are derived from the same validated cases."""
from __future__ import annotations

from collections import Counter
from hashlib import file_digest
from html import escape
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo


CONTRACT = json.loads(Path(__file__).with_name("contract.json").read_bytes())
SCHEMA = CONTRACT["cases_schema"]
BASE = CONTRACT["baseline"]
HEADER = CONTRACT["outputs"]["features.xlsx"]
CHAIN = {f"L{i:02d}" for i in range(1, len(CONTRACT["chain"]) + 1)}
STATUS = {"verified": "已验证", "failed": "明确失败", "blocked": "受阻"}
PHASES = (("first", "首轮"), ("replay", "独立复测"))


def _require(ok, msg):
    if not ok:
        raise ValueError(msg)


def _validate(value, schema, path):
    """The closed subset of JSON Schema used by clone-v1. Reject unrecognized shapes."""
    if "const" in schema:
        _require(value == schema["const"], path)
    elif "enum" in schema:
        _require(value in schema["enum"], path)
    elif "anyOf" in schema:  # observation or null
        _validate(value, schema["anyOf"][int(value is None)], path)
    else:
        kind = schema["type"]
        types = {"object": dict, "array": list, "string": str, "boolean": bool,
                 "integer": int, "null": type(None)}
        _require(type(value) is types[kind], path)
        if kind == "object":
            _require(set(value) == set(schema["required"]), path + " 字段不一致")
            for key, child in schema["properties"].items():
                _validate(value[key], child, f"{path}.{key}")
        elif kind == "array":
            _require(len(value) >= schema.get("minItems", 0), path)
            for index, item in enumerate(value):
                _validate(item, schema["items"], f"{path}[{index}]")
        elif kind == "string":
            _require(len(value.strip()) >= schema.get("minLength", 0), path)
            if "pattern" in schema:
                _require(re.fullmatch(schema["pattern"], value), path)
            _require(not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", value), path)
        elif kind == "integer":
            _require(value >= schema["minimum"], path)


def _observations(case):
    return [case[k] for k, _ in PHASES if case[k] is not None]


def coverage(cases: list[dict]) -> dict:
    _validate(cases, SCHEMA["properties"]["cases"], "cases")
    seen = set()
    sessions, frames = {}, {}
    for c in cases:
        key, first, replay = c["id"], c["first"], c["replay"]
        _require(key not in seen, f"{key} ID 重复")
        seen.add(key)
        _require(not key.startswith("L") or key in CHAIN, f"{key} 未定义链路")
        if replay:
            _require(first and first["session"].strip() != replay["session"].strip(),
                     f"{key} 缺少独立会话")
        observations = _observations(c)
        passed = len(observations) == 2 and all(o["passed"] for o in observations)
        if c["status"] == "verified":
            _require(c["runnable"] and passed, f"{key} 通过证据不足")
        else:
            _require(not passed, f"{key} 两轮通过与用例结论矛盾")
            _require(c["reason"].strip(), f"{key} 缺少原因")
            if c["status"] == "failed":
                _require(any(not o["passed"] for o in observations), f"{key} 缺少失败断言")
        for phase, label in PHASES:
            obs = c[phase]
            if not obs:
                continue
            alias = obs["session"]
            _require(not re.search(r"[\s\ufeff]", alias), f"{key} 会话别名含空白符")
            _require(sessions.setdefault(phase, alias) == alias, f"{key} {label}混入多个会话")
            _require(obs["before"]["name"] != obs["after"]["name"], f"{key} 重用前后帧")
            for proof in (obs["before"], obs["after"]):
                _require(re.fullmatch(r"[A-Za-z0-9_-]+", proof["name"]), f"{key} 帧名无效")
                # Adjacent actions may share a frame only inside its original session.
                binding = (alias, proof["xml"], proof["png"])
                _require(frames.setdefault(proof["name"], binding) == binding,
                         f"{key} 证据帧跨会话复用或摘要冲突")
                for ext in ("png", "xml"):
                    _require(re.fullmatch("[0-9a-f]{64}", proof[ext]), f"{key} 摘要无效")

    entries = [c for c in cases if c["id"][0] in "FN"]
    old = [c for c in entries if c["id"][0] == "F"]
    _require(len(old) <= BASE["tap"], "冻结入口数量超限")
    counts = Counter(c["status"] for c in entries)
    return dict(known=len(entries), executed=sum(bool(c["first"]) for c in entries),
                verified=counts["verified"], failed=counts["failed"], blocked=counts["blocked"],
                baseline_known=len(old), baseline_executed=sum(bool(c["first"]) for c in old),
                baseline_verified=sum(c["status"] == "verified" for c in old))


def _check_files(folder, cases):
    checked = {}
    for case in cases:
        for obs in _observations(case):
            for proof in (obs["before"], obs["after"]):
                for ext in ("png", "xml"):
                    path = folder / (proof["name"] + "." + ext)
                    if path not in checked:
                        _require(path.is_file() and not path.is_symlink() and path.stat().st_size,
                                 f"{case['id']} 缺少证据 {path.name}")
                        with path.open("rb") as src:
                            checked[path] = file_digest(src, "sha256").hexdigest()
                    _require(checked[path] == proof[ext], f"{case['id']} 证据摘要不符 {path.name}")


def _result(obs):
    if obs is None:
        return "无记录"
    return "通过" if obs["passed"] else "未通过"


def _row(c):
    evidence = []
    assertions = ["预期　" + c["expected"]]
    for key, label in PHASES:
        obs = c[key]
        assertions.append(label + "　" + _result(obs) + (" · " + obs["actual"] if obs else ""))
        if obs:
            for when, time_label in (("before", "前"), ("after", "后")):
                name = obs[when]["name"]
                evidence.append(f"{label}{time_label}　{name}.png / {name}.xml")
    return [c["id"], c["module"], c["label"], c["steps"][-1], c["precondition"],
            "\n".join(f"{i}. {s}" for i, s in enumerate(c["steps"], 1)),
            "\n".join(assertions), "\n".join(evidence) or "无记录", STATUS[c["status"]],
            _result(c["replay"]), c["reason"]]


_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_WIDTHS = (23, 19, 30, 22, 34, 46, 51, 66, 15, 15, 38)


def _styles():
    colors = ["20344D", "FFFFFF", "086549", "A62928", "865205", "005F86"]
    fills = ["17364F", "E1F5EC", "FCEAE7", "FFF1D5", "F0F6FA"]
    fonts = "".join(f'<font>{"<b/>" if i else ""}<sz val="11"/><color rgb="FF{color}"/>'
                    f'<name val="Calibri"/></font>' for i, color in enumerate(colors))
    patterns = "".join(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{color}"/>'
                       '<bgColor indexed="64"/></patternFill></fill>' for color in fills)
    formats = "".join(f'<xf numFmtId="0" fontId="{font}" fillId="{fill}" borderId="0" xfId="0" '
                      'applyFont="1" applyFill="1" applyAlignment="1">'
                      '<alignment vertical="center" wrapText="1"/></xf>'
                      for font, fill in ((0, 0), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (0, 6)))
    return (f'<styleSheet xmlns="{_MAIN}"><fonts count="6">{fonts}</fonts><fills count="7">'
            '<fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
            f'{patterns}</fills><borders count="1"><border/></borders><cellStyleXfs count="1">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="7">{formats}</cellXfs><cellStyles count="1">'
            '<cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _relationships(*pairs):
    links = "".join(f'<Relationship Id="rId{i}" Type="{_REL}/{kind}" Target="{target}"'
                    + (' TargetMode="External"' if kind == "hyperlink" else "") + "/>"
                    for i, (kind, target) in enumerate(pairs, 1))
    return ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + links + "</Relationships>")


def _sheet_row(i, values):
    cells = []
    height = 1
    for j, value in enumerate(values):
        _require(len(value.encode("utf-16-le")) <= 65534, "单元格文本超长，拒绝截断")
        height = max(height, sum(1 + 2 * len(s) // _WIDTHS[j] for s in value.splitlines()))
        style = 6 if i % 2 else 0
        if i == 1:
            style = 1
        elif j == 8:
            style = {"已验证": 2, "明确失败": 3, "受阻": 4}[value]
        elif j in (0, 7):
            style = 5
        # Inline string cells cannot evaluate formulas, even when a label begins with '='.
        literal = re.sub(r"_(?=x[0-9a-fA-F]{4}_)", "_x005F_", escape(value))
        cells.append(f'<c r="{chr(65+j)}{i}" t="inlineStr" s="{style}">'
                     f'<is><t xml:space="preserve">{literal}</t></is></c>')
    points = 34 if i == 1 else min(405, height * 18 + 12)
    return f'<row r="{i}" ht="{points}" customHeight="1">{"".join(cells)}</row>'


def _xlsx(cases):
    return spreadsheet([_row(c) for c in cases], report_links=True)


def spreadsheet(records, *, report_links=False):
    """Build an 11-column feature sheet. Only full reports have evidence anchors."""
    _require(all(len(r) == len(HEADER) and re.fullmatch(r"[FNL][0-9a-f]+", r[0])
                 for r in records), "无效的表格行")
    columns = "".join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>'
                      for i, width in enumerate(_WIDTHS, 1))
    rows = _sheet_row(1, HEADER) + "".join(_sheet_row(i, r) for i, r in enumerate(records, 2))
    links = "".join(f'<hyperlink ref="H{i}" r:id="rId1" location="{r[0]}" tooltip="查看两轮证据"/>'
                    for i, r in enumerate(records, 2)) if report_links else ""
    worksheet = (f'<worksheet xmlns="{_MAIN}" xmlns:r="{_REL}"><sheetViews>'
                 '<sheetView workbookViewId="0" showGridLines="0"><pane xSplit="1" ySplit="1" '
                 'topLeftCell="B2" activePane="bottomRight" state="frozen"/></sheetView></sheetViews>'
                 f'<cols>{columns}</cols><sheetData>{rows}</sheetData><autoFilter ref="A1:K{len(records)+1}"/>'
                 + (f"<hyperlinks>{links}</hyperlinks>" if links else "") + "</worksheet>")
    types = "".join(f'<Override PartName="/xl/{name}.xml" ContentType="application/'
                    f'vnd.openxmlformats-officedocument.spreadsheetml.{kind}+xml"/>'
                    for name, kind in (("workbook", "sheet.main"), ("worksheets/sheet1", "worksheet"),
                                       ("styles", "styles")))
    files = {
        "[Content_Types].xml": ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                                f'<Default Extension="xml" ContentType="application/xml"/>{types}</Types>'),
        "_rels/.rels": _relationships(("officeDocument", "xl/workbook.xml")),
        "xl/_rels/workbook.xml.rels": _relationships(("worksheet", "worksheets/sheet1.xml"),
                                                     ("styles", "styles.xml")),
        "xl/workbook.xml": (f'<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>'
                            '<sheet name="功能需求表" sheetId="1" r:id="rId1"/></sheets></workbook>'),
        "xl/styles.xml": _styles(),
        "xl/worksheets/sheet1.xml": worksheet,
    }
    if links:
        files["xl/worksheets/_rels/sheet1.xml.rels"] = _relationships(("hyperlink", "report.html"))
    out = BytesIO()
    with ZipFile(out, "w") as archive:
        for name, data in files.items():
            info = ZipInfo(name)  # Fixed timestamp and uncompressed members for byte-level replay.
            info.create_system = 3
            archive.writestr(info, data)
    return out.getvalue()


_CSS = """
*{box-sizing:border-box}body{margin:0;color:#1b354b;background:#f3f6f8;font:15px/1.6 system-ui,sans-serif}
main,header>div{max-width:1120px;margin:auto;padding:24px}header{background:#16354e;color:white}
h1,h2,h3,p{margin:0 0 9px}h1{font-size:30px}h2{margin:32px 0 12px}h3{font-size:16px}
a{color:#006781;text-underline-offset:3px}header a,header small{color:#abede1}nav a{margin-right:20px}
article,aside{background:#fff;border:1px solid #d7e2e9;border-radius:9px;padding:18px;margin-bottom:10px}
article,aside,header{overflow-wrap:anywhere}article:target{outline:3px solid #20877c}
.metrics,.rounds{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(175px,100%),1fr));gap:12px}
.metrics div,.rounds div{padding:12px 15px;background:#edf5f6;border-radius:6px}
.metrics strong{display:block;font-size:1.6em;color:#143f53;font-variant-numeric:tabular-nums}
.rounds div{background:#f3f7fa}.rounds a{margin-right:9px}code{color:#365d75;font-size:13px}
.badge{padding:4px 9px;border-radius:4px;font-size:13px;margin-right:10px}
.verified{background:#e1f5ec;color:#086549}.failed{background:#fceae7;color:#a62928}
.blocked,.warn{background:#fff1d5;color:#79500b}.warn{padding:9px 12px;border-left:3px solid #c18824}
small,.note{color:#536b7b;font-size:14px}.note{margin-top:10px}summary{cursor:pointer;color:#006781}
ol{padding-left:24px}.reason{font-weight:600;color:#964128}footer{margin:24px 0}
@media print{body{background:white}article{break-inside:avoid}header,header a,header small{color:#16354e}}
"""


def _round(label, obs):
    if not obs:
        return f"<div><b>{label}</b>　无断言记录</div>"
    parts = [f"<div><b>{label} · {_result(obs)}</b><p>{escape(obs['actual'])}</p>"]
    for when, caption in (("before", "操作前"), ("after", "操作后")):
        frame = obs[when]["name"]
        links = "".join(f'<a href="{frame}.{ext}" title="{frame} · SHA-256 {obs[when][ext]}"'
                        f' download>{ext.upper()}</a>' for ext in ("png", "xml"))
        parts.append(f"<small>{caption}　</small>{links}<br>")
    return "".join(parts) + "</div>"


def _article(c):
    key, status = c["id"], c["status"]
    steps = "".join(f"<li>{escape(step)}</li>" for step in c["steps"])
    rounds = "".join(_round(label, c[phase]) for phase, label in PHASES)
    reason = f'<p class="reason">{escape(c["reason"])}</p>' if c["reason"] else ""
    if c["replay"] and c["first"]["passed"] != c["replay"]["passed"]:
        reason += '<p class="warn">两轮断言结论不同，请对照前后证据。</p>'
    eligibility = "允许复测" if c["runnable"] else "暂不可复测"
    return (f'<article id="{key}"><h3><span class="badge {status}">{STATUS[status]}</span>'
            f'<code>{key}</code>　{escape(c["module"])} / {escape(c["label"])}</h3>{reason}'
            f'<p>预期　{escape(c["expected"])}</p><div class="rounds">{rounds}</div>'
            f'<details class="note"><summary>前置条件与步骤 · {eligibility}</summary>'
            f'{escape(c["precondition"])}<ol>{steps}</ol></details></article>')


def _html(payload):
    cases, stats = payload["cases"], payload["coverage"]
    total, known = BASE["tap"], stats["known"]
    groups = {"chain": [], "pending": [], "prior": [], "new": []}
    for c in sorted(cases, key=lambda x: x["id"]):
        key = c["id"]
        group = {"L": "chain", "N": "new", "F": "prior" if key in BASE["verified"] else "pending"}
        groups[group[key[0]]].append(c)

    chain_ok = sum(c["status"] == "verified" for c in groups["chain"])
    metrics = [("链路已验证", f"{chain_ok}/{len(CHAIN)}"),
               ("入口已执行", f"{stats['executed']}/{known}" if known else "无记录")]
    metrics += [(f"入口{label}", stats[key]) for key, label in STATUS.items()]
    paired = not known and len(groups["chain"]) == len(CHAIN)
    if paired:
        metrics = [metrics[0]] + [(label + "通过", str(sum(
            bool(c[phase] and c[phase]["passed"]) for c in cases)) + "/11") for phase, label in PHASES]
    cards = "".join(f"<div>{label}<strong>{value}</strong></div>" for label, value in metrics)
    sections = [("chain", "业务链路", len(CHAIN)),
                ("pending", "原未验证入口", BASE["unverified"]["total"]),
                ("prior", "原复测通过入口", len(BASE["verified"])),
                ("new", "新增入口", None)]
    if paired:
        sections = sections[:1]
    nav = "".join(f'<a href="#{key}">{title}</a>' for key, title, _ in sections)
    baseline = (f'本轮原入口执行 {stats["baseline_executed"]}/{total}，已验证 {stats["baseline_verified"]}/{total}。'
                if stats["baseline_known"] == total else
                f'仅取得原入口 {stats["baseline_known"]}/{total} 项，缺少原始映射，无法判断覆盖是否提升。')
    if paired:
        baseline = '本报告只验证当前任务的 11 个业务步骤。入口覆盖另行统计，历史成绩不计入本轮。'
    page = [f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>Clone App · 功能验证报告</title><style>{_CSS}</style></head><body id="top">
<header><div><small>ANDROID　/　{escape(payload['target'])}</small>
<h1>Clone App 功能验证报告</h1><nav>{nav}</nav></div></header>
<main><aside><div class="metrics">{cards}</div>
<p class="note">历史 B-01 执行 {BASE['executed']}/{total}，独立复测通过 {len(BASE['verified'])}/{total}。{baseline}</p>
<p>本轮纳入 {known} 个已知入口，按来源状态、控件和动作去重。受阻入口保留在分母中。业务链路、滚动和返回单独处理。
执行计数要求首轮有证据，已验证要求两轮断言均通过。最终验收还须核对真机会话、清理和原始证据。</p>
<a href="features.xlsx" download>功能需求表</a>　<a href="cases.json" download>复测用例与摘要</a></aside>"""]
    for key, title, expected in sections:
        rows = groups[key]
        count = f"{len(rows)}/{expected}" if expected else str(len(rows))
        page.append(f'<h2 id="{key}">{title}　<small>已收录 {count}</small></h2>')
        if expected and len(rows) != expected:
            page.append('<p class="warn">记录不完整。缺少原件的项目无法逐项判定，未计为通过。</p>')
        elif not rows:
            page.append('<p class="note">未收录新增入口。</p>')
        page.extend(_article(c) for c in rows)
    page.append('<footer><a href="#top">返回顶部</a>　证据仅供本机核对。请保留任务目录中的配套文件。</footer></main></body></html>')
    return "\n".join(page).encode("utf-8")


def validate(payload: dict) -> None:
    """Check schema, ID uniqueness, assertion semantics and counts without filesystem I/O."""
    _validate(payload, SCHEMA, "cases.json")
    _require(payload["coverage"] == coverage(payload["cases"]), "覆盖统计不一致")


def _render(folder, payload):
    validate(payload)
    _check_files(folder, payload["cases"])
    data = json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    return {"cases.json": data.encode(), "features.xlsx": _xlsx(payload["cases"]),
            "report.html": _html(payload)}


def export(folder: Path, target: str, cases: list[dict]) -> dict:
    payload = dict(version=CONTRACT["version"], target=target, cases=cases, coverage=coverage(cases))
    outputs = _render(folder, payload)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with TemporaryDirectory(dir=folder) as staging:
        for name, data in outputs.items():
            (Path(staging) / name).write_bytes(data)
        for name in outputs:
            (Path(staging) / name).replace(folder / name)
    return payload


def verify_exports(folder: Path) -> dict:
    """Read-only round trip. Does not assert device identity, ownership or cleanup."""
    payload = json.loads((folder / "cases.json").read_bytes())
    for name, data in _render(folder, payload).items():
        path = folder / name
        _require(not path.is_symlink() and path.read_bytes() == data, f"{name} 内容不一致")
    return payload
