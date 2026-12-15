import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from workbench.at01.capture import accept_list_once

from workbench.at01 import phone


class ConsentCheck(unittest.TestCase):
    def test_consent_requires_both_original_buttons_and_single_target(self):
        # Handwritten fixture. No production samples or device information.
        layout = ('<hierarchy><node package="APP" resource-id="APP:id/tv_btn_ok" text="同意并继续"/>'
                  '<node package="APP" resource-id="APP:id/tv_btn_no" text="不同意"/></hierarchy>')
        xml = layout.replace("APP", phone.PACKAGE)
        nodes = phone.current_nodes(xml)
        self.assertEqual(phone.consent(nodes)["text"], "同意并继续")
        for invalid in (nodes[:1], nodes + nodes[:1], phone.current_nodes(layout),
                        phone.current_nodes(xml.replace("不同意", "取消"))):
            self.assertIsNone(phone.consent(invalid))

    def test_separate_app_list_consent_is_never_replayed(self):
        xml = ('<hierarchy><node package="APP" text="获取已安装的应用程序"/>'
               '<node package="APP" resource-id="APP:id/tv_btn_ok" text="同意" clickable="true" enabled="true"/>'
               '<node package="APP" resource-id="APP:id/tv_btn_no" text="不同意"/></hierarchy>').replace("APP", phone.PACKAGE)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transport = Mock()
            transport.front.return_value = phone.PACKAGE
            transport.snapshot.return_value = xml.replace("获取已安装的应用程序", "其他")
            with self.assertRaises(RuntimeError):
                accept_list_once(transport,root,root/"sample",Mock())
            transport.click.assert_not_called()
            transport.snapshot.return_value = xml
            transport.click.side_effect = TimeoutError("lost reply")
            with self.assertRaises(TimeoutError):
                accept_list_once(transport,root,root/"sample",Mock())
            with self.assertRaises(FileExistsError):
                accept_list_once(transport,root,root/"sample2",Mock())
            transport.click.assert_called_once()

    def test_disabled_row_is_not_a_selectable_application(self):
        xml = ('<hierarchy><node clickable="true" enabled="true" package="APP">'
               '<node enabled="true" text="Fixture" package="APP"/></node></hierarchy>').replace("APP", phone.PACKAGE)
        self.assertTrue(phone.selectable(xml, {"text":"Fixture"}))
        self.assertFalse(phone.selectable(xml.replace('enabled="true"', 'enabled="false"', 1), {"text":"Fixture"}))
        self.assertFalse(phone.selectable(xml.replace('clickable="true"', 'clickable="false"'), {"text":"Fixture"}))

    def test_unknown_session_preserves_evidence_no_delete(self):
        with tempfile.TemporaryDirectory() as root, patch.object(phone, 'rpc') as call:
            path = Path(root) / "session.private.json"
            phone.dump(path, {"creating": "test"})
            self.assertEqual(phone.release(root), "unknown")
            call.assert_not_called()
            phone.dump(path, {"id": "session-for-test"})
            self.assertEqual(phone.release(root), "confirmed")
            self.assertEqual(phone.release(root), "confirmed")
            call.assert_called_once_with("DELETE", "/session/session-for-test", timeout=12)

    def test_incomplete_png_retains_xml_and_cannot_succeed(self):
        with tempfile.TemporaryDirectory() as root:
            p = phone.Phone(root)
            with patch.object(p, "cmd", side_effect=["<hierarchy/>", "Zm9v"]):
                with self.assertRaises(RuntimeError):
                    p.snapshot("a")
            self.assertTrue((Path(root)/"a.xml").exists())
            self.assertFalse((Path(root)/"a.png").exists())

