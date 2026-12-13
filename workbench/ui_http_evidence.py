"""Minimal HTTP provenance. No raw session IDs, element IDs or UI text."""
import json
import re
from urllib.parse import unquote
from .ui_elements import decode_elements, descriptors, fingerprint
from .driver_errors import Halt


def command_evidence(method, route, body):
    parts = route.split("/")
    result = {"kind": "other"}
    if method == "POST" and route == "/session" and isinstance(body, dict):
        envelope = body.get("capabilities", {})
        caps = envelope.get("alwaysMatch", {}) if isinstance(envelope, dict) else {}
        package = caps.get("appium:appPackage") if isinstance(caps, dict) else None
        if isinstance(package, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+", package):
            return dict(kind="session_create", package=package)
    if len(parts) < 3 or parts[1] != "session":
        return result
    result["session"] = fingerprint(unquote(parts[2]))
    suffix = parts[3:]
    if method == "DELETE" and not suffix:
        result["kind"] = "session_delete"
    elif method == "GET" and suffix == ["timeouts"]:
        result["kind"] = "session_timeouts"
    elif method == "POST" and len(suffix) == 3 and suffix[0] == "element" and suffix[2] == "click":
        result.update(kind="tap", element_hash=fingerprint(unquote(suffix[1])))
    elif method == "POST" and suffix == ["back"]:
        result["kind"] = "back"
    elif method == "GET" and suffix == ["appium", "device", "current_package"]:
        result["kind"] = "foreground"
    elif method == "POST" and suffix == ["appium", "device", "activate_app"] and isinstance(body, dict):
        result.update(kind="activate", package=body.get("appId"))
    elif method == "POST" and suffix == ["appium", "device", "terminate_app"] and isinstance(body, dict):
        result.update(kind="terminate", package=body.get("appId"))
    elif (method == 'POST' and suffix == ['execute','sync'] and isinstance(body,dict) and
          body.get('script')=='mobile: scrollGesture' and isinstance(body.get('args'),list) and
          len(body['args'])==1 and isinstance(body['args'][0],dict)):
        args=body['args'][0]
        if (set(args)=={'elementId','direction','percent'} and isinstance(args['elementId'],str) and
                args['elementId'] and args['direction'] in ('up','down') and
                type(args['percent']) in (int,float) and 0 < args['percent'] <= 1):
            result.update(kind='container_scroll',element_hash=fingerprint(args['elementId']),
                          direction=args['direction'],percent=args['percent'])
    elif (method == "POST" and suffix == ["execute", "sync"] and isinstance(body, dict) and
          body.get("script") == "mobile: replaceElementValue" and isinstance(body.get("args"), list) and
          len(body["args"]) == 1 and isinstance(body["args"][0], dict) and
          set(body["args"][0]) == {"elementId", "text"} and
          all(isinstance(body["args"][0][k], str) for k in ("elementId", "text"))):
        result.update(kind="replace_text", element_hash=fingerprint(body["args"][0]["elementId"]),
                      value_sha256=fingerprint(body["args"][0]["text"]))
    elif (method == "POST" and (suffix == ["elements"] or
          len(suffix) == 3 and suffix[0] == 'element' and suffix[2] == 'elements') and
          isinstance(body, dict) and body.get("using") == "-android uiautomator"):
        match = re.fullmatch(r'new UiSelector\(\)\.packageName\(("[^"\\]+")\)', str(body.get("value")))
        if match:
            package = json.loads(match[1])
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+", package):
                result.update(kind="elements", package=package)
                if len(suffix) == 3:
                    result.update(kind='descendants', element_hash=fingerprint(unquote(suffix[1])))
    return result


def response_evidence(command, result):
    if not isinstance(result, dict) or "value" not in result:
        return {}
    value = result["value"]
    if command['kind']=='container_scroll':
        return {'acknowledged':True,'can_scroll_more':value} if type(value) is bool else {}
    if command["kind"] == "session_timeouts":
        return {"acknowledged": isinstance(value,dict) and type(value.get("command")) is int,
                "command_timeout_ms": value.get("command") if isinstance(value,dict) else None}
    if command["kind"] == "session_create" and isinstance(value, dict) and isinstance(value.get("sessionId"), str):
        return dict(session=fingerprint(value["sessionId"]), package=command["package"])
    if command["kind"] == "foreground" and isinstance(value, str):
        return {"package": value}
    if command["kind"] in {"elements", "descendants"}:
        try:
            nodes = decode_elements(value, command["package"])
            controls = [{k: d[k] for k in ("id", "item", "element_hash", "clickable", "selectors")} |
                        {"unique": d["selector"] is not None,
                         "scrollable": node['scrollable'] in (True,'true'),
                         "enabled": node['enabled'] in (True,'true')}
                        for d,(_,node) in zip(descriptors(nodes),nodes)]
            return dict(package=command["package"], page=fingerprint([n for _, n in nodes]),
                        viewport=0, controls=controls)
        except Halt:
            return {}
    if command["kind"] == "terminate":
        # Pinned target-only driver returns a command acknowledgement, not a
        # pre-termination process census. Do not invent a prior running state.
        return {"acknowledged": value is True, "semantics": "target_force_stop_ack"}
    if command["kind"] in {"tap", "back", "activate", "session_delete", "replace_text"}:
        return {"acknowledged": value is None}
    return {}
