"""Synthetic graph transport process; no Android, sockets, or external accounts."""
import json
import os
from pathlib import Path
import sys
import time


def main():
    graph = json.loads(Path(sys.argv[1]).read_text())
    audit = Path(sys.argv[2])
    page, viewport = graph["home"], 0
    stack = []
    seen = 0
    for line in sys.stdin.buffer:
        request = json.loads(line)
        seen += 1
        # Independent bottom-level receipt, written before response or injected hang.
        with audit.open("ab") as stream:
            stream.write((json.dumps({**request, "source_page": page,
                                      "source_path": [p for p, _ in stack] + [page]}) + "\n").encode())
            stream.flush()
            os.fsync(stream.fileno())
        faults = graph.get("faults", {})
        if (seen == faults.get("hang_request") or
                request["op"] == "close" and faults.get("hang_cleanup")):
            while True:
                time.sleep(3600)
        op = request["op"]
        receipt = dict(operation=op, source_page=page, source_viewport=viewport,
                       source_path=[p for p, _ in stack] + [page],
                       edge=request.get("edge"), item=request.get("item"), executed=True)
        if op == "close":
            print(json.dumps({"dispatch_id": request["dispatch_id"], "result": {"closed": True}}), flush=True)
            return
        # No actions are delivered to an unscoped foreground window. Restart is
        # a separate fixture target-package permission, not a Back on that window.
        if graph["pages"][page].get("foreign", False) and (
                op in {"back", "tap", "scroll"} or
                op == "restart" and faults.get("deny_target_recovery")):
            print(json.dumps({"dispatch_id": request["dispatch_id"],
                              "result": {"allowed": False, "reason": "window_out_of_scope",
                                         "target_recovery_allowed": not faults.get("deny_target_recovery", False)}}), flush=True)
            continue
        if op == "restart":
            page, viewport, stack = graph["home"], 0, []
        elif op == "back":
            page, viewport = stack.pop() if stack else (graph["home"], 0)
            if faults.get("back_to_top"):
                viewport = 0
            if faults.get("change_item_after_back") and page == faults.get("change_item_page", page):
                for control in graph["pages"][page]["views"][viewport]["controls"]:
                    control["item"] = "changed-item"
        elif op == "scroll":
            viewport = request["viewport"]
        elif op == "tap":
            edge = next(e for e in graph["pages"][page]["views"][viewport]["controls"]
                        if e["id"] == request["edge"] and e["item"] == request["item"])
            stack.append((page, viewport))
            page, viewport = edge["target"], 0
        node = graph["pages"][page]
        receipt["destination_path"] = [p for p, _ in stack] + [page]
        # Atomic synthetic snapshot: never return content when the window is foreign.
        foreign = node.get("foreign", False) or seen == faults.get("foreign_request")
        if foreign:
            response = {"allowed": False, "reason": "window_out_of_scope",
                        "target_recovery_allowed": not faults.get("deny_target_recovery", False)}
        else:
            response = dict(allowed=True, page=page, viewport=viewport,
                            anchors=node.get("anchors", []),
                            controls=node["views"][viewport]["controls"],
                            views=len(node["views"]), same_page_scroll=node.get("same_page_scroll", False))
        print(json.dumps({"dispatch_id": request["dispatch_id"], "result": response, "receipt": receipt}), flush=True)


if __name__ == "__main__":
    main()
