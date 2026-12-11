"""DFS adapter over an already admitted, owned Appium session.

Session creation and SDK/device admission remain the caller's responsibility.
No ADB UI, global source, implicit writes, scrolling or foreign-window recovery.
"""
from urllib.parse import quote
from .ui_elements import fingerprint
from .driver_errors import Halt
from .observed_trace import ObservedTrace


class AndroidExplorerTransport:
    identity_version = "package-elements/1"

    def __init__(self, http, observer, journal):
        self.http, self.observer, self.journal = http, observer, journal
        self.sequence = 0
        self.last_completed_dispatch = None
        self.last_completed_command = None

    def check_business(self):
        self.http.check_business()

    def request(self, op, category="observation", semantic_context=None, **action):
        self.last_completed_dispatch = None
        self.last_completed_command = None
        if op not in {"observe", "restart", "tap", "back"}:
            raise Halt("unsupported_real_operation")
        if (op == "tap" and (set(action) != {"edge", "item"} or
                             not all(isinstance(v, str) and v for v in action.values())) or
                op != "tap" and action):
            raise Halt("unexpected_action_context")
        self.check_business()
        source, source_links, element = None, None, None
        if op in {"tap", "back"}:
            source = self.observer.snapshot()
            source_links = self.observer.last_links
            context = [source["page"], source["viewport"]]
            if semantic_context is not None and semantic_context != context:
                raise Halt("item_anchor_mismatch")
            semantic_context = context
            if op == "tap":
                element = self.observer.elements.get(action.get("edge"))
                if (not element or element["item"] != action.get("item") or
                        element["kind"] != "navigation" or element["selector"] is None):
                    raise Halt("action_not_admitted")
        elif action or semantic_context is not None:
            raise Halt("unexpected_action_context")
        self.sequence += 1
        key = "semantic-" + str(self.sequence)
        intent = dict(dispatch_id=key, layer="semantic", reserved=0, operation=op, category=category,
                      source=semantic_context, action=action, package=self.observer.package,
                      session=fingerprint(self.observer.session.split("/")[2]))
        self.journal.append("intent", **intent)
        command = None
        trace = getattr(self.observer, 'trace', None)
        # Fresh and local to this semantic action. A prior click or a
        # subsequent observation must never supply a missing dispatch ID.
        delivery = {}
        evidence = {'delivery': delivery} if isinstance(trace, ObservedTrace) else {}
        try:
            if op == "restart":
                response = self.http.request("POST", self.observer.session + "/appium/device/activate_app",
                                  {"appId": self.observer.package}, category="recovery")
            elif op == "tap":
                self.observer.guard()
                response = self.http.request("POST", self.observer.session + "/element/" + quote(element["element"], safe="") +
                                  "/click", {}, category=category, **evidence)
            elif op == "back":
                self.observer.guard()
                response = self.http.request("POST", self.observer.session + "/back", {},
                                             category="user_action" if category == "user_action" else "recovery", **evidence)
            if op != "observe":
                if not isinstance(response, dict) or "value" not in response or response["value"] is not None:
                    raise Halt("action_acknowledgement_missing")
                command = self.http.last_completed_dispatch
                if trace is not None and op in ('tap', 'back'):
                    trace.acknowledged(op, key, command)
            if op == "restart":
                self.observer.wait_target()
            destination = self.observer.snapshot()
            links = dict(source=source_links, command=command, destination=self.observer.last_links)
            receipt = dict(operation=op, source_page=source["page"] if source else destination["page"],
                           source_viewport=source["viewport"] if source else 0,
                           edge=action.get("edge"), item=action.get("item"), executed=True)
            self.journal.append("terminal", dispatch_id=key, status="completed", receipt=receipt,
                                observation={k:destination[k] for k in ("allowed", "page", "viewport")}, http_links=links)
            self.last_completed_dispatch = key
            self.last_completed_command = command
            return destination
        except BaseException:
            if command is None and delivery.get('downstream_write') == 'complete':
                trace.unconfirmed(op, key, delivery)
            self.journal.append("terminal", dispatch_id=key, status="execution_unknown")
            raise
