"""S1 command routing, fail-closed admission, and synthetic fixture execution."""
import hashlib
import json
import math
from pathlib import Path
import re
from uuid import uuid4

from .ui_dfs import Explorer
from .ui_journal import Journal
from .ui_transport import FixtureTransport, Halt


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "duplicate JSON key")
            result[key] = value
        return result
    return json.loads(Path(path).read_text(), object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite JSON")))


def configuration(args):
    require(args.strategy == "dfs-v1", "new configuration requires explicit --strategy dfs-v1")
    config = read_json(args.task_config) if args.task_config else {}
    require(isinstance(config, dict), "task must be an object")
    require(set(config) <= {"schema", "task_id", "strategy", "package", "start", "data_scope",
                           "authorization_ref", "driver_profile_ref", "permissions", "agreements",
                           "limits", "completion"}, "unknown task field")
    require(config.get("schema", "android-ui-task/1") == "android-ui-task/1", "task schema")
    require(args.strategy == "dfs-v1", "new configuration requires explicit --strategy dfs-v1")
    require(not args.rules and not args.check_saved_item and not args.serial and args.repeats == 1,
            "S1 accepts only single offline read-only exploration")
    require(config.get("data_scope", "read_only") == "read_only", "S1 is read_only")
    require(config.get("permissions", []) == [] and config.get("agreements", []) == [], "S2 interaction requested")
    require(config.get("completion", {"kind": "bounded_navigation_frontier_exhausted"}) ==
            {"kind": "bounded_navigation_frontier_exhausted"}, "unsupported completion condition")
    require("task_id" not in config or isinstance(config["task_id"], str) and
            re.fullmatch(r"[A-Za-z0-9_-]{1,80}", config["task_id"]), "task identity")
    for key in ("strategy", "package"):
        require(key not in config or config[key] == getattr(args, key), "CLI/config conflict: " + key)
    limits = config.get("limits", {})
    require(isinstance(limits, dict) and set(limits) <= {"max_depth", "max_pages", "max_seconds", "max_actions"},
            "unknown limit")
    values = {}
    for key, default, low, high in [("max_depth", 4, 1, 4), ("max_pages", 50, 1, 500),
                                  ("max_seconds", 900, 0.001, 86400), ("max_actions", 500, 1, 10000)]:
        cli = getattr(args, key)
        require(cli is None or key not in limits or cli == limits[key], "CLI/config conflict: " + key)
        value = cli if cli is not None else limits.get(key, default)
        require(type(value) in (int, float) and math.isfinite(value) and low <= value <= high,
                "invalid limit: " + key)
        require(key == "max_seconds" or type(value) is int, "integer limit required")
        values[key] = value
    require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+", args.package), "invalid package")
    return config, values


def validate_fixture(graph):
    require(isinstance(graph, dict) and set(graph) <= {"schema", "home", "pages", "faults"}, "fixture fields")
    require(graph.get("schema") == "synthetic-ui/1", "only synthetic-ui/1 admitted")
    pages = graph.get("pages")
    require(isinstance(pages, dict) and 0 < len(pages) <= 500 and graph.get("home") in pages, "fixture pages")
    identifier = lambda s: isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", s)
    for name, page in pages.items():
        require(identifier(name) and isinstance(page, dict), "fixture identity")
        require(set(page) <= {"views", "same_page_scroll", "foreign", "anchors"}, "page fields")
        require(isinstance(page.get("anchors", []), list) and all(isinstance(v, str) and
                re.fullmatch(r"[A-Za-z0-9_.:/-]{1,100}", v) for v in page.get("anchors", [])), "page anchors")
        require(type(page.get("same_page_scroll", False)) is bool and type(page.get("foreign", False)) is bool,
                "page flags")
        views = page.get("views")
        require(isinstance(views, list) and 0 < len(views) <= 12, "fixture view count")
        for view in views:
            require(isinstance(view, dict) and set(view) == {"controls"}, "view fields")
            controls = view["controls"]
            require(isinstance(controls, list) and len(controls) <= 100, "controls")
            keys = set()
            for edge in controls:
                require(isinstance(edge, dict) and set(edge) == {"id", "item", "kind", "target"}, "control fields")
                require(identifier(edge["id"]) and identifier(edge["item"]) and edge["target"] in pages,
                        "control identity")
                require(edge["kind"] in {"navigation", "write", "unknown", "display"}, "control kind")
                require(edge["id"] not in keys, "ambiguous selector in viewport")
                keys.add(edge["id"])
    faults = graph.get("faults", {})
    require(isinstance(faults, dict) and set(faults) <= {
        "hang_request", "hang_cleanup", "cross_deadline_request", "queue_cross_request",
        "foreign_request", "back_to_top", "change_item_after_back", "change_item_page",
        "deny_target_recovery"}, "unknown fixture fault")
    for key, value in faults.items():
        if key == "change_item_page":
            require(value in pages, "fault page")
            continue
        require(type(value) is bool if key in {"hang_cleanup", "back_to_top", "change_item_after_back", "deny_target_recovery"}
                else type(value) is int and 1 <= value <= 10000, "invalid fault")
    return graph


def check_output(path):
    root = Path(__file__).resolve().parents[1]
    require(not any(path.resolve().is_relative_to(root / p) for p in ("references", "docs/acceptance")),
            "protected output directory")


def execute_ui(args):
    config, limits = configuration(args)
    check_output(args.output)
    root = args.output / ("ui-" + uuid4().hex)
    root.mkdir(parents=True, exist_ok=False)
    journal = Journal(root)
    transport = None
    try:
        journal.append("start", package=args.package, limits=limits,
                       evidence_kind="offline_fixture" if args.ui_fixture else "admission_only",
                       evidence_notes=["No PNG/XML capture: only admitted synthetic structured observations"],
                       task_sha256=hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest())
        if not args.ui_fixture:
            journal.append("error", reason="driver_lifecycle_unverified", session_create_calls=0)
            journal.append("finish", complete=False)
        else:
            # A fixture flag grants no Android privileges; only this isolated process is supported.
            graph = validate_fixture(read_json(args.ui_fixture))
            require(config.get("authorization_ref", "APPROVED_FIXTURE_SCOPE") == "APPROVED_FIXTURE_SCOPE",
                    "fixture authorization reference")
            require(config.get("driver_profile_ref", "APPROVED_DRIVER_PROFILE") == "APPROVED_DRIVER_PROFILE",
                    "unrecognized fixture profile")
            expected_anchor = None
            if "start" in config:
                start = config["start"]
                require(isinstance(start, dict) and set(start) == {"anchor"} and
                        isinstance(start["anchor"], dict) and set(start["anchor"]) == {"id"} and
                        isinstance(start["anchor"]["id"], str), "fixture home anchor")
                expected_anchor = start["anchor"]["id"]
            # Copy validated synthetic data, eliminating input-file replacement during execution.
            fixture = root / "fixture.json"
            fixture.write_text(json.dumps(graph, sort_keys=True))
            transport = FixtureTransport(fixture, journal, limits["max_seconds"], limits["max_actions"],
                                         graph.get("faults"))
            explorer = Explorer(transport, journal, limits["max_depth"], limits["max_pages"])
            complete = explorer.run(graph["home"], expected_anchor)
            if complete:
                try:
                    transport.check_business()
                    journal.append("business_finish", complete=True)
                    transport.check_business()
                except Halt:
                    complete = False
                    journal.append("error", reason="time_limit")
            transport.close()
            transport = None
            journal.append("finish", complete=complete)
    except (Exception, KeyboardInterrupt) as exc:
        # Avoid exporting arbitrary exception messages (paths or input contents).
        try:
            journal.append("error", reason="run_interrupted" if isinstance(exc, KeyboardInterrupt) else type(exc).__name__)
        finally:
            if transport is not None:
                transport.close()
                transport = None
        journal.append("finish", complete=False)
    finally:
        journal.close()
    report = journal.publish()
    return report["exit_code"], root
