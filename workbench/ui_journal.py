"""Durable, replay-only S1 facts. No device imports or recovery side effects."""
import hashlib
import json
import os
import time
from collections import Counter
from pathlib import Path


def encoded(value):
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False) + "\n").encode()


def atomic(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".pending")
    with temporary.open("wb") as stream:
        stream.write(encoded(value))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def coverage_type(row):
    """Legacy inference uses the viewport event contract, never an ID alone."""
    if "record_type" in row:
        return row["record_type"]
    if (row.get("control") == row.get("item") == "__viewport__" and
            row.get("reason") in {"viewport_pending", "viewport_observed", "scroll_limit"}):
        return "viewport"
    return "control"


def matched_observation(dispatches, key, page, viewport):
    """Single admission gate for all page/viewport coverage confirmations."""
    dispatch = dispatches.get(key, {})
    intent, terminal = dispatch.get("intent", {}), dispatch.get("terminal", {})
    observation, receipt = terminal.get("observation", {}), terminal.get("receipt", {})
    source, action = intent.get("source"), intent.get("action", {})
    if source is not None and source != [receipt.get("source_page"), receipt.get("source_viewport")]:
        return False
    if intent.get("operation") == "tap" and (action.get("edge"), action.get("item")) != (
            receipt.get("edge"), receipt.get("item")):
        return False
    if intent.get("operation") == "scroll" and action.get("viewport") != viewport:
        return False
    return (dispatch.get("status") == "completed" and
            intent.get("operation") in {"restart", "observe", "tap", "back", "scroll"} and
            receipt.get("executed") is True and receipt.get("operation") == intent.get("operation") and
            observation.get("allowed") is True and observation.get("page") == page and
            type(viewport) is int and type(observation.get("viewport")) is int and
            observation.get("viewport") == viewport)


