from pathlib import Path
import unittest
from workbench.driver_runtime import RuntimeMismatch, require_loaded_driver


class RuntimeEvidenceTests(unittest.TestCase):
    def test_loaded_and_each_missing_fact(self):
        lines = ["The APPIUM_HOME environment variable: /home",
                 "Requiring driver at /driver/build/lib/index.js",
                 "- uiautomator2@8.7.3 (automationName 'UiAutomator2')",
                 "AndroidUiautomator2Driver has been successfully loaded in 0.287s"]
        def check(items):
            require_loaded_driver("\n".join("[Appium] " + line for line in items), Path("/home"), Path("/driver"))
        check(lines)
        for index, reason in enumerate(("extension_home_mismatch", "driver_source_mismatch",
                                        "driver_version_missing", "driver_not_loaded")):
            with self.subTest(reason=reason), self.assertRaisesRegex(RuntimeMismatch, reason):
                check(lines[:index] + lines[index+1:])
