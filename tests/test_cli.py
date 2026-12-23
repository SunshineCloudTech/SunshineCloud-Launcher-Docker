import unittest
from unittest.mock import patch

from sunshinecloud.cli import application_lifecycle


class CliTest(unittest.TestCase):
    @patch("sunshinecloud.cli.configure_logging")
    def test_unknown_application_returns_error(self, logging_mock):
        logging_mock.return_value = unittest.mock.Mock()
        self.assertEqual(application_lifecycle(["status", "unknown"]), 1)

    def test_list_outputs_manifest(self):
        with patch("sys.stdout") as stdout:
            self.assertEqual(application_lifecycle(["list"]), 0)


if __name__ == "__main__":
    unittest.main()
