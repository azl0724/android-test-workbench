from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.reader_report_trial import trial


class ReaderTrial(unittest.TestCase):
    def test_offline_cli_reports(self):
        with TemporaryDirectory() as temp:
            trial(Path(temp) / "reports")
