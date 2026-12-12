import unittest
from workbench.ui_observation import ScopedObserver, ELEMENT
from workbench.driver_errors import Halt


class FakeHTTP:
    def __init__(self):
        self.calls = []
        self.foreign = False
        self.node = {"package": "com.example.fixture", "resource-id": "", "content-desc": "home",
                     "text": "Private title", "class": "android.widget.Button", "clickable": "true",
                     "enabled": "true", "displayed": "true", "scrollable": "false"}
        self.node.update(selected="false", checked="false", checkable="false")
        self.nodes = [self.node]

    def request(self, method, route, body=None):
        self.calls.append((method, route, body))
        if route.endswith("current_package"):
            value = "com.other.app" if self.foreign else "com.example.fixture"
        elif route.endswith("/elements"):
            value = [{ELEMENT: str(i), **{"attribute/"+k:v for k,v in n.items()}} for i,n in enumerate(self.nodes)]
        elif route.endswith("/appium/settings"):
            value = None
        else:
            index, field = route.split("/element/")[1].split("/attribute/")
            value = self.nodes[int(index)][field]
        return {"value": value}


class ObservationTests(unittest.TestCase):
    def test_viewport_descendants_require_scope_membership_and_stable_outer_observation(self):
        for fault in ('anchor_inside','container_inside','foreign','unmatched','changed','reference_changed'):
            with self.subTest(fault=fault):
                http=FakeHTTP()
                http.nodes=[dict(http.node,**{'content-desc':'page:C','clickable':'false'}),
                            dict(http.node,**{'content-desc':'catalog','scrollable':'true','clickable':'false'}),
                            dict(http.node,**{'content-desc':'item:0'})]
                request=http.request
                def response(method,route,body=None):
                    result=request(method,route,body)
                    if '/element/' in route and route.endswith('/elements'):
                        index=0 if fault=='anchor_inside' else 1 if fault=='container_inside' else 2
                        result['value']=[dict(result['value'][index])]
                        if fault=='foreign':result['value'][0]['attribute/package']='other.app'
                        if fault=='unmatched':result['value'][0]['attribute/text']='missing'
                        if fault=='reference_changed':result['value'][0][ELEMENT]='unknown-reference'
                        if fault=='changed':http.nodes[2]['text']='changed'
                    return result
                http.request=response
                with self.assertRaises(Halt):
                    self.observer(http).inspect_viewport(('content-desc','page:C'),('content-desc','catalog'))

    def test_viewport_inspection_uses_fresh_guarded_inventory_without_enabling_scroll(self):
        http = FakeHTTP()
        http.nodes = [dict(http.node, **{'content-desc':'page:C', 'clickable':'false'}),
                      dict(http.node, **{'content-desc':'catalog','scrollable':'true','clickable':'false'}),
                      dict(http.node, **{'content-desc':'item:0'}),
                      dict(http.node, **{'content-desc':'layout','clickable':'false'}),
                      dict(http.node, **{'content-desc':'layout','clickable':'false'})]
        request=http.request
        def child_request(method,route,body=None):
            result=request(method,route,body)
            if '/element/' in route and route.endswith('/elements'):
                result['value']=result['value'][2:4]
            return result
        http.request=child_request
        observer = self.observer(http)
        result = observer.inspect_viewport(('content-desc','page:C'),('content-desc','catalog'))
        self.assertFalse(result['identity']['same_page_scroll'])
        self.assertTrue(result['identity']['ancestry_verified'])
        self.assertEqual(result['snapshot']['viewport'],0)
        self.assertFalse(result['snapshot']['same_page_scroll'])
        http.foreign = True
        count=len(http.calls)
        with self.assertRaisesRegex(Halt,'window_out_of_scope'):
            observer.inspect_viewport(('content-desc','page:C'),('content-desc','catalog'))
        self.assertEqual(len(http.calls),count+1)
        self.assertEqual(observer.nodes,[])

    def observer(self, http, **kwargs):
        return ScopedObserver(http, "owned", "com.example.fixture", **kwargs)

    def test_target_only_lookup_and_no_global_source(self):
        http = FakeHTTP(); observer = self.observer(http, navigation=[("content-desc", "home")],
                                                  anchors=[("content-desc", "home")])
        snapshot = observer.snapshot()
        self.assertEqual(snapshot["controls"][0]["kind"], "navigation")
        self.assertIsNone(snapshot["controls"][0]["target"])
        self.assertEqual(snapshot["anchors"], ["home"])
        self.assertNotIn("Private title", str(snapshot))
        self.assertTrue(any('packageName("com.example.fixture")' in str(body) for _,_,body in http.calls))
        self.assertFalse(any(route.endswith(("/source", "/screenshot")) for _,route,_ in http.calls))

    def test_unknown_action_remains_unknown(self):
        self.assertEqual(self.observer(FakeHTTP()).snapshot()["controls"][0]["kind"], "unknown")

    def test_foreign_window_zero_element_reads(self):
        http = FakeHTTP(); http.foreign = True
        with self.assertRaisesRegex(Halt, "window_out_of_scope"): self.observer(http).snapshot()
        self.assertEqual(len(http.calls), 1)

    def test_foreign_element_response_is_not_published(self):
        http = FakeHTTP(); http.node["package"] = "com.other.app"
        observer = self.observer(http)
        with self.assertRaisesRegex(Halt, "element_out_of_scope"): observer.snapshot()
        attrs = [route for _,route,_ in http.calls if "/attribute/" in route]
        self.assertEqual(attrs, [])
        self.assertEqual(observer.elements, {})

    def test_foreground_change_discards_inventory_and_stops(self):
        http = FakeHTTP(); request = http.request
        def switched(method, route, body=None):
            result = request(method, route, body)
            if route.endswith("/elements"): http.foreign = True
            return result
        http.request = switched
        observer = self.observer(http)
        with self.assertRaisesRegex(Halt, "window_out_of_scope"): observer.snapshot()
        self.assertEqual(observer.elements, {})
        self.assertFalse(any(route.endswith("/attribute/text") for _,route,_ in http.calls))

    def test_reused_selector_and_changed_items_are_not_blindly_reused(self):
        http = FakeHTTP(); http.nodes = [http.node, dict(http.node)]
        observer = self.observer(http, navigation=[("content-desc", "home")])
        before = observer.snapshot()
        self.assertTrue(all(c["kind"] == "unknown" for c in before["controls"]))
        http.nodes[1]["text"] = "Another record"
        after = observer.snapshot()
        self.assertNotEqual(before["page"], after["page"])
        self.assertNotEqual(before["controls"][1]["item"], after["controls"][1]["item"])

    def test_scroll_is_not_silently_reported_as_fully_inventoried(self):
        http = FakeHTTP(); http.node["scrollable"] = "true"
        result = self.observer(http).snapshot()
        self.assertEqual(result["views"], 2)
        self.assertFalse(result["same_page_scroll"])

    def test_element_budget_prevents_attribute_reads(self):
        http = FakeHTTP(); http.nodes = [http.node] * 2
        with self.assertRaisesRegex(Halt, "inventory_limit"): self.observer(http, max_elements=1).snapshot()
        self.assertFalse(any("/attribute/" in route for _,route,_ in http.calls))

    def test_bulk_format_is_session_local_and_configured_once(self):
        http = FakeHTTP(); observer = self.observer(http)
        first = observer.snapshot(); second = observer.snapshot()
        settings = [body for _,route,body in http.calls if route.endswith("/appium/settings")]
        self.assertEqual(len(settings), 1)
        self.assertEqual(set(settings[0]["settings"]), {"shouldUseCompactResponses", "elementResponseAttributes"})
        self.assertEqual(first, second)
        self.assertFalse(any("/attribute/" in route for _,route,_ in http.calls))

    def test_selected_state_changes_logical_identity(self):
        http = FakeHTTP(); observer = self.observer(http)
        first = observer.snapshot()
        http.node["selected"] = "true"
        self.assertNotEqual(first["page"], observer.snapshot()["page"])

    def test_missing_bulk_scope_does_not_fall_back_to_global_xml(self):
        http = FakeHTTP(); del http.node["package"]
        observer = self.observer(http)
        with self.assertRaisesRegex(Halt, "incomplete_element_response"): observer.snapshot()
        self.assertEqual(observer.elements, {})
        self.assertFalse(any(route.endswith("/source") for _,route,_ in http.calls))