def reduce_events(events, damaged=False):
    report = dict(schema="android-ui-run/1", evidence_kind="offline_fixture",
                  pages=[], coverage=[], dispatches={}, errors=[], complete=False,
                  health="ready", business_rate="无可判定用例", failures=0, late_receipts=[], health_history=[])
    pending_viewports, observed_viewports = set(), set()
    expansions = {}
    navigations = set()
    visits = set()
    child_obligations = {}
    page_facts = {}  # Immutable facts by observation dispatch, not mutable page summaries.
    def edge_key(row):
        return (row.get("page"), row.get("viewport"), row.get("control"), row.get("item"), row.get("target"))
    def covered_inventory(row):
        return (row.get("reason") == "inventory" and type(row.get("depth")) is int and
                any(depth <= row["depth"] for depth, _ in expansions.get(edge_key(row), [])))
    def branch_pending(prefix):
        # A reached child remains work until its entire expansion has proof.
        # An operated row alone cannot discharge this recursive obligation.
        for row in child_obligations.values():
            path = row["path"]
            if path[:len(prefix)] == prefix and not any(
                    depth <= row["depth"] for depth, _ in expansions.get(edge_key(row), [])):
                return True
        last = {}
        for row in report["coverage"]:
            path = row.get("path", [])
            if path[:len(prefix)] == prefix:
                key = (coverage_type(row), edge_key(row), tuple(path), row.get("depth"))
                last[key] = row
        return any(row["status"] in {"discovered", "blocked", "not_run", "failed"} and
                   row.get("reason") not in {"cycle", "excluded_by_depth", "display_only"} and
                   not covered_inventory(row) for row in last.values())
    def inventory_rows(page, viewport, inventory, path, depth):
        for edge in inventory:
            reason, status = "inventory", "discovered"
            if edge["kind"] == "display":
                reason = "display_only"
            elif edge["kind"] != "navigation":
                reason, status = "policy_unknown_or_write", "blocked"
            elif depth >= report.get("limits", {}).get("max_depth", 4):
                reason, status = "excluded_by_depth", "not_run"
            yield dict(record_type="control", page=page, viewport=viewport,
                       control=edge["id"], item=edge["item"], target=edge["target"],
                       status=status, reason=reason, depth=depth, path=path, dispatch_id=None)
    def unconfirmed_scroll(observation, path, depth):
        if (type(observation.get("views")) is int and type(observation.get("viewport")) is int and
                observation["viewport"] + 1 < observation["views"] and
                observation.get("same_page_scroll") is False):
            report["coverage"].append(dict(page=observation["page"], status="not_run", path=path,
                depth=depth, reason="excluded_by_depth" if depth >= report.get("limits", {}).get("max_depth", 4)
                else "scroll_unconfirmed"))
    def metadata(observation):
        if (not isinstance(observation.get("controls"), list) or type(observation.get("viewport")) is not int or
                type(observation.get("views")) is not int or not 0 <= observation["viewport"] < observation["views"] or
                type(observation.get("same_page_scroll")) is not bool or
                not isinstance(observation.get("anchors"), list) or
                not all(isinstance(a, str) for a in observation["anchors"])):
            return None
        return dict(identity_version="synthetic-graph/1", inventory=observation["controls"],
                    signature=hashlib.sha256(json.dumps(observation, sort_keys=True).encode()).hexdigest(),
                    pending_viewports=list(range(observation["viewport"] + 1, observation["views"]))
                    if observation["same_page_scroll"] else [])
    for event in events:
        kind, data = event["kind"], event["data"]
        if kind == "start":
            report.update(data)
        elif kind == "intent":
            key = data["dispatch_id"]
            if key in report["dispatches"]:
                if report["dispatches"][key]["intent"] != data:
                    damaged = True
            else:
                report["dispatches"][key] = dict(intent=data, status="execution_unknown")
        elif kind == "terminal":
            row = report["dispatches"].get(data["dispatch_id"])
            if row is None or ("terminal" in row and row["terminal"] != data):
                damaged = True
            elif row is not None:
                row.update(status=data["status"], terminal=data)
        elif kind == "late_receipt":
            report["late_receipts"].append(data)
        elif kind == "page":
            page = data["id"]
            dispatch = report["dispatches"].get(data.get("dispatch_id"), {})
            terminal = dispatch.get("terminal", {})
            observation = terminal.get("observation", {})
            expected_metadata = metadata(observation)
            path = terminal.get("receipt", {}).get("destination_path")
            required = {"id", "min_depth", "viewport", "dispatch_id", "path", "inventory",
                        "identity_version", "signature", "pending_viewports"}
            # Validate the whole observation claim before changing any coverage,
            # visit, viewport, or summary. Sparse legacy rows remain insufficient.
            valid = (required <= data.keys() and
                     matched_observation(report["dispatches"], data.get("dispatch_id"), page, data.get("viewport")) and
                     isinstance(path, list) and bool(path) and all(isinstance(p, str) for p in path) and
                     path == data.get("path") and path[-1] == page and len(path) == data.get("min_depth") and
                     isinstance(data.get("inventory"), list) and observation.get("controls") == data["inventory"] and
                     all(isinstance(data.get(k), str) and data[k] for k in ("identity_version", "signature")) and
                     isinstance(data.get("pending_viewports"), list) and
                     all(type(v) is int and v >= 0 for v in data["pending_viewports"]))
            if "anchors" in observation:
                valid = valid and expected_metadata is not None and all(
                    data.get(k) == v for k,v in (expected_metadata or {}).items())
            elif type(observation.get("views")) is int and type(observation.get("same_page_scroll")) is bool:
                valid = valid and data.get("pending_viewports") == (
                    list(range(observation["viewport"] + 1, observation["views"]))
                    if observation["same_page_scroll"] else [])
            prior = next((p for p in report["pages"] if p["id"] == page), None)
            fact = {k:data[k] for k in required} if valid else None
            old_fact = page_facts.get(data.get("dispatch_id"))
            if old_fact is not None and fact != old_fact:
                valid = False
            if prior and prior.get("dispatch_id") == data.get("dispatch_id"):
                # Click-created placeholders may be enriched only where absent.
                # min_depth is a summary of multiple independent visits.
                valid = valid and all(prior[k] == data.get(k) for k in required - {"min_depth"} if k in prior)
            if not valid:
                damaged = True
                break  # A conflicting suffix never gets to discharge prefix work.
            if old_fact is not None:
                continue  # Exact duplicates are idempotent, including inventory.
            page_facts[data["dispatch_id"]] = dict(fact)
            report["coverage"].extend(inventory_rows(page, data["viewport"], data["inventory"], path, data["min_depth"]))
            unconfirmed_scroll(observation, path, data["min_depth"])
            visits.add(tuple(path))
            observed_viewports.add((page, data["viewport"]))
            pending_viewports.update((page, v) for v in data.get("pending_viewports", []))
            pending_viewports.difference_update(observed_viewports)
            prior = next((p for p in report["pages"] if p["id"] == data["id"]), None)
            if prior:
                if prior.get("dispatch_id") == data.get("dispatch_id"):
                    # Enrich the atomic click placeholder with its matching
                    # validated page, never with a different visit's metadata.
                    for name in ("identity_version", "signature", "inventory", "pending_viewports"):
                        if name in data:prior[name] = data[name]
                prior["min_depth"] = min(prior["min_depth"], data["min_depth"])
            else:
                report["pages"].append(dict(data))
        elif kind == "coverage":
            row_type = coverage_type(data)
            legacy_ambiguous = ("record_type" not in data and data.get("control") == data.get("item") == "__viewport__"
                                and data.get("status") == "observed")
            if data.get("reason") == "viewport_observed" or (row_type == "viewport" and
                    data.get("status") == "observed") or legacy_ambiguous:
                dispatch = report["dispatches"].get(data.get("dispatch_id"), {})
                intent, terminal = dispatch.get("intent", {}), dispatch.get("terminal", {})
                observation, receipt = terminal.get("observation", {}), terminal.get("receipt", {})
                source = intent.get("source")
                matched = (row_type == "viewport" and data.get("status") == "observed" and
                           data.get("reason") == "viewport_observed" and
                           matched_observation(report["dispatches"], data.get("dispatch_id"),
                                               data.get("page"), data.get("viewport")) and
                           data.get("control") == data.get("item") == "__viewport__" and
                           dispatch.get("status") == "completed" and intent.get("operation") == "scroll" and
                           isinstance(source, list) and len(source) == 2 and source[0] == data.get("page") and
                           intent.get("action", {}).get("viewport") == data.get("viewport") and
                           receipt.get("operation") == "scroll" and receipt.get("executed") is True and
                           [receipt.get("source_page"), receipt.get("source_viewport")] == source and
                           observation.get("allowed") is True and observation.get("page") == data.get("page") and
                           observation.get("viewport") == data.get("viewport"))
                if matched:
                    observed_viewports.add((data["page"], data["viewport"]))
                    pending_viewports.discard((data["page"], data["viewport"]))
                    # Global observation is not evidence of work on any other
                    # route. The worker records its actual stack, not the caller's
                    # requested path; depth is derived from that stack.
                    path = receipt.get("destination_path")
                    route_matches = (isinstance(path, list) and bool(path) and
                                     receipt.get("source_path") == path == data.get("path") and
                                     path[-1] == data["page"] and data.get("depth") == len(path))
                    inventory = data.get("inventory")
                    if not route_matches or not isinstance(inventory, list) or inventory != observation.get("controls"):
                        damaged = True
                        data = {**data, "status": "blocked", "reason": "viewport_inventory_unverified"}
                    else:
                        report["coverage"].extend(inventory_rows(data["page"], data["viewport"], inventory,
                                                               path, data["depth"]))
                else:
                    damaged = True
                    data = {**data, "status": "blocked", "reason": "viewport_evidence_missing"}
            if data["status"] == "operated" or data.get("reason") in {"click_completed", "navigation_reached", "known_expansion", "expansion_completed"}:
                dispatch = report["dispatches"].get(data.get("dispatch_id"))
                intent = dispatch["intent"] if dispatch else {}
                action = intent.get("action", {})
                terminal = dispatch.get("terminal", {}) if dispatch else {}
                observation = terminal.get("observation", {})
                receipt = terminal.get("receipt", {})
                matched_click = (dispatch and dispatch["status"] == "completed" and
                                 intent.get("operation") == "tap" and
                                 intent.get("source") == [data.get("page"), data.get("viewport")] and
                                 action.get("edge") == data.get("control") and action.get("item") == data.get("item") and
                                 receipt.get("executed") is True and receipt.get("operation") == "tap" and
                                 receipt.get("source_page") == data.get("page") and
                                 receipt.get("source_viewport") == data.get("viewport") and
                                 receipt.get("edge") == data.get("control") and receipt.get("item") == data.get("item"))
                reached = (observation.get("allowed") is True and observation.get("page") == data.get("target"))
                destination_consistent = (data.get("actual_target") is None or
                                          data.get("actual_target") == observation.get("page"))
                source_path = receipt.get("source_path")
                destination_path = receipt.get("destination_path")
                actual_depth = len(source_path) if isinstance(source_path, list) else None
                route_matches = (isinstance(source_path, list) and bool(source_path) and
                                 actual_depth < report.get("limits", {}).get("max_depth", 4) and
                                 source_path[-1] == data.get("page") and
                                 destination_path == source_path + [observation.get("page")])
                if data.get("reason") == "known_expansion":
                    route_matches = (route_matches and type(data.get("depth")) is int and
                                     data["depth"] < report.get("limits", {}).get("max_depth", 4) and
                                     len(data.get("path", [])) == data["depth"] and
                                     tuple(data.get("path", [])) in visits and
                                     (actual_depth, data.get("dispatch_id")) in expansions.get(edge_key(data), []) and
                                     actual_depth <= data["depth"])
                elif source_path is not None:
                    route_matches = (route_matches and source_path == data.get("path") and actual_depth == data.get("depth"))
                else:
                    # Old journal facts may prove a click, but not route expansion.
                    route_matches = False
                if data.get("reason") == "expansion_completed":
                    child_path = data.get("path", []) + [data.get("target")]
                    route_matches = (route_matches and data.get("dispatch_id") in navigations and
                        tuple(child_path) in visits and not branch_pending(child_path))
                if (data["status"] != "operated" or not matched_click or
                        not destination_consistent or not route_matches or
                        data.get("reason") in {"navigation_reached", "known_expansion", "expansion_completed"} and
                        (not reached or data.get("actual_target") != observation.get("page"))):
                    damaged = True
                    data = {**data, "status": "blocked", "reason": "operation_evidence_missing"}
                elif data.get("reason") in {"click_completed", "navigation_reached"} and reached:
                    # The durable completed click already contains the accepted
                    # destination observation. Archive it without another I/O or
                    # event gap; old journals gain the same conservative meaning.
                    already_archived = data["dispatch_id"] in child_obligations
                    child_obligations[data["dispatch_id"]] = data
                    child_page, viewport = observation["page"], observation.get("viewport")
                    inventory = observation.get("controls")
                    if (not matched_observation(report["dispatches"], data["dispatch_id"], child_page, viewport)
                            or not isinstance(inventory, list) or not all(
                                isinstance(e, dict) and set(e) == {"id", "item", "target", "kind"} and
                                all(isinstance(e[k], str) and e[k] for k in ("id", "item", "kind")) and
                                (e["target"] is None or isinstance(e["target"], str)) for e in inventory)
                            or "views" in observation and (type(observation["views"]) is not int or
                            not 0 <= viewport < observation["views"])
                            or type(observation.get("same_page_scroll", False)) is not bool
                            or observation.get("same_page_scroll") and "views" not in observation):
                        damaged = True
                    elif not already_archived:
                        report["coverage"].extend(inventory_rows(child_page, viewport, inventory,
                                                               destination_path, actual_depth + 1))
                        unconfirmed_scroll(observation, destination_path, actual_depth + 1)
                        # Legacy terminals omitted viewport counts: their later
                        # validated page event is still required for completion.
                        if "views" in observation:
                            visits.add(tuple(destination_path))
                        observed_viewports.add((child_page, viewport))
                        if observation.get("same_page_scroll"):
                            pending_viewports.update((child_page, v) for v in
                                                     range(viewport + 1, observation["views"]))
                            report["coverage"].extend(dict(record_type="viewport", page=child_page,
                                viewport=v, control="__viewport__", item="__viewport__", status="not_run",
                                reason="viewport_pending", path=destination_path, depth=actual_depth + 1)
                                for v in range(viewport + 1, observation["views"]))
                        pending_viewports.difference_update(observed_viewports)
                        prior = next((p for p in report["pages"] if p["id"] == child_page), None)
                        if prior:
                            prior["min_depth"] = min(prior["min_depth"], actual_depth + 1)
                        else:
                            page_record = dict(id=child_page, min_depth=actual_depth + 1,
                                viewport=viewport, dispatch_id=data["dispatch_id"], path=destination_path)
                            if "anchors" in observation:
                                complete_metadata = metadata(observation)
                                if complete_metadata is None:damaged = True
                                else:page_record.update(complete_metadata)
                            report["pages"].append(page_record)
                    if data.get("reason") == "navigation_reached":
                        navigations.add(data["dispatch_id"])
                elif data.get("reason") == "expansion_completed":
                    proof = (actual_depth, data["dispatch_id"])
                    if proof not in expansions.setdefault(edge_key(data), []):
                        expansions[edge_key(data)].append(proof)
            report["coverage"].append(data)
        elif kind == "error":
            report["errors"].append(data)
        elif kind == "health":
            report["health"] = data["status"]
            report["health_history"].append(data)
        elif kind == "finish":
            report["complete"] = data["complete"]
    report["operations"] = sum(d["intent"]["category"] != "cleanup" for d in report["dispatches"].values())
    report["cleanup_operations"] = sum(d["intent"]["category"] == "cleanup" for d in report["dispatches"].values())
    report["operation_categories"] = dict(Counter(d["intent"]["category"] for d in report["dispatches"].values()))
    latest = {}
    for row in report["coverage"]:
        key = (coverage_type(row), row.get("page"), row.get("viewport"), row.get("control"), row.get("item"),
               json.dumps(row.get("path", []), sort_keys=True), row.get("depth"))
        latest[key] = row
    report["frontier"] = [row for row in latest.values()
                          if row["status"] in {"discovered", "blocked", "not_run"}
                          and not covered_inventory(row)
                          and coverage_type(row) != "viewport"
                          and row.get("reason") not in {"cycle", "excluded_by_depth", "display_only"}]
    # Viewport coverage is monotone, not last-writer-wins. Route replay work
    # may remain after coverage was confirmed; it is not missing inventory.
    report["path_work"] = [row for row in latest.values() if coverage_type(row) == "viewport"
                           and row["status"] in {"discovered", "blocked", "not_run"}
                           and (row.get("page"), row.get("viewport")) in observed_viewports]
    # Reaching a child is not completing its inventory/expansion. Preserve the
    # route obligation even if interruption happens before the child's page.
    navigation_work = {}
    for row in child_obligations.values():
        if not any(
                depth <= row["depth"] for depth, _ in expansions.get(edge_key(row), [])):
            navigation_work[(edge_key(row), tuple(row["path"]), row["depth"])] = {
                **row, "status": "not_run", "reason": "expansion_pending"}
    report["path_work"].extend(navigation_work.values())
    for page, viewport in sorted(pending_viewports):
        if not any(c.get("page") == page and c.get("viewport") == viewport and coverage_type(c) == "viewport"
                   for c in report["frontier"]):
            report["frontier"].append(dict(record_type="viewport", page=page, viewport=viewport, control="__viewport__", item="__viewport__",
                                           status="not_run", reason="viewport_pending"))
    report["observed_viewports"] = [dict(page=p, viewport=v) for p, v in sorted(observed_viewports)]
    report["excluded_by_depth"] = [row for row in latest.values() if row.get("reason") == "excluded_by_depth"]
    pending = any(d["status"] != "completed" for d in report["dispatches"].values())
    report["failures"] = sum(c["status"] == "failed" for c in report["coverage"])
    if damaged:
        report["errors"].append({"reason": "journal_damaged"})
    if pending or report["errors"] or report["frontier"] or report["path_work"] or report["health"] == "quarantined":
        report["complete"] = False
    report["exit_code"] = 2 if not report["complete"] else 1 if report["failures"] else 0
    return report


