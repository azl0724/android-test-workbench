"""Two deliberate negative controls. Run on the same service immediately before at01_pair.py."""
import argparse
import json
import sys
import time
from pathlib import Path

if __package__:
    from . import at01_pair as client
else:
    import at01_pair as client


def check(key, target):
    path = "/api/tasks/" + key
    deadline = time.monotonic() + client.options.timeout
    seen = set()
    while time.monotonic() < deadline:
        task = client.request("GET", path)
        client.require(task["id"] == key, "任务号不符")
        view = (task["status"], task["current_step"])
        if view not in seen:
            print(key, *view, flush=True)
            seen.add(view)
        if task["status"] in {"passed", "failed", "blocked", "error", "stopped"}:
            out = client.options.out / key
            out.mkdir()
            (out/"task.json").write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
            (out/"report.html").write_bytes(client.request("GET", path+"/report.html", html=True))
            client.require(task["status"] == target, "未观察到预期终态 " + target)
            client.require(task["cleanup"] == "confirmed" and task.get("session_alias"), "建会或清理无法核实")
            return task
        if (target == "home" and task.get("steps") and task["steps"][0]["status"] == "passed"
                and task["steps"][-1]["action"] == "home" and task["steps"][-1].get("before")
                and not task["steps"][-1].get("before_origin")):
            return task
        time.sleep(.12)
    raise ValueError("等待超时，请查工作台核对")


def main():
    opts = client.options
    opts.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    destination = "open_prompt" if opts.precheck else "open_menu" if opts.menu else "open_picker"
    key = client.launch()
    active = check(key, "home")
    client.require(active["status"] == "running" and active.get("session_alias"), "未在真会话运行时停止")
    result = client.request("POST", "/api/tasks/" + key + "/stop", {})
    client.require(result["status"] == "stopping", "停止未受理")
    stopped = check(key, "stopped")
    client.require(all(s["action"] in {"launch","popup","home",destination} for s in stopped["steps"])
                   and not any(s["action"] == destination and s["status"] == "passed"
                               for s in stopped["steps"]), "停止时机过晚，需核对动作记录")
    client.require(all(all(s.get(key) for key in ("before","after","before_xml","after_xml"))
                       for s in stopped["steps"]), "停止现场存在不完整的步骤取证")
    client.require(stopped.get("actions") and stopped["actions"][0].get("acknowledged")
                   and all(not e.get("sent_at") or e["sent_at"] <= stopped["stop_requested_at"]
                           for e in stopped["actions"]), "停止后又发送了动作或缺启动回执")
    print("已停止，立即提交错误断言任务", flush=True)
    key = client.request("POST", "/api/tasks", {"device":opts.device, "flow":client.FLOW,
                         "package":client.PACKAGE, "experiment":"wrong_assertion"})["id"]
    bad = check(key, "failed")
    last = bad["steps"][-1]
    client.require(bad["session_alias"] != stopped["session_alias"] and
                   last["action"] == ("verify_prompt" if opts.precheck else "verify_menu" if opts.menu else "known_app_visible") and last.get("before") and last.get("after")
                   and last.get("after_xml") and last["assertions"][-1]["passed"] is False and
                   last["assertions"][-1]["label"] == "故意错误的测试预期", "未由指定断言失败")
    client.require(not any(e["action"] == "back" for e in bad["actions"]), "错误断言后继续发送业务动作")
    print("停止和错误断言回执齐全，接着用 at01_pair.py 核验重发及复测。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8710)
    parser.add_argument("--device", default="qa-phone")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=300)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--menu",action="store_true",help="独立 AT-02 菜单流程")
    mode.add_argument("--precheck", action="store_true", help="仅确认页，不计原 AT-01")
    client.options = parser.parse_args()
    if client.options.menu:
        client.FLOW = "AT-02"
        print("独立的 AT-02 菜单用例，未验证待选应用。")
    if client.options.precheck:
        client.FLOW = "AT-01-PRE"
        print("只验证确认页和系统返回，不计入 AT-01。")
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError, client.http.client.HTTPException) as exc:
        print("实验未通过", exc, file=sys.stderr)
        sys.exit(2)
