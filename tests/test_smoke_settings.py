import unittest
from unittest.mock import patch

import smoke_settings as smoke


class SettingsTest(unittest.TestCase):
    def test_only_ready_device(self):
        self.assertEqual(smoke.pick_device("List of devices attached\na offline\nb device", None), "b")

    def test_multiple_devices(self):
        with self.assertRaisesRegex(RuntimeError, "found 2"):
            smoke.pick_device("a device\nb device", None)
        self.assertEqual(smoke.pick_device("a device\nb device", "a"), "a")

    def test_unauthorized(self):
        with self.assertRaisesRegex(RuntimeError, "unauthorized"):
            smoke.pick_device("a unauthorized", "a")

    def test_accepts_accessible_label(self):
        self.assertTrue(smoke.readable('<node package="settings" content-desc="设置"/>', "settings"))

    def test_rejects_wrong_or_invisible_nodes(self):
        xml = ('<root><node package="other" text="abc"/><node package="settings" text=" "/>'
               '<node package="settings" displayed="false" text="abc"/></root>')
        self.assertFalse(smoke.readable(xml, "settings"))

    @patch.dict(smoke.os.environ, {"ANDROID_SERIAL": "test"})
    @patch.object(smoke, "adb", side_effect=["test device", "settings/.Home"])
    @patch.object(smoke, "api")
    def test_session_cleanup_after_pass(self, api, adb):
        api.side_effect = [{"sessionId": "1"}, None, '<node package="settings" text="ok"/>', None]
        smoke.smoke()
        api.assert_called_with("DELETE", "/session/1")

    @patch.dict(smoke.os.environ, {"ANDROID_SERIAL": "test"})
    @patch.object(smoke, "adb", side_effect=["test device", "settings/.Home"])
    @patch.object(smoke, "api")
    def test_cleanup_preserves_original_error(self, api, adb):
        api.side_effect = [{"sessionId": "2"}, RuntimeError("launch"), RuntimeError("disconnect")]
        with self.assertRaisesRegex(RuntimeError, "launch") as captured:
            smoke.smoke()
        self.assertIn("disconnect", captured.exception.__notes__[0])
        api.assert_called_with("DELETE", "/session/2")


if __name__ == "__main__":
    unittest.main()
