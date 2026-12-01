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
            stream.write((json.dumps(request) + "\n").encode())
            stream.flush()
            os.fsync(stream.fileno())
        faults = graph.get("faults", {})
        if (seen == faults.get("hang_request") or
                request["op"] == "close" and faults.get("hang_cleanup")):
            while True:
                time.sleep(3600)
        op = request["op"]
        if op == "close":
            print(json.dumps({"dispatch_id": request["dispatch_id"], "result": {"closed": True}}), flush=True)
            return
        if op == "restart":
            page, viewport, stack = graph["home"], 0, []
        elif op == "back":
            page, viewport = stack.pop() if stack else (graph["home"], 0)
            if faults.get("back_to_top"):
                viewport = 0
            if faults.get("change_item_after_back"):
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
        # Atomic synthetic snapshot: never return content when the window is foreign.
        foreign = node.get("foreign", False) or seen == faults.get("foreign_request")
        if foreign:
            response = {"allowed": False, "reason": "window_out_of_scope"}
        else:
            response = dict(allowed=True, page=page, viewport=viewport,
                            controls=node["views"][viewport]["controls"],
                            views=len(node["views"]), same_page_scroll=node.get("same_page_scroll", False))
        print(json.dumps({"dispatch_id": request["dispatch_id"], "result": response}), flush=True)


if __name__ == "__main__":
    main()
