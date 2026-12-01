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


def reduce_events(events, damaged=False):
    report = dict(schema="android-ui-run/1", evidence_kind="offline_fixture",
                  pages=[], coverage=[], dispatches={}, errors=[], complete=False,
                  health="ready", business_rate="无可判定用例", failures=0)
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
        elif kind == "page":
            prior = next((p for p in report["pages"] if p["id"] == data["id"]), None)
            if prior:
                prior["min_depth"] = min(prior["min_depth"], data["min_depth"])
            else:
                report["pages"].append(data)
        elif kind == "coverage":
            report["coverage"].append(data)
        elif kind == "error":
            report["errors"].append(data)
        elif kind == "health":
            report["health"] = data["status"]
        elif kind == "finish":
            report["complete"] = data["complete"]
    report["operations"] = sum(d["intent"]["category"] != "cleanup" for d in report["dispatches"].values())
    report["cleanup_operations"] = sum(d["intent"]["category"] == "cleanup" for d in report["dispatches"].values())
    report["operation_categories"] = dict(Counter(d["intent"]["category"] for d in report["dispatches"].values()))
    latest = {}
    for row in report["coverage"]:
        key = (row.get("page"), row.get("viewport"), row.get("control"), row.get("item"))
        latest[key] = row
    report["frontier"] = [row for row in latest.values()
                          if row["status"] in {"discovered", "blocked", "not_run"}
                          and row.get("reason") not in {"cycle", "excluded_by_depth", "display_only"}]
    report["excluded_by_depth"] = [row for row in latest.values() if row.get("reason") == "excluded_by_depth"]
    pending = any(d["status"] != "completed" for d in report["dispatches"].values())
    report["failures"] = sum(c["status"] == "failed" for c in report["coverage"])
    if damaged:
        report["errors"].append({"reason": "journal_damaged"})
    if pending or report["errors"] or report["frontier"] or report["health"] == "quarantined":
        report["complete"] = False
    report["exit_code"] = 2 if not report["complete"] else 1 if report["failures"] else 0
    return report


def rebuild(path):
    """Always replay the canonical log; a stale checkpoint is only a cache."""
    events, damaged = [], False
    raw = Path(path).read_bytes()
    for line in raw.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            damaged = True
            break
        try:
            event = json.loads(line)
            if (event["event_seq"] != len(events) + 1 or
                    not isinstance(event["kind"], str) or not isinstance(event["data"], dict)):
                raise ValueError("event sequence")
            kind, data = event["kind"], event["data"]
            fields = {"start": set(), "intent": {"dispatch_id", "category"},
                      "terminal": {"dispatch_id", "status"}, "page": {"id", "min_depth"},
                      "coverage": {"status"}, "error": {"reason"}, "health": {"status"},
                      "finish": {"complete"}}
            if kind not in fields or not fields[kind] <= data.keys():
                raise ValueError("event shape")
            if kind in {"intent", "terminal"} and not isinstance(data["dispatch_id"], str):
                raise ValueError("dispatch identity")
            if kind == "start" and not set(data) <= {"schema", "package", "limits", "evidence_kind",
                                                   "evidence_notes", "task_sha256"}:
                raise ValueError("start fields")
            if kind == "start" and (data.get("schema", "android-ui-run/1") != "android-ui-run/1" or
                                    data.get("evidence_kind", "offline_fixture") not in
                                    {"offline_fixture", "admission_only"}):
                raise ValueError("start schema")
            if kind == "finish" and type(data["complete"]) is not bool:
                raise ValueError("finish state")
            if kind == "page" and (not isinstance(data["id"], str) or
                                    type(data["min_depth"]) is not int):
                raise ValueError("page identity")
            events.append(event)
        except (ValueError, KeyError, TypeError):
            damaged = True
            break
    try:
        return reduce_events(events, damaged)
    except (TypeError, KeyError, ValueError):
        return reduce_events([], True)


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
