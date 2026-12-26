import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.hardware import (
    cuda_runtime_status, nvidia_status, validate_backend, validate_cuda_backend_host,
)


class HardwareTest(unittest.TestCase):
    @patch("sunshinecloud.hardware.nvidia_status", side_effect=AssertionError("must not be called"))
    def test_cuda_13_0_selection_does_not_require_gpu_on_ci(self, smi_mock):
        self.assertEqual(
            validate_backend("cuda-13.0"),
            {"backend": "cuda-13.0", "gpu": None},
        )
        smi_mock.assert_not_called()

    @patch("sunshinecloud.hardware.nvidia_status", side_effect=AssertionError("software validation must not probe GPU"))
    def test_cuda_12_1_backend_is_accepted_on_gpu_less_ci(self, smi_mock):
        self.assertEqual(validate_backend("cuda-12.1"), {"backend": "cuda-12.1", "gpu": None})
        smi_mock.assert_not_called()

    @patch("sunshinecloud.hardware.nvidia_status", side_effect=AssertionError("software validation must not probe GPU"))
    def test_cuda_12_6_backend_is_accepted_on_gpu_less_ci(self, smi_mock):
        self.assertEqual(validate_backend("cuda-12.6"), {"backend": "cuda-12.6", "gpu": None})
        smi_mock.assert_not_called()

    def test_cuda_12_6_requires_driver_560_35_05(self):
        with self.assertRaisesRegex(SunshineCloudError, "driver 560.35.05 or newer"):
            validate_cuda_backend_host("cuda-12.6", {
                "gpu_present": True,
                "driver_version": "560.35.04",
                "compute_capabilities": ["6.1"],
            })

    def test_cuda_12_6_accepts_minimum_driver_and_pascal_capability(self):
        validate_cuda_backend_host("cuda-12.6", {
            "gpu_present": True,
            "driver_version": "560.35.05",
            "compute_capabilities": ["6.1"],
        })

    def test_cuda_12_6_skips_host_driver_check_without_gpu(self):
        validate_cuda_backend_host("cuda-12.6", {
            "gpu_present": False, "driver_version": None, "compute_capabilities": [],
        })

    def test_cuda_12_1_requires_driver_525_60_13(self):
        with self.assertRaisesRegex(SunshineCloudError, "driver 525.60.13 or newer"):
            validate_cuda_backend_host("cuda-12.1", {
                "gpu_present": True,
                "driver_version": "525.60.12",
                "compute_capabilities": ["8.6"],
            })

    def test_cuda_12_1_accepts_minimum_driver(self):
        validate_cuda_backend_host("cuda-12.1", {
            "gpu_present": True,
            "driver_version": "525.60.13",
            "compute_capabilities": ["6.1"],
        })

    def test_cuda_12_1_skips_host_driver_check_without_gpu(self):
        validate_cuda_backend_host("cuda-12.1", {
            "gpu_present": False, "driver_version": None, "compute_capabilities": [],
        })

    def test_cuda_12_1_rejects_unparseable_driver_when_gpu_is_visible(self):
        with self.assertRaisesRegex(SunshineCloudError, "cannot determine NVIDIA driver version"):
            validate_cuda_backend_host("cuda-12.1", {
                "gpu_present": True, "driver_version": "unknown", "compute_capabilities": [],
            })

    def test_cuda_13_0_requires_driver_580_65_06(self):
        with self.assertRaisesRegex(SunshineCloudError, "driver 580.65.06 or newer"):
            validate_cuda_backend_host("cuda-13.0", {
                "gpu_present": True,
                "driver_version": "580.64.99",
                "compute_capabilities": ["8.6"],
            })

    def test_cuda_13_0_requires_turing_or_newer(self):
        with self.assertRaisesRegex(SunshineCloudError, "Turing"):
            validate_cuda_backend_host("cuda-13.0", {
                "gpu_present": True,
                "driver_version": "580.95.05",
                "compute_capabilities": ["6.1"],
            })

    def test_cuda_13_0_accepts_supported_driver_and_architecture(self):
        validate_cuda_backend_host("cuda-13.0", {
            "gpu_present": True,
            "driver_version": "580.95.05",
            "compute_capabilities": ["8.6", "8.9"],
        })

    def test_cuda_13_2_requires_driver_595_45_04(self):
        with self.assertRaisesRegex(SunshineCloudError, "driver 595.45.04 or newer"):
            validate_cuda_backend_host("cuda-13.2", {
                "gpu_present": True,
                "driver_version": "595.45.03",
                "compute_capabilities": ["8.6"],
            })

    def test_cuda_13_0_host_check_is_skipped_without_visible_gpu(self):
        validate_cuda_backend_host("cuda-13.0", {
            "gpu_present": False,
            "driver_version": None,
            "compute_capabilities": [],
        })

    @patch("sunshinecloud.hardware.shutil.which", return_value="/usr/bin/nvidia-smi")
    @patch("sunshinecloud.hardware.subprocess.run")
    def test_nvidia_status_reports_compute_capability(self, run_mock, _which):
        run_mock.return_value = subprocess.CompletedProcess(
            args=["nvidia-smi"],
            returncode=0,
            stdout="Test GPU, 580.95.05, 24576 MiB, 8.6\n",
            stderr="",
        )
        status = nvidia_status()
        self.assertTrue(status["gpu_present"])
        self.assertEqual(status["driver_version"], "580.95.05")
        self.assertEqual(status["compute_capability"], "8.6")
        self.assertEqual(status["compute_capabilities"], ["8.6"])

    def test_unknown_backend_is_rejected(self):
        with self.assertRaisesRegex(SunshineCloudError, "unsupported backend"):
            validate_backend("cuda-99")

    @patch("sunshinecloud.hardware.subprocess.run")
    def test_cuda_runtime_status_reports_successful_tensor_smoke_test(self, run_mock):
        expected = {
            "available": True,
            "torch_version": "2.7.1+cu128",
            "cuda_runtime": "12.8",
            "device_name": "Test GPU",
            "compute_capability": "8.6",
        }
        run_mock.return_value = subprocess.CompletedProcess(
            args=["python", "-c", "..."],
            returncode=0,
            stdout=json.dumps(expected) + "\n",
            stderr="",
        )

        result = cuda_runtime_status(Path("/opt/app/bin/python"))

        self.assertEqual(result, expected)
        command = run_mock.call_args.args[0]
        self.assertEqual(command[0], "/opt/app/bin/python")
        self.assertIn("torch.cuda.synchronize(device)", command[-1])
        self.assertIn("left @ right", command[-1])
        self.assertEqual(run_mock.call_args.kwargs["timeout"], 60)

    @patch("sunshinecloud.hardware.subprocess.run")
    def test_cuda_runtime_status_preserves_unavailable_diagnostic(self, run_mock):
        expected = {
            "available": False,
            "torch_version": "2.7.1+cu128",
            "cuda_runtime": "12.8",
            "error": "RuntimeError: PyTorch cannot access a CUDA device",
        }
        run_mock.return_value = subprocess.CompletedProcess(
            args=["python", "-c", "..."],
            returncode=1,
            stdout=json.dumps(expected) + "\n",
            stderr="",
        )

        self.assertEqual(cuda_runtime_status("/opt/app/bin/python"), expected)

    @patch(
        "sunshinecloud.hardware.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="python", timeout=60),
    )
    def test_cuda_runtime_status_converts_timeout_to_diagnostic(self, run_mock):
        result = cuda_runtime_status("/opt/app/bin/python")
        self.assertFalse(result["available"])
        self.assertIn("timed out", result["error"].lower())
        run_mock.assert_called_once()

    @patch(
        "sunshinecloud.hardware.subprocess.run",
        side_effect=OSError("interpreter missing"),
    )
    def test_cuda_runtime_status_converts_missing_interpreter_to_diagnostic(self, run_mock):
        result = cuda_runtime_status("/missing/python")
        self.assertFalse(result["available"])
        self.assertIn("interpreter missing", result["error"])
        run_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
