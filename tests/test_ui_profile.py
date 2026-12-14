import unittest
from workbench.ui_profile import policy_capabilities


class ProfileTests(unittest.TestCase):
    def test_closed_non_mutating_profile(self):
        caps = policy_capabilities("TEST_DEVICE", "com.example.fixture", ".MainActivity", 8297)
        self.assertTrue(caps["appium:preservePlatformPolicy"])
        self.assertTrue(caps["appium:disableSuppressAccessibilityService"])
        for key in ("autoGrantPermissions", "fullReset", "disableWindowAnimation", "autoLaunch", "shouldTerminateApp"):
            self.assertFalse(caps["appium:"+key])
        self.assertNotIn("appium:app", caps)

    def test_invalid_target_never_produces_caps(self):
        for args in [("", "com.example.fixture", ".MainActivity", 8297),
                     ("TEST_DEVICE\n", "com.example.fixture", ".MainActivity", 8297),
                     ("TEST_DEVICE", "bad package", ".MainActivity", 8297),
                     ("TEST_DEVICE", "com.example.fixture", "bad/activity", 8297),
                     ("TEST_DEVICE", "com.example.fixture", ".MainActivity", True)]:
            with self.subTest(args=args), self.assertRaises(ValueError): policy_capabilities(*args)

    def test_instances_do_not_share_mutable_capabilities(self):
        args = ("TEST_DEVICE", "com.example.fixture", ".MainActivity", 8297)
        first = policy_capabilities(*args); first["appium:fullReset"] = True
        self.assertFalse(policy_capabilities(*args)["appium:fullReset"])
