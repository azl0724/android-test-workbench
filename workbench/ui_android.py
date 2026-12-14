"""DFS adapter over an already admitted, owned Appium session.

Session creation and SDK/device admission remain the caller's responsibility.
No ADB UI, global source, implicit writes, scrolling or foreign-window recovery.
"""
from urllib.parse import quote
from .ui_elements import fingerprint
from .driver_errors import Halt
from .observed_trace import ObservedTrace
from .ui_http import DeadlineHTTP


class AndroidExplorerTransport:
    identity_version = "package-elements/1"

    def __init__(self, http, observer, journal, *, once=False):
        self.once = once
        self.http, self.observer, self.journal = http, observer, journal
        self.sequence = 0
        self.last_completed_dispatch = None
        self.last_completed_command = None

    def check_business(self):
        self.http.check_business()

    def request(self, op, category="observation", semantic_context=None, *, selected_target=None,
                selector_digest=None, **action):
        self.last_completed_dispatch = None
        self.last_completed_command = None
        if op == 'restart' and isinstance(getattr(self.observer,'trace',None), ObservedTrace):
            raise Halt('driver_observed_restart_forbidden')
        if op not in {"observe", "restart", "tap", "back"}:
            raise Halt("unsupported_real_operation")
        if (op == "tap" and (set(action) != {"edge", "item"} or
                             not all(isinstance(v, str) and v for v in action.values())) or
                op != "tap" and action):
            raise Halt("unexpected_action_context")
        self.check_business()
        source, source_links, element = None, None, None
        if op in {"tap", "back"}:
            if self.once and op == "tap":
                if selected_target is None or semantic_context is None or self.sequence != 0:
                    raise Halt("driver_selection_boundary")
                source = self.observer.confirm_selection()
            else:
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
                if selected_target is not None and selected_target!=(self.observer.session,element["element"]):
                    raise Halt("driver_observed_element_changed")
        elif action or semantic_context is not None:
            raise Halt("unexpected_action_context")
        self.sequence += 1
        key = "semantic-" + str(self.sequence)
        intent = dict(dispatch_id=key, layer="semantic", reserved=0, operation=op, category=category,
                      source=semantic_context, action=action, package=self.observer.package,
                      session=fingerprint(self.observer.session.split("/")[2]))
        trace = getattr(self.observer, 'trace', None)
        if isinstance(trace,ObservedTrace) and trace.scope:
            trace.check(self.observer)
            if self.http is not self.observer.http:
                raise Halt('driver_observed_scope_changed')
        cursor=(self.journal.navigation_cursor() if isinstance(trace,ObservedTrace) and
                callable(getattr(self.journal,'navigation_cursor',None)) else None)
        command = None
        # Fresh and local to this semantic action. A prior click or a
        # subsequent observation must never supply a missing dispatch ID.
        delivery = {}
        evidence = {'delivery': delivery} if isinstance(trace, ObservedTrace) else {}
        calling=False
        registered=False
        try:
            self.journal.append("intent", **intent)
            registered=True
            if op == "restart":
                response = self.http.request("POST", self.observer.session + "/appium/device/activate_app",
                                  {"appId": self.observer.package}, category="recovery")
            elif op == "tap":
                self.observer.guard()
                calling=True
                response = self.http.request("POST", self.observer.session + "/element/" + quote(element["element"], safe="") +
                                  "/click", {}, category=category, **evidence)
            elif op == "back":
                self.observer.guard()
                calling=True
                response = self.http.request("POST", self.observer.session + "/back", {},
                                             category="user_action" if category == "user_action" else "recovery", **evidence)
            if op != "observe":
                if not isinstance(response, dict) or "value" not in response or response["value"] is not None:
                    raise Halt("action_acknowledgement_missing")
                command = self.http.last_completed_dispatch
                if trace is not None and op in ('tap', 'back'):
                    trace.acknowledged(op, key, command)
                    if op == 'tap' and selected_target is not None and isinstance(trace, ObservedTrace):
                        trace.pending['selector_sha256'] = selector_digest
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
        except BaseException as first:
            if not registered and not (cursor is not None and
                    self.journal.seq==cursor[1]+1):
                raise
            if evidence and op in ('tap','back') and (not calling or
                    type(self.http) is DeadlineHTTP and 'downstream_write' not in delivery):
                delivery['downstream_write']='not_sent'
            def note(phase,error):
                first.driver_cleanup_errors=getattr(first,'driver_cleanup_errors',[])+[
                    dict(phase=phase,type=type(error).__name__,reason=phase+'_failed')]
            if evidence and op in ('tap','back') and not any(
                    e.get('semantic_dispatch_id')==key for e in trace.events):
                confirmed=False
                if cursor is not None and delivery.get('inner_acknowledged') is True:
                    try:
                        confirmed=self.journal.confirmed_navigation(cursor,key,intent['session'],op,
                            delivery.get('dispatch_id'),fingerprint(element['element']) if op=='tap' else None) is True
                    except BaseException as error:note('receipt_read',error)
                try:
                    if confirmed:
                        trace.acknowledged(op,key,delivery['dispatch_id'])
                    elif delivery.get('downstream_write') in ('not_sent','unknown','complete'):
                        if delivery['downstream_write']!='not_sent':
                            self.http.quarantined=True
                        trace.unconfirmed(op,key,delivery)
                except BaseException as error:note('trace_accounting',error)
            try:
                self.journal.append("terminal", dispatch_id=key,
                                    status="not_sent" if delivery.get('downstream_write')=='not_sent' else "execution_unknown")
            except BaseException as error:note('semantic_terminal',error)
            if evidence and getattr(first,'driver_cleanup_errors',None):
                trace.report.setdefault('accounting_errors',[]).extend(first.driver_cleanup_errors)
                from .driver_errors import public_action_reason
                trace.report.setdefault('action_errors',[]).append(dict(operation=op,
                    semantic_dispatch_id=key,reason=public_action_reason(first)))
            raise
