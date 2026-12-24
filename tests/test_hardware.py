import unittest
from unittest.mock import patch

from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.hardware import validate_backend


class HardwareTest(unittest.TestCase):
    @patch("sunshinecloud.hardware.nvidia_status", side_effect=AssertionError("must not be called"))
    def test_cpu_selection_does_not_require_nvidia_tools(self, smi_mock):
        self.assertEqual(validate_backend("cpu"), {"backend": "cpu", "gpu": None})
        smi_mock.assert_not_called()

    @patch("sunshinecloud.hardware.nvidia_status", side_effect=AssertionError("must not be called"))
    def test_cuda_selection_succeeds_without_host_gpu_or_driver(self, smi_mock):
        self.assertEqual(
            validate_backend("cuda-12.8"),
            {"backend": "cuda-12.8", "gpu": None},
        )
        smi_mock.assert_not_called()

    def test_unknown_backend_is_rejected(self):
        with self.assertRaisesRegex(SunshineCloudError, "unsupported backend"):
            validate_backend("cuda-99")

if __name__ == "__main__":
    unittest.main()
