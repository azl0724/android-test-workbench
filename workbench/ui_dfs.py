"""Depth-limited DFS over an admitted observation/dispatch adapter."""
import hashlib
import json
from .ui_transport import Halt


class Explorer:
    def __init__(self, transport, journal, depth, pages):
        self.transport, self.journal = transport, journal
        self.depth_limit, self.page_limit = depth, pages
        self.known, self.expanded = {}, {}
        self.dispatched = {}
        self.complete = True
        self.incomplete_count = 0
        self.active = []
        self.route = []
        self.window_allowed = True
        self.target_recovery_allowed = True

    def mark_incomplete(self):
        self.complete = False
        self.incomplete_count += 1

    def observe(self, op="observe", **args):
        if not self.window_allowed and (op in {"back", "tap", "scroll"} or
                                       op == "restart" and not self.target_recovery_allowed):
            raise Halt("window_out_of_scope")
        result = self.transport.request(op, **args)
        self.window_allowed = bool(result.get("allowed"))
        self.target_recovery_allowed = result.get("target_recovery_allowed", self.window_allowed)
        if not result.get("allowed"):
            raise Halt("window_out_of_scope")
        return result

    def record(self, snapshot, edge, status, reason, depth, dispatch_id=None, actual_target=None):
        if reason in {"navigation_reached", "known_expansion"} and actual_target is None:
            actual_target = edge["target"]  # Both paths already verified this destination.
        self.journal.append("coverage", record_type="control", page=snapshot["page"], viewport=snapshot["viewport"],
                            control=edge["id"], item=edge["item"], status=status,
                            reason=reason, depth=depth, path=list(self.active), dispatch_id=dispatch_id,
                            target=edge["target"], actual_target=actual_target)

    def viewport_record(self, snapshot, viewport, status, reason, depth, dispatch_id=None):
        # One durable record confirms the visit AND inventories its controls.
        # An interruption after this append must leave every unexecuted edge.
        inventory = {"inventory": snapshot["controls"]} if reason == "viewport_observed" else {}
        self.journal.append("coverage", record_type="viewport", page=snapshot["page"], viewport=viewport,
                            control="__viewport__", item="__viewport__", status=status,
                            reason=reason, depth=depth, path=list(self.active), dispatch_id=dispatch_id, **inventory)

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

    def restore(self, parent, restart_only=False):
        if self.window_allowed and not restart_only:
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
        # Archive an already accepted observation before checking whether more
        # work may start. This performs no transport I/O after the deadline.
        page = snapshot["page"]
        if page in self.active:
            return
        self.known[page] = min(depth, self.known.get(page, depth))
        self.journal.append("page", id=page, identity_version="synthetic-graph/1", min_depth=depth,
                            dispatch_id=self.transport.last_completed_dispatch,
                            viewport=snapshot["viewport"],
                            inventory=snapshot["controls"],
                            pending_viewports=(list(range(snapshot["viewport"] + 1, snapshot["views"]))
                                               if snapshot["same_page_scroll"] else []),
                            signature=hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest(),
                            path=[*self.active, page])
        self.active.append(page)
        remaining = self.depth_limit - depth
        try:
            scrolls = 0
            while True:
                if snapshot["same_page_scroll"]:
                    # Register every known in-domain viewport before any dispatch.
                    for viewport in range(snapshot["viewport"] + 1, snapshot["views"]):
                        self.viewport_record(snapshot, viewport, "not_run", "viewport_pending", depth)
                controls = sorted(snapshot["controls"], key=lambda c: (c["id"], c["item"]))
                for edge in controls:
                    status, reason = "discovered", "inventory"
                    if edge["kind"] == "display":
                        reason = "display_only"
                    elif edge["kind"] != "navigation":
                        status, reason = "blocked", "policy_unknown_or_write"
                    elif remaining == 0:
                        status, reason = "not_run", "excluded_by_depth"
                    self.record(snapshot, edge, status, reason, depth)
                self.transport.check_business()
                for edge in controls:
                    key = (page, snapshot["viewport"], edge["id"], edge["item"])
                    if edge["kind"] == "display":
                        self.record(snapshot, edge, "discovered", "display_only", depth)
                        continue
                    if edge["kind"] != "navigation":
                        self.record(snapshot, edge, "blocked", "policy_unknown_or_write", depth)
                        self.mark_incomplete()
                        continue
                    if remaining == 0:
                        self.record(snapshot, edge, "not_run", "excluded_by_depth", depth)
                        continue
                    if self.expanded.get(key, (-1, None))[0] >= remaining:
                        self.record(snapshot, edge, "operated", "known_expansion", depth, self.expanded[key][1])
                        continue
                    if edge["target"] in self.active:
                        self.record(snapshot, edge, "discovered", "cycle", depth)
                        continue
                    if len(self.known) >= self.page_limit and edge["target"] not in self.known:
                        self.record(snapshot, edge, "not_run", "page_limit", depth)
                        self.mark_incomplete()
                        raise Halt("page_limit")
                    fresh = self.observe()
                    if (fresh["page"], fresh["viewport"], fresh["controls"]) != (
                            page, snapshot["viewport"], snapshot["controls"]):
                        self.record(snapshot, edge, "blocked", "item_anchor_mismatch", depth)
                        self.mark_incomplete()
                        continue
                    revisit = key in self.dispatched
                    try:
                        child = self.observe("tap", edge=edge["id"], item=edge["item"],
                                             semantic_context=[page, snapshot["viewport"]],
                                             category="framework_revisit" if revisit else "user_action")
                    except Halt as exc:
                        if str(exc) != "window_out_of_scope":
                            raise
                        self.record(snapshot, edge, "blocked", "window_out_of_scope", depth)
                        self.mark_incomplete()
                        snapshot = self.restore(snapshot)
                        continue
                    self.dispatched[key] = self.transport.last_completed_dispatch
                    self.record(snapshot, edge, "operated", "click_completed", depth, self.dispatched[key],
                                actual_target=child["page"])
                    if child["page"] != edge["target"]:
                        self.record(snapshot, edge, "blocked", "destination_mismatch", depth,
                                    self.dispatched[key], actual_target=child["page"])
                        raise Halt("destination_mismatch")
                    self.record(snapshot, edge, "operated", "navigation_reached", depth, self.dispatched[key])
                    self.route.append((snapshot, edge))
                    branch_unavailable = False
                    incomplete_before = self.incomplete_count
                    try:
                        self.visit(child, depth + 1)
                        if self.incomplete_count == incomplete_before:
                            self.record(snapshot, edge, "operated", "expansion_completed", depth,
                                        self.dispatched[key], actual_target=child["page"])
                            self.expanded[key] = (remaining, self.dispatched[key])
                    except Halt as exc:
                        if str(exc) != "restore_unverified":
                            raise
                        branch_unavailable = True
                        self.mark_incomplete()
                        self.record(snapshot, edge, "blocked", "branch_restore_unverified", depth,
                                    self.dispatched[key])
                    finally:
                        self.route.pop()
                    snapshot = self.restore(snapshot, restart_only=branch_unavailable)
                if snapshot["viewport"] + 1 >= snapshot["views"]:
                    break
                if not snapshot["same_page_scroll"]:
                    # Unknown scroll can be a navigation, particularly at boundary.
                    self.journal.append("coverage", page=page, status="not_run",
                                        reason="excluded_by_depth" if remaining == 0 else "scroll_unconfirmed",
                                        depth=depth, path=list(self.active))
                    if remaining:
                        self.mark_incomplete()
                    break
                if scrolls >= 10:
                    self.viewport_record(snapshot, snapshot["viewport"] + 1,
                                         "not_run", "scroll_limit", depth)
                    self.mark_incomplete()
                    break
                snapshot = self.observe("scroll", viewport=snapshot["viewport"] + 1,
                                        semantic_context=[page, snapshot["viewport"]],
                                        category="user_action")
                if snapshot["page"] != page:
                    raise Halt("scroll_page_mismatch")
                self.viewport_record(snapshot, snapshot["viewport"], "observed", "viewport_observed", depth,
                                     self.transport.last_completed_dispatch)
                scrolls += 1
        finally:
            self.active.pop()

    def run(self, home, expected_anchor=None):
        try:
            initial = self.observe("restart", category="recovery")
            if initial["page"] != home or expected_anchor is not None and expected_anchor not in initial.get("anchors", []):
                raise Halt("home_anchor_mismatch")
            self.visit(initial, 1)
            self.transport.check_business()
        except Halt as exc:
            self.mark_incomplete()
            self.journal.append("error", reason=str(exc), frontier=list(self.active))
        return self.complete
