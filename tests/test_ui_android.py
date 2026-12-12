import unittest
from unittest.mock import Mock
from workbench.ui_android import AndroidExplorerTransport
from workbench.driver_errors import Halt


class AndroidAdapterTests(unittest.TestCase):
    def setup_adapter(self):
        http=Mock();http.last_completed_dispatch="http-4";http.request.return_value={"value":None}
        observer=Mock(package="com.example.fixture",session="/session/owned")
        observer.snapshot.side_effect=[dict(allowed=True,page="H",viewport=0),dict(allowed=True,page="A",viewport=0)]
        observer.last_links=dict(before="http-1",inventory="http-2",after="http-3")
        observer.elements={"button":dict(item="record",kind="navigation",selector=("content-desc","Open"),element="one")}
        journal=Mock()
        return AndroidExplorerTransport(http,observer,journal),http,observer,journal

    def test_unknown_write_or_changed_item_never_clicks(self):
        for kind,item in [("unknown","record"),("write","record"),("navigation","different")]:
            with self.subTest(kind=kind,item=item):
                adapter,http,observer,_=self.setup_adapter()
                observer.elements["button"]["kind"]=kind
                with self.assertRaisesRegex(Halt,"action_not_admitted"):
                    adapter.request("tap",edge="button",item=item)
                http.request.assert_not_called()

    def test_source_context_mismatch_never_clicks(self):
        adapter,http,_,_=self.setup_adapter()
        with self.assertRaisesRegex(Halt,"item_anchor_mismatch"):
            adapter.request("tap",edge="button",item="record",semantic_context=["Wrong",0])
        http.request.assert_not_called()

    def test_foreign_foreground_stops_before_click(self):
        adapter,http,observer,journal=self.setup_adapter()
        observer.guard.side_effect=Halt("window_out_of_scope")
        with self.assertRaisesRegex(Halt,"window_out_of_scope"):
            adapter.request("tap",edge="button",item="record")
        http.request.assert_not_called()
        self.assertEqual(journal.append.call_args.kwargs["status"],"execution_unknown")

    def test_missing_ack_does_not_take_destination_observation(self):
        adapter,http,observer,journal=self.setup_adapter()
        http.request.return_value={"value":{"error":"failed"}}
        with self.assertRaisesRegex(Halt,"acknowledgement_missing"):
            adapter.request("tap",edge="button",item="record")
        self.assertEqual(observer.snapshot.call_count,1)
        self.assertEqual(journal.append.call_args.kwargs["status"],"execution_unknown")

    def test_positive_click_binds_source_and_destination(self):
        adapter,http,observer,journal=self.setup_adapter()
        result=adapter.request("tap",edge="button",item="record",category="user_action")
        self.assertEqual(result["page"],"A")
        self.assertEqual(http.request.call_args.args[1],"/session/owned/element/one/click")
        terminal=journal.append.call_args.kwargs
        self.assertEqual(terminal["receipt"]["source_page"],"H")
        self.assertEqual(terminal["observation"]["page"],"A")
        self.assertEqual(terminal["http_links"]["command"],"http-4")

    def test_unsupported_scroll_has_zero_http(self):
        adapter,http,_,_=self.setup_adapter()
        with self.assertRaisesRegex(Halt,"unsupported_real_operation"):adapter.request("scroll",viewport=1)
        http.request.assert_not_called()

    def test_rule_back_counts_physical_user_action_but_recovery_does_not(self):
        for category, expected in [('user_action', 'user_action'), ('recovery', 'recovery'),
                                   ('observation', 'recovery')]:
            adapter, http, observer, journal = self.setup_adapter()
            result = adapter.request('back', category=category)
            self.assertEqual(result['page'], 'A')
            observer.guard.assert_called_once()
            http.request.assert_called_once_with('POST', '/session/owned/back', {}, category=expected)
            self.assertEqual(adapter.last_completed_command, 'http-4')
            self.assertEqual(adapter.last_completed_dispatch, 'semantic-1')
            terminal = journal.append.call_args.kwargs
            self.assertEqual(terminal['http_links']['command'], 'http-4')
            self.assertEqual(terminal['receipt']['source_page'], 'H')

    def test_back_failure_clears_previous_receipts_and_stops_at_window_boundary(self):
        adapter, http, observer, journal = self.setup_adapter()
        adapter.last_completed_dispatch = 'stale'; adapter.last_completed_command = 'stale-http'
        observer.guard.side_effect = Halt('window_out_of_scope')
        with self.assertRaisesRegex(Halt, 'window_out_of_scope'):
            adapter.request('back', category='user_action')
        http.request.assert_not_called()
        self.assertIsNone(adapter.last_completed_dispatch)
        self.assertIsNone(adapter.last_completed_command)
        self.assertEqual(journal.append.call_args.kwargs['status'], 'execution_unknown')
