"""Build a portable review or link it to the local, verified B-01 frames."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from ..blind.common import read, require, sha
from ..clone import baseline, queue, report
from .preview import render
from . import preflight

HERE = Path(__file__).parent
VERSION = "0.1.0-preview.5"
BASE = report.BASE
REASONS = {
    "verified": "历史导航已独立复现，未断言目标页内的业务行为。",
    "unknown": "当时未能确认该控件的用途或只读性质。",
    "unsafe": "旧规则识别到可能改变数据的操作，未点击。",
    "inputs_or_mutations": "当时未执行输入或选项变更。",
    "no_observable_change": "已点击，前后状态没有可证明的变化。",
    "depth_limit": "到达当时的探索深度上限，未点击。",
}
ROUTES = {
    "首页": [],
    "搜索页": ["F0002"],
    "用户中心": ["F0002", "F0008"],
    "用户中心下部": ["F0002", "F0008", "scroll"],
    "常见问题页": ["F0002", "F0008", "scroll", "F0028"],
    "关于页": ["F0002", "F0008", "scroll", "F0033"],
}


def entries(index, original=None):
    """Only public control aliases and ordinal frame numbers cross this boundary."""
    expected = BASE["unverified"]
    counts = Counter(item[4] for item in index.values())
    require(len(index) == BASE["tap"] and counts == {
        **{k: expected[k] for k in ("unsafe", "unknown", "inputs_or_mutations", "depth_limit")},
        "verified": len(BASE["verified"]), "no_observable_change": len(expected["no_observable_change"])
    }, "历史入口分类不符")
    if original is not None:
        require(set(original) == set(index), "原机功能编号不符")
        categories = {r["id"]: r["category"] for r in baseline.uncovered(list(original.values()))}
    rows = []
    for fid, (label, source, depth, control, kind, first, replay) in index.items():
        verified = fid in BASE["verified"]
        executed = verified or fid in expected["no_observable_change"]
        route = ROUTES[source] + [fid]
        require(re.fullmatch("F[0-9]{4}", fid) and re.fullmatch("[a-z0-9_]+", control)
                and (kind == "verified") == verified and len(route) == depth
                and (kind == "no_observable_change") == (fid in expected["no_observable_change"])
                and all(type(n) is int and 1 <= n <= BASE["pairs"] for n in first + replay)
                and len(first) == 1 + int(executed) and len(replay) == (2 * (depth + 1) if verified else 0),
                fid + " 入口与历史证据不一致")
        frames = [f"frame-{n:04d}" for n in first + replay]
        if original is not None:
            raw = original[fid]
            require(raw["proof"] + raw.get("replay", {}).get("proof", []) == frames
                    and categories.get(fid, "verified") == kind and raw["depth"] == depth,
                    fid + " 原机帧号、深度或分类不符")
            for step, key in zip(raw["path"], route):
                entry = step["entry"]
                ident = entry["selector"]["attrs"].get("resource-id", "").split("/")[-1]
                require(entry["kind"] == "scroll" if key == "scroll" else
                        entry["kind"] == "tap" and ident == index[key][3], fid + " 原机路径不符")
        steps = ["向下滚动" if k == "scroll" else index[k][0] + " · " + index[k][3] for k in route]
        rows.append(dict(id=fid, label=label, source=source, depth=depth, category=kind,
                         executed=executed, verified=verified, reason=REASONS[kind],
                         steps=steps, frames=frames, first=frames[:len(first)], replay=frames[len(first):]))
    return rows


def sheet(rows):
    table = []
    for row in rows:
        passed = row["verified"]
        frames = ("探索　" if row["executed"] else "来源　") + " → ".join(row["first"])
        if passed:
            frames += "\n复测　" + " → ".join(row["replay"])
        table.append([row["id"], "历史 · " + row["source"], row["label"], row["steps"][-1],
                      "B-01 · Clone App 4.1.0 首页\n路径仅供定位。未授权的操作须停在入口。",
                      "\n".join(f"{i}. {s}" for i, s in enumerate(row["steps"], 1)),
                      "导航目标状态可复现" if passed else row["reason"], frames,
                      "已验证" if passed else "受阻", "导航通过" if passed else "未复测",
                      "" if passed else row["reason"]])
    return report.spreadsheet(table)


def build(out, root=None):
    folder = None
    original = None
    if root is not None:
        root = root.resolve(strict=True)
        require(not out.resolve().is_relative_to(root), "输出必须在原工作台目录外")
        folder = queue.source(root)
        original = {r["id"]: r for r in baseline.load(folder)}
    raw = (HERE / "index.json").read_bytes()
    require(sha(raw) == BASE["index_sha256"], "脱敏映射与冻结索引不一致")
    rows = entries(json.loads(raw), original)
    review = report.CONTRACT["gap_review"]
    require(set(review) == {r["id"] for r in rows if not r["verified"]} and
            all(state in report.STATUS and comment.strip() for state, comment in review.values()),
            "缺口复核的编号、状态或证据说明不完整")
    note = ("历史记录已在本机核对，展开入口可查原始截图和 XML。请将此目录保留在本机。"
            if folder else "此页只含脱敏记录。原始截图和 XML 留在测试 Mac，可按帧号核对。")
    history = dict(version="clone-history-v1", target=report.CONTRACT["target"]["package"],
                   baseline=dict(commit=BASE["commit"], pairs=BASE["pairs"]), entries=rows)
    data = dict(history, version=VERSION, target="Android · 4.1.0 · " + VERSION,
                note=note, trials=read(HERE / "trials.json"), review=review, current=None, local_only=bool(folder))
    out.mkdir(mode=0o700)
    data["preflight"] = preflight.export(out / "preflight", rows)
    exports = {
        "history.json": (json.dumps(history, ensure_ascii=False, indent=2)+"\n").encode(),
        "features.xlsx": sheet(rows),
        "report.html": render(data).encode(),
    }
    if folder:
        (out / "frames").mkdir(mode=0o700)
        for frame in read(folder / "run.json")["frames"]:
            for ext in ("png", "xml"):
                name = frame["name"] + "." + ext
                require(re.fullmatch(r"frame-[0-9]{4}\.(png|xml)", name), "帧路径无效")
                raw = (folder / name).read_bytes()
                require(sha(raw) == frame[ext], "导出期间原件发生变化")
                (out / "frames" / name).write_bytes(raw)
        require(baseline.load(folder) == list(original.values()), "导出期间历史数据发生变化")
    for name, payload in exports.items():
        (out / name).write_bytes(payload)
    files = sorted(p for p in out.rglob("*") if p.is_file())
    with (out / "SHA256SUMS.txt").open("x", encoding="utf-8") as sums:
        for file in files:
            with file.open("rb") as src:
                sums.write(hashlib.file_digest(src, "sha256").hexdigest() + "  " + file.relative_to(out).as_posix() + "\n")
    return dict(version=VERSION, files=len(files), local_pairs=BASE["pairs"] if folder else 0,
                historical=len(rows), historical_verified=sum(row["verified"] for row in rows))


def main(argv=None):
    parser = argparse.ArgumentParser(description="生成 Clone App 离线查阅包。不会连接手机。")
    parser.add_argument("--root", type=Path, help="可选。核对冻结记录并复制私有证据到新目录，仅限本机")
    parser.add_argument("--out", type=Path, required=True, help="必须是尚不存在的目录")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(build(args.out, args.root)))
        return 0
    except (RuntimeError, baseline.InvalidBaseline) as exc:
        print(str(exc), file=sys.stderr)
    except FileExistsError:
        print("目标已存在，禁止覆盖。", file=sys.stderr)
    except (OSError, LookupError, ValueError, TypeError):
        print("无法读取记录或写入文件，未完成导出。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
