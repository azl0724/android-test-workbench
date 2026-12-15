"""Per-task records and a self-contained, local HTML report."""
import base64
import html
from datetime import datetime
from .phone import load, dump, now, digest

LABEL = {"launch":"打开 Clone App", "home":"识别首页", "popup":"处理已核弹窗",
         "open_prompt":"打开应用列表确认页", "verify_prompt":"核对提示与两个按钮，均不点击",
         "open_menu":"进入用户中心", "verify_menu":"核验用户中心返回控件",
         "open_picker":"进入待选应用列表", "known_app_visible":"核对可选应用",
         "back":"系统返回", "home_unchanged":"首页与原分身清单复核"}
STATES = {"passed":"通过", "failed":"失败", "error":"执行错误", "blocked":"受阻", "stopped":"已停止",
          "running":"执行中", "stopping":"正在停止", "starting":"准备中"}
TERMINAL = {"passed", "failed", "error", "blocked", "stopped"}


def coverage(steps, flow):
    done = {s["action"] for s in steps if s.get("status") == "passed"}
    skipped = ["创建及运行副本", "数据隔离与持久化", "登录", "闪退、无响应及其他未触发异常", "未访问的其他业务入口"]
    variants = {"flow-01":{"open_picker","known_app_visible"},
                "flow-01-prompt":{"open_prompt","verify_prompt"},
                "flow-02":{"open_menu","verify_menu"}}
    excluded = set.union(*variants.values()) - variants[flow]
    if flow == "flow-02":
        skipped.insert(0,"AT-01 添加克隆、待选列表与可选应用行，菜单二级操作")
    if flow == "flow-01-prompt":
        skipped.insert(0,"原 AT-01 待选列表与可选应用行，未授权收集应用列表")
    return {"covered": [v for k,v in LABEL.items() if k in done],
            "uncovered": [v + ("（未触发或未完成）" if k == "popup" else "（未通过或未执行）")
                          for k,v in LABEL.items() if k not in done and k not in excluded] + skipped}


def text(value):
    return html.escape(str(value), quote=True)


