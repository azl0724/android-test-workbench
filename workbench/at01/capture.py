"""Calibrate a real, independently recorded home or picker. Never a passing AT-01 result."""
import argparse
import fcntl
import os
import sys
import time
from pathlib import Path

from .phone import PACKAGE, Phone, app_list_prompt, consent, current_nodes, now, dump, release, require, exact, load


def accept_list_once(phone, root, folder, mark):
    """Explicit operator opt-in only. Persist the intent before sending the one tap."""
    before = phone.snapshot("07a-before-app-list")
    require(phone.front() == PACKAGE and app_list_prompt(current_nodes(before)),
            "未匹配指定应用列表提示，未同意")
    button = {"resource-id": PACKAGE + ":id/tv_btn_ok", "text": "同意",
              "enabled": "true", "clickable": "true"}
    require(len(exact(current_nodes(before), button)) == 1, "同意控件不可操作")
    with (root / "app-list-consent-once").open("x", encoding="utf-8") as receipt:
        receipt.write(folder.name + "\n")
        receipt.flush()
        os.fsync(receipt.fileno())
    mark("app_list_consent_requested")
    phone.click(button)
    mark("app_list_consent_clicked")
    phone.wait_for(lambda ui: ui and not app_list_prompt(ui))
    time.sleep(2)
    after = phone.snapshot("07b-after-app-list")
    require(phone.front() == PACKAGE and current_nodes(after)
            and not app_list_prompt(current_nodes(after)), "同意后未取得可识别页面")
    mark("post_consent_page_captured")


def capture(root, accept=False, entry=None, list_once=False):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = (root / "device.lock").open("a+")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    folder = root / ("capture-" + str(time.time_ns()))
    folder.mkdir(mode=0o700)
    state = {"started_at": now(), "kind": "calibration", "actions": [], "finished": False}
    def mark(action):
        state["actions"].append({"at": now(), "action": action})
        dump(folder / "capture.json", state)
    print("Local evidence:", folder, flush=True)
    phone = Phone(folder)
    try:
        state.update(phone.connect())
        mark("session")
        phone.snapshot("01-before-launch")
        phone.start()
        mark("launch")
        phone.wait_for(lambda nodes: bool(nodes))
        time.sleep(1)
        first = phone.snapshot("02-after-launch")
        require(phone.front() == PACKAGE, "启动后目标包未在前台")
        yes = consent(current_nodes(first))
        if yes:
            require(accept, "检测到首启弹窗，未指定本次框架处理")
            before = phone.snapshot("03-before-consent")
            require(consent(current_nodes(before)) == yes, "弹窗已变化")
            phone.click(yes)
            mark("consent")
            phone.wait_for(lambda nodes: nodes and not consent(nodes))
            time.sleep(1)
            phone.snapshot("04-after-consent")
        time.sleep(2)
        home = phone.snapshot("05-home-candidate")
        require(phone.front() == PACKAGE and current_nodes(home)
                and not consent(current_nodes(home)), "未得到目标包可读页面")
        mark("page_captured_not_asserted")
        if entry:
            data = load(entry)
            nodes = current_nodes(home)
            require(len(exact(nodes, data["home"])) == 1, "首页标识错误")
            require(data["entry"].get("resource-id") or data["entry"].get("text")
                    or data["entry"].get("content-desc"), "入口未校准")
            phone.snapshot("06-before-picker")
            phone.click(data["entry"])
            mark("open_picker")
            time.sleep(2)
            destination = phone.snapshot("07-picker-candidate")
            if list_once:
                require(data["entry"].get("resource-id") == PACKAGE + ":id/iv_btn_create"
                        and data["entry"].get("content-desc") == "添加克隆", "添加入口不符")
                require(app_list_prompt(current_nodes(destination)), "未识别预期弹窗，未发送同意")
                accept_list_once(phone, root, folder, mark)
            require(phone.front() == PACKAGE, "进入列表时目标已切换")
            if data.get("picker") and len(exact(current_nodes(phone.source()), data["picker"])) == 1:
                phone.snapshot("08-before-back")
                phone.back()
                mark("system_back")
                phone.wait_for(lambda nodes: len(exact(nodes, data["home"])) == 1)
                phone.snapshot("09-after-back")
        state["finished"] = True
    except Exception as ex:
        state["error"] = str(ex)[:480]
        if phone.route:
            try:
                phone.snapshot("99-failure")
            except Exception as shot:
                state["evidence_error"] = str(shot)[:250]
    finally:
        try:
            state["cleanup"] = release(folder)
        except Exception as ex:
            state.update(cleanup="unknown", cleanup_error=str(ex)[:300])
        state["ended_at"] = now()
        dump(folder / "capture.json", state)
        lock.close()
    print(state)
    return 0 if state["finished"] and state["cleanup"] == "confirmed" else 2


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path.home()/".at01")
    cli.add_argument("--accept-first-dialog", action="store_true")
    cli.add_argument("--inspect-picker", type=Path)
    cli.add_argument("--allow-app-list-once", action="store_true",
                     help="仅经授权，允许 Clone App 收集已装应用信息，独立于普通任务与复测")
    args = cli.parse_args()
    if args.allow_app_list_once and (args.accept_first_dialog or not args.inspect_picker):
        cli.error("仅指定已校准首页与入口，不能同时授权首启弹窗")
    sys.exit(capture(args.root.resolve(), args.accept_first_dialog, args.inspect_picker, args.allow_app_list_once))

