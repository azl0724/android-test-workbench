"""Depth-limited DFS over an admitted observation/dispatch adapter."""
import hashlib
import json
from .ui_transport import Halt


class Explorer:
    def __init__(self, transport, journal, depth, pages):
        self.transport, self.journal = transport, journal
        self.depth_limit, self.page_limit = depth, pages
        self.known, self.expanded = {}, {}
        self.complete = True
        self.active = []
        self.route = []

    def observe(self, op="observe", **args):
        result = self.transport.request(op, **args)
        if not result.get("allowed"):
            raise Halt("window_out_of_scope")
        return result

    def record(self, snapshot, edge, status, reason, depth):
        self.journal.append("coverage", page=snapshot["page"], viewport=snapshot["viewport"],
                            control=edge["id"], item=edge["item"], status=status,
                            reason=reason, depth=depth, path=list(self.active))

    def align(self, current, parent):
        if current["page"] != parent["page"]:
            raise Halt("parent_mismatch")
        if current["viewport"] != parent["viewport"]:
            if not current["same_page_scroll"]:
                raise Halt("viewport_mismatch")
            current = self.observe("scroll", viewport=parent["viewport"], category="recovery")
        # Resource ID alone is not an item identity.
        # Revalidate policy/target as well as item identity on recovery paths.
        anchors = lambda s: s["controls"]
        if (current["page"], current["viewport"], anchors(current)) != (
                parent["page"], parent["viewport"], anchors(parent)):
            raise Halt("item_anchor_mismatch")
        return current

    def restore(self, parent):
        try:
            return self.align(self.observe("back", category="recovery"), parent)
        except Halt as exc:
            if str(exc) not in {"parent_mismatch", "viewport_mismatch", "item_anchor_mismatch", "window_out_of_scope"}:
                raise
        for _ in range(2):
            current = self.observe("restart", category="recovery")
            try:
                for source, edge in self.route:
                    current = self.align(current, source)
                    current = self.observe("tap", edge=edge["id"], item=edge["item"], category="recovery",
                                           semantic_context=[source["page"], source["viewport"]])
                    if current["page"] != edge["target"]:
                        raise Halt("parent_mismatch")
                return self.align(current, parent)
            except Halt as exc:
                if str(exc) not in {"parent_mismatch", "viewport_mismatch", "item_anchor_mismatch"}:
                    raise
        raise Halt("restore_unverified")

    def visit(self, snapshot, depth):
        page = snapshot["page"]
        if page in self.active:
            return
        self.known[page] = min(depth, self.known.get(page, depth))
        self.journal.append("page", id=page, identity_version="synthetic-graph/1", min_depth=depth,
                            signature=hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest(),
                            path=[*self.active, page])
        self.active.append(page)
        remaining = self.depth_limit - depth
        try:
            scrolls = 0
            while True:
                controls = sorted(snapshot["controls"], key=lambda c: (c["id"], c["item"]))
                for edge in controls:
                    self.record(snapshot, edge, "discovered", "inventory", depth)
                for edge in controls:
                    key = (page, snapshot["viewport"], edge["id"], edge["item"])
                    if edge["kind"] == "display":
                        self.record(snapshot, edge, "discovered", "display_only", depth)
                        continue
                    if edge["kind"] != "navigation":
                        self.record(snapshot, edge, "blocked", "policy_unknown_or_write", depth)
                        self.complete = False
                        continue
                    if remaining == 0:
                        self.record(snapshot, edge, "not_run", "excluded_by_depth", depth)
                        continue
                    if self.expanded.get(key, -1) >= remaining:
                        self.record(snapshot, edge, "operated", "known_expansion", depth)
                        continue
                    if edge["target"] in self.active:
                        self.record(snapshot, edge, "discovered", "cycle", depth)
                        self.expanded[key] = remaining
                        continue
                    if len(self.known) >= self.page_limit and edge["target"] not in self.known:
                        self.record(snapshot, edge, "not_run", "page_limit", depth)
                        self.complete = False
                        raise Halt("page_limit")
                    fresh = self.observe()
                    if (fresh["page"], fresh["viewport"], fresh["controls"]) != (
                            page, snapshot["viewport"], snapshot["controls"]):
                        self.record(snapshot, edge, "blocked", "item_anchor_mismatch", depth)
                        self.complete = False
                        continue
                    revisit = key in self.expanded
                    try:
                        child = self.observe("tap", edge=edge["id"], item=edge["item"],
                                             semantic_context=[page, snapshot["viewport"]],
                                             category="framework_revisit" if revisit else "user_action")
                    except Halt as exc:
                        if str(exc) != "window_out_of_scope":
                            raise
                        self.record(snapshot, edge, "blocked", "window_out_of_scope", depth)
                        self.complete = False
                        snapshot = self.restore(snapshot)
                        continue
                    self.record(snapshot, edge, "operated", "navigation_reached", depth)
                    if child["page"] != edge["target"]:
                        raise Halt("destination_mismatch")
                    self.expanded[key] = remaining
                    self.route.append((snapshot, edge))
                    try:
                        self.visit(child, depth + 1)
                    finally:
                        self.route.pop()
                    snapshot = self.restore(snapshot)
                if snapshot["viewport"] + 1 >= snapshot["views"]:
                    break
                if not snapshot["same_page_scroll"] or scrolls >= 10:
                    # Unknown scroll can be a navigation, particularly at boundary.
                    self.journal.append("coverage", page=page, status="not_run",
                                        reason="excluded_by_depth" if remaining == 0 else "scroll_unconfirmed",
                                        depth=depth, path=list(self.active))
                    if remaining:
                        self.complete = False
                    break
                snapshot = self.observe("scroll", viewport=snapshot["viewport"] + 1,
                                        category="user_action")
                if snapshot["page"] != page:
                    raise Halt("scroll_page_mismatch")
                scrolls += 1
        finally:
            self.active.pop()

    def run(self, home):
        try:
            initial = self.observe("restart", category="recovery")
            if initial["page"] != home:
                raise Halt("home_anchor_mismatch")
            self.visit(initial, 1)
        except Halt as exc:
            self.complete = False
            self.journal.append("error", reason=str(exc), frontier=list(self.active))
        return self.complete
