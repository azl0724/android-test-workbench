"""Target-package-only element observations, without global XML or screenshots."""
import json
import re
import time
from urllib.parse import quote

from .driver_errors import Halt
from .ui_elements import ELEMENT, FIELDS, fingerprint, decode_elements, descriptors, confirmed_non_toggle
from .ui_viewport import viewport_identity


class ScopedObserver:
    identity_version = "package-elements/1"
    trace = None

    def __init__(self, http, session_id, package, *, navigation=(), anchors=(), max_elements=100):
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+", package):
            raise ValueError("target package")
        if not isinstance(session_id, str) or not session_id or not 1 <= max_elements <= 500:
            raise ValueError("observation configuration")
        for field, value in [*navigation, *anchors]:
            if field not in FIELDS[:3] or not isinstance(value, str) or not value:
                raise ValueError("explicit selector required")
        self.http, self.package = http, package
        self.session = "/session/" + quote(session_id, safe="")
        self.navigation, self.anchors = tuple(navigation), tuple(anchors)
        self.max_elements = max_elements
        self.elements = {}
        self.configured = False
        self.last_links = None
        self.nodes = []

    def request(self, method, suffix, body=None, *, adjacent=None):
        if self.trace is not None:
            self.trace.check(self)
        result = self.http.request(method, self.session + suffix, body,
                                   **({'adjacent':adjacent} if adjacent is not None else {}))
        if self.trace is not None:
            self.trace.check(self)
        if not isinstance(result, dict) or "value" not in result:
            raise Halt("invalid_webdriver_result")
        return result["value"]

    def guard(self):
        if self.request("GET", "/appium/device/current_package") != self.package:
            self.elements = {}
            self.nodes = []
            raise Halt("window_out_of_scope")

    def wait_target(self, seconds=2, clock=time.monotonic, sleep=time.sleep):
        """Post-activation poll window: minimal package identity only.

        No external XML, elements, screenshot or UI action is requested while
        the launched target is not foreground. An in-flight HTTP request keeps
        its run-wide absolute deadline; seconds bounds scheduling of new polls.
        """
        end = clock() + seconds
        self.elements = {}; self.nodes = []
        while True:
            if clock() >= end:
                raise Halt("window_out_of_scope")
            if self.request("GET", "/appium/device/current_package") == self.package:
                return
            remaining = end - clock()
            if remaining <= 0:
                raise Halt("window_out_of_scope")
            sleep(min(0.05, remaining))

    def snapshot(self):
        self.elements = {}
        self.nodes = []
        self.last_links = None
        self.guard()
        if not self.configured:
            # Session-local response formatting only; no Android global policy.
            self.request("POST", "/appium/settings", {"settings": {
                "shouldUseCompactResponses": False,
                "elementResponseAttributes": ",".join("attribute/" + field for field in FIELDS)}})
            self.configured = True
            self.guard()
        return self._inventory()

    def confirm_selection(self):
        """Join two read-only inventories at one actual foreground boundary."""
        from .ui_http import DeadlineHTTP
        trace = self.trace
        if not (type(self.http) is DeadlineHTTP and self.configured and trace and trace.scope
                and len(trace.events)==2 and trace.last is trace.events[1]
                and trace.events[0].get('home_verified') is True
                and trace.last['page']==trace.events[0]['page']
                and trace.last['links']==self.last_links and trace.pending is None):
            raise Halt('driver_selection_boundary')
        trace.check(self)
        previous = self.last_links['after']
        if not previous or previous != self.http.last_completed_dispatch:
            raise Halt('driver_selection_boundary')
        self.elements, self.nodes, self.last_links = {}, [], None
        return self._inventory(adjacent=previous)

    def _inventory(self, *, adjacent=None):
        before = getattr(self.http, "last_completed_dispatch", None)
        # The server returns references matching this package only. Do not fetch
        # page source then attempt to redact a potentially foreign hierarchy.
        found = self.request("POST", "/elements", {"using": "-android uiautomator",
            "value": "new UiSelector().packageName(" + json.dumps(self.package) + ")"}, adjacent=adjacent)
        inventory = getattr(self.http, "last_completed_dispatch", None)
        nodes = decode_elements(found, self.package, self.max_elements)
        self.guard()
        after = getattr(self.http, "last_completed_dispatch", None)
        controls = []
        elements = {}
        markers = []
        for (element, node), descriptor in zip(nodes, descriptors(nodes)):
            selector, identity, item, clickable = (descriptor[k] for k in ("selector", "id", "item", "clickable"))
            approved = any(node[field] == value for field, value in self.navigation)
            kind = ("navigation" if clickable and selector and approved and confirmed_non_toggle(node)
                    else "unknown" if clickable else "display")
            controls.append(dict(id=identity, item=item, kind=kind, target=None))
            elements[identity] = dict(element=element, selector=selector, item=item, kind=kind)
            markers.extend(value for field, value in self.anchors if node[field] == value)
        # Content identity is conservative: uncertain/dynamic content yields a
        # new page, not an unsupported assertion that two screens are identical.
        page = fingerprint([node for _, node in nodes])
        self.elements = elements
        self.nodes = nodes
        self.last_links = dict(before=before, inventory=inventory, after=after)
        if adjacent is not None:
            self.last_links['shared_focus'] = 'selection'
        if self.trace is not None:
            self.trace.snapshot(self, page)
        views = 2 if any(node["scrollable"] in (True, "true") for _, node in nodes) else 1
        return dict(allowed=True, page=page, viewport=0, views=views, same_page_scroll=False,
                    controls=controls, anchors=sorted(set(markers)))

    def inspect_viewport(self, page_anchor, container):
        """Fresh scoped evidence for identity development; does not enable scroll.

        A failed/foreign observation clears cached nodes before classification.
        The original snapshot and its HTTP links remain available for auditing.
        """
        snapshot = self.snapshot()
        candidate = viewport_identity(self.nodes, self.package, page_anchor, container)
        source_links = dict(self.last_links)
        container_ref = next(ref for ref, _ in self.nodes
                             if fingerprint(ref) == candidate['container_element_hash'])
        self.guard()
        children = self.request('POST', '/element/' + quote(container_ref, safe='') + '/elements',
            {'using':'-android uiautomator',
             'value':'new UiSelector().packageName(' + json.dumps(self.package) + ')'})
        child_link = getattr(self.http, 'last_completed_dispatch', None)
        child_nodes = decode_elements(children, self.package, self.max_elements)
        self.guard()
        after = self.snapshot()
        if snapshot != after:
            raise Halt('viewport_changed_during_inspection')
        # Element-scoped package query proves descendants; a flat package query
        # alone does not. Distinct layout nodes can have identical attributes;
        # require the same concrete reference AND content. Reference churn is
        # conservatively blocked, not guessed from equal content.
        outer = dict(self.nodes)
        for reference, node in child_nodes:
            if outer.get(reference) != node:
                raise Halt('viewport_descendant_mismatch')
            if node.get(page_anchor[0]) == page_anchor[1]:
                raise Halt('viewport_anchor_inside_container')
            if node.get(container[0]) == container[1]:
                raise Halt('viewport_container_in_descendants')
        candidate.update(ancestry_verified=True,
                         descendant_signature=fingerprint([node for _,node in child_nodes]),
                         descendant_items=[d['item'] for d in descriptors(child_nodes)])
        # Ancestry alone does not authorize a gesture or prove its page semantics.
        return dict(snapshot=snapshot, identity=candidate,
                    http_links=dict(source=source_links, descendants=child_link, after=dict(self.last_links)))
