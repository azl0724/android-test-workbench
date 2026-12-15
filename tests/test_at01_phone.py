import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