def rebuild(path):
    """Validate the recorded checkpoint prefix, then replay a typed valid prefix."""
    events, damaged = [], False
    raw = Path(path).read_bytes()
    checkpoint = Path(path).with_name("checkpoint.json")
    checkpoint_seq = checkpoint_offset = None
    if checkpoint.exists():
        try:
            cp = json.loads(checkpoint.read_bytes())
            checkpoint_offset, checkpoint_seq = cp["offset"], cp["event_seq"]
            if (type(checkpoint_offset) is not int or type(checkpoint_seq) is not int or
                    not 0 <= checkpoint_offset <= len(raw) or checkpoint_seq < 0 or
                    checkpoint_offset and raw[checkpoint_offset - 1:checkpoint_offset] != b"\n" or
                    hashlib.sha256(raw[:checkpoint_offset]).hexdigest() != cp["prefix_sha256"]):
                raise ValueError("checkpoint mismatch")
        except (ValueError, TypeError, KeyError):
            damaged = True
    offset = 0
    for line in raw.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            damaged = True
            break
        try:
            event = json.loads(line)
            if (type(event["event_seq"]) is not int or event["event_seq"] != len(events) + 1 or
                    not isinstance(event["kind"], str) or not isinstance(event["data"], dict)):
                raise ValueError("event sequence")
            kind, data = event["kind"], event["data"]
            fields = {"start": {"package"}, "intent": {"dispatch_id", "category"},
                      "terminal": {"dispatch_id", "status"}, "page": {"id", "min_depth"},
                      "coverage": {"status"}, "error": {"reason"}, "health": {"status"},
                      "finish": {"complete"}, "business_finish": {"complete"},
                      "late_receipt": {"dispatch_id", "reason"}}
            if kind not in fields or not fields[kind] <= data.keys():
                raise ValueError("event shape")
            if kind in {"intent", "terminal"} and not isinstance(data["dispatch_id"], str):
                raise ValueError("dispatch identity")
            if kind == "intent" and "action" in data and not isinstance(data["action"], dict):
                raise ValueError("action fields")
            if kind == "terminal" and "observation" in data and not isinstance(data["observation"], dict):
                raise ValueError("observation fields")
            if kind == "terminal" and "receipt" in data and not isinstance(data["receipt"], dict):
                raise ValueError("receipt fields")
            if kind == "late_receipt" and not all(isinstance(data[k], str) for k in ("dispatch_id", "reason")):
                raise ValueError("late receipt fields")
            if not events and kind != "start" or events and kind == "start" or any(e["kind"] == "finish" for e in events):
                raise ValueError("run lifecycle")
            if kind == "intent" and data["category"] not in {"user_action", "observation", "framework_revisit", "recovery", "cleanup"}:
                raise ValueError("dispatch category")
            if kind == "terminal" and data["status"] not in {"completed", "not_sent_deadline", "execution_unknown"}:
                raise ValueError("terminal status")
            if kind in {"page", "coverage"}:
                if "path" in data and (not isinstance(data["path"], list) or
                                        not all(isinstance(p, str) for p in data["path"])):
                    raise ValueError("inventory path")
                if "inventory" in data and (not isinstance(data["inventory"], list) or
                        not all(isinstance(e, dict) and set(e) == {"id", "item", "target", "kind"} and
                                all(isinstance(e[k], str) and e[k] for k in ("id", "item", "kind")) and
                                (e["target"] is None or isinstance(e["target"], str))
                                for e in data["inventory"])):
                    raise ValueError("viewport inventory fields")
            if kind == "coverage":
                if data.get("record_type", "control") not in {"control", "viewport"}:
                    raise ValueError("coverage record type")
                if data.get("record_type") == "viewport" and (
                        data.get("control") != "__viewport__" or data.get("item") != "__viewport__" or
                        data.get("reason") not in {"viewport_pending", "viewport_observed", "scroll_limit"} or
                        type(data.get("viewport")) is not int or data["viewport"] < 0):
                    raise ValueError("viewport record contract")
                if "path" in data and (not isinstance(data["path"], list) or
                                        not all(isinstance(p, str) for p in data["path"])):
                    raise ValueError("coverage path")
                if "depth" in data and (type(data["depth"]) is not int or data["depth"] < 1):
                    raise ValueError("coverage depth")
                if data["status"] not in {"discovered", "operated", "observed", "blocked", "not_run", "failed"}:
                    raise ValueError("coverage status")
                for name in ("page", "control", "item", "reason"):
                    if name in data and not isinstance(data[name], str):
                        raise ValueError("coverage text field")
                if "viewport" in data and (type(data["viewport"]) is not int or data["viewport"] < 0):
                    raise ValueError("viewport")
                if "dispatch_id" in data and data["dispatch_id"] is not None and not isinstance(data["dispatch_id"], str):
                    raise ValueError("coverage dispatch")
                if (data["status"] == "operated" or data.get("reason") in
                        {"click_completed", "navigation_reached", "known_expansion", "expansion_completed"}) and (not all(isinstance(data.get(k), str) and data[k]
                        for k in ("page", "control", "item", "target", "dispatch_id")) or
                        type(data.get("viewport")) is not int):
                    raise ValueError("operated provenance fields")
                if (data.get("reason") == "viewport_observed" or
                        data.get("control") == "__viewport__" and data["status"] == "observed") and (
                        not all(isinstance(data.get(k), str) and data[k]
                                for k in ("page", "control", "item", "dispatch_id")) or
                        type(data.get("viewport")) is not int):
                    raise ValueError("viewport provenance fields")
                if data.get("reason") in {"navigation_reached", "known_expansion", "expansion_completed"} and (
                        not isinstance(data.get("actual_target"), str) or not data["actual_target"]):
                    raise ValueError("destination provenance fields")
            if kind == "health" and data["status"] not in {"ready", "finished", "quarantined"}:
                raise ValueError("health status")
            if kind == "error" and not isinstance(data["reason"], str):
                raise ValueError("error reason")
            if kind == "start" and not set(data) <= {"schema", "package", "limits", "evidence_kind",
                                                   "evidence_notes", "task_sha256"}:
                raise ValueError("start fields")
            if kind == "start" and (not isinstance(data["package"], str) or not data["package"]):
                raise ValueError("start package")
            if kind == "start" and "limits" in data and (not isinstance(data["limits"], dict) or
                    "max_depth" in data["limits"] and (type(data["limits"]["max_depth"]) is not int or
                    not 1 <= data["limits"]["max_depth"] <= 4)):
                raise ValueError("start depth limit")
            if kind == "start" and (data.get("schema", "android-ui-run/1") != "android-ui-run/1" or
                                    data.get("evidence_kind", "offline_fixture") not in
                                    {"offline_fixture", "admission_only"}):
                raise ValueError("start schema")
            if kind in {"finish", "business_finish"} and type(data["complete"]) is not bool:
                raise ValueError("finish state")
            if kind == "page" and (not isinstance(data["id"], str) or
                                    type(data["min_depth"]) is not int):
                raise ValueError("page identity")
            if kind == "page" and ("viewport" in data and type(data["viewport"]) is not int or
                    "pending_viewports" in data and (not isinstance(data["pending_viewports"], list) or
                    not all(type(v) is int and v >= 0 for v in data["pending_viewports"]))):
                raise ValueError("page viewport inventory")
            if kind == "page" and ("viewport" in data or "pending_viewports" in data) and (
                    type(data.get("viewport")) is not int or data["viewport"] < 0 or
                    not isinstance(data.get("dispatch_id"), str) or not data["dispatch_id"]):
                raise ValueError("page observation provenance fields")
            events.append(event)
            offset += len(line)
            if checkpoint_offset == offset and checkpoint_seq != len(events):
                damaged = True
        except (ValueError, KeyError, TypeError):
            damaged = True
            break
    if not events or events[0]["kind"] != "start" or events[-1]["kind"] != "finish":
        damaged = True
    report = reduce_events(events, damaged)
    if report["complete"] and not report["pages"]:
        report["complete"], report["exit_code"] = False, 2
        report["errors"].append({"reason": "missing_inventory"})
    return report


class Journal:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.path = self.directory / "journal.jsonl"
        self.stream = self.path.open("xb")
        self.seq = 0
        self.digest = hashlib.sha256()
        self.offset = 0

    def append(self, kind, *, sync_delay=0, **data):
        row = encoded(dict(event_seq=self.seq + 1, kind=kind, data=data))
        self.stream.write(row)
        self.stream.flush()
        if sync_delay:
            time.sleep(sync_delay)  # synthetic fixture fault: block durable-intent flush
        os.fsync(self.stream.fileno())
        self.seq += 1
        self.offset += len(row)
        self.digest.update(row)
        atomic(self.directory / "checkpoint.json", dict(event_seq=self.seq,
               offset=self.offset, prefix_sha256=self.digest.hexdigest()))

    def close(self):
        self.stream.close()

    def publish(self):
        report = rebuild(self.path)
        atomic(self.directory / "ui-run.json", report)
        files = {}
        for name in ("journal.jsonl", "checkpoint.json", "ui-run.json"):
            path = self.directory / name
            if path.exists():
                raw = path.read_bytes()
                files[name] = dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        atomic(self.directory / "manifest.json", dict(schema=1, files=files))
        return report
