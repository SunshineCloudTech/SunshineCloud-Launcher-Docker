import unittest
from unittest.mock import patch

from sunshinecloud.hardware import validate_backend


class HardwareTest(unittest.TestCase):
    @patch("sunshinecloud.hardware.nvidia_status", side_effect=AssertionError("must not be called"))
    def test_cpu_selection_does_not_require_nvidia_tools(self, smi_mock):
        self.assertEqual(validate_backend("cpu"), {"backend": "cpu", "gpu": None})
        smi_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
