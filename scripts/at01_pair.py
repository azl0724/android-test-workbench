#!/usr/bin/env python3
"""AT-01 真实任务验收客户端。只调用本机工作台，不连接手机，不做模拟。"""
import argparse
import base64
import html
import hashlib
import http.client
import json
import re
import sys
import time
from pathlib import Path

PACKAGE = "com.pengyou.cloneapp"
FLOW_IDS = {"AT-01":"flow-01", "AT-01-PRE":"flow-01-prompt", "AT-02":"flow-02"}
FLOW = "AT-01"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def request(method, path, data=None, html=False):
    # 不经代理，不跳转。写入结果不明确时不重试 POST。
    conn = http.client.HTTPConnection("127.0.0.1", options.port, timeout=10)
    try:
        body = json.dumps(data).encode() if data is not None else None
        conn.request(method, path, body=body, headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        require(200 <= response.status < 300, f"{method} {path} HTTP {response.status}")
        raw = response.read()
        if html:
            require(b"<html" in raw.lower() and PACKAGE.encode() in raw,
                    "无法取得标明目标包的 HTML")
            return raw
        obj = json.loads(raw)
        require(isinstance(obj, dict), "任务响应格式异常")
        return obj
    finally:
        conn.close()


def launch(previous=None):
    path = "/api/tasks" if previous is None else f"/api/tasks/{previous}/retest"
    payload = {"package": PACKAGE, "flow": FLOW, "device": options.device} if previous is None else {}
    task = request("POST", path, payload)
    key = task.get("id")
    require(isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", key), "缺少任务号")
    require(key != previous, "复测复用了旧任务号")
    print(f"已受理 {key}，可在工作台查看进度或停止", flush=True)
    return key


def collect(key, name):
    route = "/api/tasks/" + key
    deadline = time.monotonic() + options.timeout
    last = None
    while True:
        task = request("GET", route)
        require(task.get("id") == key, "响应与任务号不符")
        phase = task["status"]
        view = (phase, task.get("current_step", ""))
        if view != last:
            print(key, *view, flush=True)
            last = view
        if phase in {"passed", "failed", "blocked", "stopped", "error"}:
            break
        require(time.monotonic() < deadline, "客户端等待超时，原任务状态待核")
        time.sleep(1)
    folder = options.out / name
    folder.mkdir()
    (folder / "task.json").write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
    page = request("GET", route + "/report.html", html=True)
    (folder / "report.html").write_bytes(page)
    require(phase == "passed", f"任务 {key} 结束于 {phase}，请检查保留的报告")
    require(task.get("package") == PACKAGE and task.get("flow") == FLOW and
            task.get("device") == options.device, "设备、应用或流程不符")
    for field in ("build", "app_version", "flow_version", "session_alias"):
        require(bool(task.get(field)), "缺少 " + field)
    require(task.get("cleanup") == "confirmed", "本次会话清理未确认")
    require(task.get("report_sha256") == hashlib.sha256(page).hexdigest(), "报告摘要不符")
    require(task.get("experiment") == "normal" and task.get("flow_id") == FLOW_IDS[FLOW]
            and task.get("version_code") == "763" and task["app_version"] == "4.1.0"
            and task.get("process_exit") == 0, "执行构建、应用版本或终态不符")
    # Check actual offline contents, not the presence of a file path in the response.
    raw_images = re.findall(rb'src="data:image/png;base64,([^"]+)"', page)
    xml = [html.unescape(piece.decode()).encode() for piece in re.findall(rb"<pre>(.*?)</pre>", page, re.S)]
    originals = re.findall(rb'href="data:application/xml;base64,([^"]+)"', page)
    require(len(raw_images) == len(originals) == len(xml) == 2*len(task["steps"]), "报告内嵌图或 XML 数量不符")
    for i, entry in enumerate(task["steps"]):
        require(entry["status"] == "passed", "步骤状态未通过")
        for offset, name in enumerate(("before", "after")):
            png = base64.b64decode(raw_images[2*i+offset], validate=True)
            require(png.startswith(b"\x89PNG\r\n\x1a\n") and b"IEND" in png[-16:]
                    and hashlib.sha256(png).hexdigest() == entry[name+"_sha256"], "前后图内容不符")
            source = base64.b64decode(originals[2*i+offset], validate=True)
            require(entry[name+"_xml"] and hashlib.sha256(source).hexdigest()
                    == entry[name+"_xml_sha256"], f"XML 原件摘要不符，步骤 {i+1} {name}")
            require(source == xml[2*i+offset], f"XML 展示内容不符，步骤 {i+1} {name}")
    expect = ["launch", "home", "open_picker", "known_app_visible", "back", "home_unchanged"]
    if FLOW == "AT-01-PRE":
        expect[2:4] = ["open_prompt", "verify_prompt"]
    if FLOW == "AT-02":
        expect[2:4] = ["open_menu", "verify_menu"]
    steps = task["steps"]
    require([step["action"] for step in steps if step["action"] != "popup"] == expect,
            "实际步骤与冻结的 AT-01 不符")
    expected_actions = ["launch"] + ["click"]*sum(s["action"]=="popup" for s in steps) + ["click","back"]
    require([e["action"] for e in task["actions"]] == expected_actions
            and all(e.get("acknowledged") and e.get("sent_at") for e in task["actions"]), "动作回执不符")
    for step in steps:
        require(step.get("before") and step.get("after"), "缺少前后图引用")
        require(step.get("assertions"), "断言为空")
        for assertion in step["assertions"]:
            require("expected" in assertion and "actual" in assertion and
                    assertion.get("passed") is True, "业务断言缺失或未通过")
    require(task["coverage"]["covered"] and task["coverage"]["uncovered"],
            "未区分已覆盖与未覆盖")
    return task, hashlib.sha256(page).digest()


def main():
    require(0 < options.port <= 65535 and options.timeout > 0, "端口或等待时间无效")
    options.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    first = launch()
    a, original = collect(first, "A")
    second = launch(first)
    b, _ = collect(second, "B")
    require(b.get("retest_of") == first, "复测未关联 A")
    require(a["session_alias"] != b["session_alias"], "两次使用了同一会话")
    for field in ("build", "app_version", "version_code", "model", "sdk", "flow_version", "device"):
        require(a[field] == b[field], "两轮不可比，字段不同 " + field)
    current = request("GET", f"/api/tasks/{first}/report.html", html=True)
    require(hashlib.sha256(current).digest() == original, "首次报告已变化")
    receipt = {"flow":FLOW,"first":first, "second":second, "build":a["build"], "flow_version":a["flow_version"],
               "reports":[a["report_sha256"],b["report_sha256"]], "first_unchanged":True,
               "steps":[len(a["steps"]),len(b["steps"])], "cleanup":[a["cleanup"],b["cleanup"]]}
    (options.out/"pair.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
    print("两轮接口记录、报告内的前后图和 XML 摘要一致。停止与失败重发另验。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True, help="本机工作台端口，非 Appium 端口")
    parser.add_argument("--device", required=True, help="工作台已选设备的本地别名")
    parser.add_argument("--out", type=Path, required=True, help="全新本地验收目录")
    parser.add_argument("--timeout", type=int, default=300, help="每轮客户端等待秒数，不控制手机")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--menu",action="store_true",help="独立 AT-02 菜单流程")
    mode.add_argument("--precheck", action="store_true", help="仅确认页，不计原 AT-01")
    options = parser.parse_args()
    if options.menu:
        FLOW = "AT-02"
        print("独立的 AT-02 菜单用例，未验证待选应用。")
    if options.precheck:
        FLOW = "AT-01-PRE"
        print("仅确认页返回预检，未验证待选应用。")
    try:
        main()
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"未通过或无法核实：{exc}。请在工作台核对已发任务，勿盲目重发。", file=sys.stderr)
        sys.exit(2)