def render(folder, t):
    def image(name, caption):
        if not name or not (folder / name).is_file():
            return '<div class="void">' + caption + '缺失</div>'
        img = base64.b64encode((folder / name).read_bytes()).decode()
        return f'<figure><figcaption>{caption}</figcaption><img alt="{caption}" src="data:image/png;base64,{img}"></figure>'

    def xml(name):
        if not name or not (folder / name).is_file():
            return '<span>XML 缺失</span>'
        # Preserve the wire bytes. Text mode silently rewrites CRLF in some Android sources.
        raw = (folder / name).read_bytes()
        encoded = base64.b64encode(raw).decode("ascii")
        display = text(raw.decode("utf-8")).replace("\r", "&#13;")
        return (f'<details><summary>{text(name)}</summary>'
                f'<a download="{text(name)}" href="data:application/xml;base64,{encoded}">保存 XML 原件</a>'
                f'<pre>{display}</pre></details>')

    def info(label, value):
        return f'<div><small>{text(label)}</small><br>{text(value)}</div>'

    fields = [("任务",t["id"]),("来源任务",t.get("retest_of") or "首次发起"),
              ("应用",t["package"]),("版本",f"{t.get('app_version','未获取')} · {t.get('version_code','—')}"),
              ("设备",f"{t['device']} · {t.get('model','—')} · SDK {t.get('sdk','—')}"),
              ("执行构建",t["build"]),("流程",t["flow_id"] + " / " + t["flow_version"]),
              ("开始 UTC",t["started_at"]),("结束 UTC",t["finished_at"]),
              ("会话代号",t.get("session_alias","未创建")),("清理", t["cleanup"]),
              ("退出码",t.get("process_exit","—")), ("总耗时", str(t["duration_ms"])+" ms"),
              ("清理确认时间 UTC", t.get("cleanup_at","—")), ("强制结束", "是" if t.get("forced_kill") else "否"),
              ("停止请求 UTC",t.get("stop_requested_at","—")), ("用例",t.get("experiment","normal"))]
    steps = []
    for i, s in enumerate(t["steps"],1):
        checks = "".join(f'<li>{"通过" if a["passed"] else "失败"} · {text(a.get("label",""))} <br>'
                         f'预期 <b>{text(a["expected"])}</b>　实际 <b>{text(a["actual"])}</b></li>'
                         for a in s["assertions"])
        steps.append(f'''<section><h2>{i:02}　{text(LABEL[s["action"]])} · {text(STATES.get(s["status"],s["status"]))}</h2>
          <p>{text(s.get("started_at",""))}　{text(s.get("duration_ms","—"))} ms</p>
          <p>{text(s.get("target",""))}</p><ul>{checks or "<li>断言未完成</li>"}</ul>
          <strong>{text(s.get("error",""))}</strong>
          <div class="pair">{image(s.get("before"),"操作前 · 上一步结束帧" if s.get("before_origin") else "操作前")}{image(s.get("after"),"操作后")}</div>
          {xml(s.get("before_xml"))}{xml(s.get("after_xml"))}</section>''')
    actions = "".join(f'<li>{text(e["action"])} · {text(e.get("sent_at","未发送"))} · '
                      f'{"已确认" if e.get("acknowledged") else "无成功回执"}</li>'
                      for e in t["actions"])
    cov = t["coverage"]
    error = " · ".join(str(t[k]) for k in ("error","cleanup_error","evidence_error") if t.get(k))
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Clone App · {text(t["id"])}</title><style>
    *{{box-sizing:border-box}}body{{background:#f2f5f7;color:#132e40;font:15px/1.65 system-ui;margin:0}}
    main{{max-width:940px;margin:0 auto;padding:28px 16px}}small,figcaption{{color:#537185}}
    header,section{{background:#fff;border:1px solid #dce4e9;padding:24px;margin:15px 0;border-radius:15px}}
    h1,h2,p,ul{{margin:8px 0}}h2{{font-size:19px}}li{{margin:9px 0}}strong{{color:#a13720}}
    .grid,.pair{{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px;overflow-wrap:anywhere}}
    .pair{{grid-template-columns:1fr 1fr}}figure{{margin:8px 0}}img{{width:100%;max-height:600px;object-fit:contain}}
    summary{{cursor:pointer;color:#136954}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;max-height:360px;overflow:auto}}
    .void{{background:#eee;padding:20px}}section{{break-inside:avoid}}header{{border-top:5px solid {"#007866" if t["status"]=="passed" else "#bd511e"}}}
    </style><main><header><small>ANDROID TEST WORKBENCH / {text(t["flow"])}</small>
    <h1>Clone App · {"确认页返回预检" if t["flow"]=="AT-01-PRE" else "用户中心与系统返回" if t["flow"]=="AT-02" else "待选应用列表"}　{text(STATES[t["status"]])}</h1><strong>{text(error)}</strong>
    <div class="grid">{"".join(info(*pair) for pair in fields)}</div></header>
    <section><h2>手机动作回执 · UTC</h2><ul>{actions or "<li>无业务动作</li>"}</ul></section>
    <section><h2>验证范围</h2><p>已验证　{text(" · ".join(cov["covered"]) or "无")}</p>
    <p>未覆盖　{text(" · ".join(cov["uncovered"]))}</p>
    <small>仅统计本次流程。图片与 XML 内嵌于本地报告。复测请回到工作台。</small></section>
    {"".join(steps) or "<section>没有进入业务步骤。</section>"}</main></html>'''


def finish(folder, t):
    t["finished_at"] = now()
    t["actions"] = load(folder/"actions.json") if (folder/"actions.json").exists() else []
    t["duration_ms"] = round((datetime.fromisoformat(t["finished_at"]) -
                              datetime.fromisoformat(t["started_at"])).total_seconds()*1000)
    t["coverage"] = coverage(t["steps"], t["flow_id"])
    t["current_step"] = STATES[t["status"]]
    data = render(folder, t).encode()
    tmp = folder / "report.html.tmp"
    tmp.write_bytes(data)
    tmp.replace(folder/"report.html")
    t["report_sha256"] = digest(data)
    dump(folder / "task.json", t)

