"""One invocation, one Appium session. The parent owns final cleanup and publication."""
import os
import signal
import sys
import time
from pathlib import Path
from .phone import Phone, PACKAGE, app_list_prompt, selectable, current_nodes, exact, consent, now, dump, load, digest, require
from .records import LABEL

class Cancel(Exception):
    pass

class Blocked(Exception):
    pass


class Run:
    def __init__(self, folder, parent):
        self.folder = folder
        self.parent = parent
        self.task = load(folder/"task.json")
        self.flow = load(folder/"flow.json")
        self.cancelled = False
        self.phone = Phone(folder, self.guard)

    def save(self):
        dump(self.folder/"task.json",self.task)

    def guard(self):
        if self.cancelled or (self.folder/"stop").exists() or os.getppid() != self.parent:
            raise Cancel("已停止")

    def cancel(self, signum, frame):
        self.cancelled = True

    def snap(self, key, final=False):
        name = f'{len(self.task["steps"]):02d}-{key}'
        s = self.task["steps"][-1]
        try:
            xml = self.phone.final_snapshot(name) if final else self.phone.snapshot(name)
        finally:
            for ext, prop in (("xml",key+"_xml"), ("png",key)):
                file = self.folder / (name + "." + ext)
                if file.is_file() and not (key == "before" and s.get("before_origin")
                                           and not (self.folder / (name + ".png")).exists()):
                    s[prop] = file.name
                    s[prop+"_sha256"] = digest(file.read_bytes())
            self.save()
        return current_nodes(xml)

    def check(self, label, expected, actual):
        ok = expected == actual
        self.task["steps"][-1]["assertions"].append(
            dict(label=label, expected=expected,actual=actual,passed=ok))
        self.save()
        if not ok:
            raise AssertionError(f"{label}，期望 {expected}，实际 {actual}")

    def step(self, action, target, work, verify):
        self.guard()
        begin = time.monotonic()
        step = dict(action=action, started_at=now(), status="running", target=target, assertions=[])
        self.task["steps"].append(step)
        self.task["current_step"] = LABEL[action]
        self.save()
        try:
            if self.task["steps"][:-1]:
                previous = self.task["steps"][-2]
                for prop in ("", "_xml", "_sha256", "_xml_sha256"):
                    if "after"+prop in previous:
                        step["before"+prop] = previous["after"+prop]
                step["before_origin"] = "previous_after"
                self.save()
            before = self.snap("before")
            step.pop("before_origin", None)
            self.save()
            self.guard()
            work(before)
            after = self.snap("after")
            verify(after)
            require(step["assertions"], "该步骤没有验证结果")
            self.guard()
            step["status"] = "passed"
            return after
        except Cancel:
            step.update(status="stopped",error="收到停止请求")
            if not step.get("after") and os.getppid() == self.parent:
                try:
                    self.snap("after", final=True)
                except Exception as exc:
                    self.task["evidence_error"] = str(exc)[:330]
            raise
        except Exception as error:
            step.update(status="blocked" if isinstance(error,Blocked) else "failed",error=str(error)[:440])
            if not step.get("after"):
                try:
                    self.snap("after")
                except Exception as exc:
                    self.task["evidence_error"] = str(exc)[:330]
            raise
        finally:
            step.update(ended_at=now(),duration_ms=round(1000*(time.monotonic()-begin)))
            self.save()

    def perform(self):
        self.task.update(status="running",current_step="连接 Appium")
        self.save()
        self.guard()
        self.task.update(self.phone.connect())
        self.save()
        self.check_binding()
        p, cfg = self.phone, self.flow
        def launch(_):
            p.start()
            p.wait_for(lambda nodes: bool(consent(nodes) or exact(nodes,cfg["home"])
                                           or self.popup(nodes)),18)
        def launched(nodes):
            self.check("前台包名", PACKAGE, p.front())
            self.check("读取目标控件", True, bool(nodes))
        nodes = self.step("launch",self.task["activity"],launch,launched)
        for _ in range(4):
            query = self.popup(nodes)
            if not query:
                break
            def handle(n):
                self.check("弹窗定位",query,self.popup(n))
                p.click(query)
                p.wait_for(lambda ui: ui and not exact(ui, query))
                time.sleep(.6)
            def dismissed(n):
                self.check("弹窗已关闭",0,len(exact(n,query)))
                self.check("返回目标包", PACKAGE, p.front())
            nodes = self.step("popup",query,handle,dismissed)
        if self.popup(nodes):
            raise Blocked("弹窗重复出现")
        precheck = cfg["id"] == "flow-01-prompt"
        menu = cfg["id"] == "flow-02"
        destination = cfg["prompt"] if precheck else cfg["menu"] if menu else cfg["picker"]
        def home(n):
            self.check("目标包", PACKAGE, p.front())
            self.check("唯一首页标识", 1, len(exact(n,cfg["home"])))
            entries = exact(n,cfg["entry"])
            self.check("唯一菜单入口" if menu else "唯一添加入口",1,len(entries))
            self.check("入口可用","true",entries[0].get("enabled"))
            self.check("入口可点击","true",entries[0].get("clickable"))
            self.check("当前仍在首页",0,len(exact(n,destination)))
        initial = self.step("home",cfg["home"],lambda _: p.wait_for(
            lambda ui: len(exact(ui,cfg["home"])) == 1), home)
        def inventory(n):
            return sorted((node.get("text",""),node.get("content-desc","")) for node in exact(n,cfg["inventory"]))
        original = inventory(initial)
        if not original:
            raise Blocked("当前首页缺少可核实的清单标识")
        def open_list(n):
            home(n)
            p.click(cfg["entry"])
            p.wait_for(lambda ui: bool(exact(ui,destination)) or app_list_prompt(ui))
        def picker(n):
            self.check("页面所属包",PACKAGE,p.front())
            if precheck:
                self.check("应用列表授权弹窗与双按钮",True,app_list_prompt(n))
                return
            if app_list_prompt(n):
                raise Blocked("遇到已装应用收集提示，未同意，待选列表未验证")
            if menu:
                self.check("已离开首页",0,len(exact(n,cfg["home"])))
                self.check("首页分身项已隐藏",0,len(exact(n,cfg["inventory"])))
            self.check("用户中心标识" if menu else "待选列表标识",1,len(exact(n,destination)))
        self.step("open_prompt" if precheck else "open_menu" if menu else "open_picker",cfg["entry"],open_list,picker)
        def known(n):
            picker(n)
            if precheck:
                for key in ("allow_button","decline_button"):
                    buttons = exact(n,cfg[key])
                    self.check("唯一按钮",1,len(buttons))
                    self.check("按钮可用","true",buttons[0].get("enabled"))
                    self.check("按钮可点击","true",buttons[0].get("clickable"))
                if self.task["experiment"] == "wrong_assertion":
                    self.check("故意错误的测试预期",0,len(exact(n,cfg["prompt"])))
                return
            if menu:
                items = exact(n,cfg["item"])
                self.check("页内返回控件唯一可见",1,len(items))
                self.check("页内返回控件可用","true",items[0].get("enabled"))
                if self.task["experiment"] == "wrong_assertion":
                    self.check("故意错误的测试预期",0,len(items))
                return
            rows = exact(n,cfg["known_app"])
            self.check("已知测试应用唯一可见",1,len(rows))
            self.check("应用可用","true",rows[0].get("enabled"))
            xml_file = self.folder / self.task["steps"][-1]["after_xml"]
            self.check("应用行可操作", True, selectable(xml_file.read_text(encoding="utf-8"),cfg["known_app"]))
            if self.task["experiment"] == "wrong_assertion":
                self.check("故意错误的测试预期", 0, len(rows))
        if precheck:
            self.step("verify_prompt",cfg["prompt"],lambda _:None,known)
        elif menu:
            self.step("verify_menu",cfg["item"],lambda _:p.wait_for(
                lambda ui: bool(exact(ui,cfg["item"]))),known)
        else:
            self.step("known_app_visible",cfg["known_app"],lambda _:p.wait_for(
                lambda ui: bool(exact(ui,cfg["known_app"]))),known)
        def back(n):
            picker(n)
            p.back()
            p.wait_for(lambda ui: bool(exact(ui,cfg["home"])) and not exact(ui,destination)
                       and bool(exact(ui,cfg["entry"])) and bool(exact(ui,cfg["inventory"])))
        self.step("back","Android Back",back,home)
        def restored(n):
            home(n)
            self.check("分身清单保持不变",original,inventory(n))
        self.step("home_unchanged",cfg["inventory"],lambda _:None,restored)

    def popup(self, nodes):
        q = consent(nodes)
        if q and self.flow.get("first_dialog"):
            return q
        for prompt in self.flow.get("dismiss", []):
            if len(exact(nodes,prompt["anchor"])) == 1 and len(exact(nodes,prompt["button"])) == 1:
                return prompt["button"]
        return None

    def check_binding(self):
        require(digest(self.phone.serial.encode()) == self.task["device_key"], "目标设备已变更")
        require(self.task["app_version"] == self.task["expected_version"],"应用版本已变化")
        require(self.task["flow_version"] == digest((self.folder/"flow.json").read_bytes())[:16],
                "任务流程已变更")

    def execute(self):
        signal.signal(signal.SIGTERM,self.cancel)
        try:
            self.perform()
            self.guard()
            self.task["outcome"] = "passed"
        except Cancel:
            self.task.update(outcome="stopped",error="收到停止请求")
        except Exception as exc:
            self.task.update(outcome="blocked" if isinstance(exc,Blocked) else "failed",
                             error=(str(exc) or type(exc).__name__)[:500])
        self.task.update(current_step="清理本次会话")
        self.save()
        return 0 if self.task["outcome"] == "passed" else 2


if __name__ == "__main__":
    sys.exit(Run(Path(sys.argv[1]), int(sys.argv[2])).execute())
