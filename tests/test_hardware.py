import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.manifest import load_manifest
from sunshinecloud.hardware import (
    cuda_runtime_status,
    nvidia_status,
    validate_backend,
    validate_cuda_backend_host,
)


class HardwareTest(unittest.TestCase):
    def setUp(self):
        self.manifest = load_manifest("automatic1111")

    def validate_host(self, backend, status):
        return validate_cuda_backend_host(
            backend,
            status,
            self.manifest.pytorch[backend],
            self.manifest.multi_gpu_policy,
        )

    def test_supported_backend_set_is_exact(self):
        for backend in ("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0"):
            with self.subTest(backend=backend):
                self.assertEqual(validate_backend(backend), {"backend": backend, "gpu": None})
        for backend in ("cuda-12.1", "cuda-13.2", "cuda-99"):
            with self.subTest(backend=backend):
                with self.assertRaisesRegex(SunshineCloudError, "unsupported backend"):
                    validate_backend(backend)

    def test_cuda_12_6_minor_compatibility_floor_is_enforced(self):
        with self.assertRaisesRegex(SunshineCloudError, "driver 525.60.13 or newer"):
            self.validate_host("cuda-12.6", {
                "gpu_present": True,
                "driver_version": "525.60.12",
                "compute_capabilities": ["6.1"],
            })

    def test_cuda_12_6_compatibility_floor_warns_below_recommended_driver(self):
        result = self.validate_host("cuda-12.6", {
            "gpu_present": True,
            "driver_version": "535.104.05",
            "compute_capabilities": ["6.1"],
        })
        self.assertEqual(result["status"], "compatible")
        self.assertEqual(result["minimum_driver"], "525.60.13")
        self.assertEqual(result["recommended_driver"], "560.35.05")
        self.assertTrue(result["warnings"])

    def test_cuda_12_6_recommended_driver_and_pascal_capability_pass(self):
        result = self.validate_host("cuda-12.6", {
            "gpu_present": True,
            "driver_version": "560.35.05",
            "compute_capabilities": ["6.1"],
        })
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["minimum_compute_capability"], "6.0")

    def test_cuda_12_6_rejects_pre_pascal_architecture(self):
        with self.assertRaisesRegex(SunshineCloudError, "Pascal"):
            self.validate_host("cuda-12.6", {
                "gpu_present": True,
                "driver_version": "560.35.05",
                "compute_capabilities": ["5.2"],
            })

    def test_cuda_12_8_minor_compatibility_and_recommended_driver_are_separate(self):
        result = self.validate_host("cuda-12.8", {
            "gpu_present": True,
            "driver_version": "560.35.05",
            "compute_capabilities": ["6.1", "8.6"],
        })
        self.assertEqual(result["minimum_driver"], "525.60.13")
        self.assertEqual(result["recommended_driver"], "570.124.06")
        self.assertTrue(result["warnings"])

    def test_cuda_12_8_rejects_driver_below_minor_compatibility_floor(self):
        with self.assertRaisesRegex(SunshineCloudError, "driver 525.60.13 or newer"):
            self.validate_host("cuda-12.8", {
                "gpu_present": True,
                "driver_version": "525.60.12",
                "compute_capabilities": ["8.6"],
            })

    def test_cuda_12_8_recommended_driver_has_no_warning(self):
        result = self.validate_host("cuda-12.8", {
            "gpu_present": True,
            "driver_version": "570.124.06",
            "compute_capabilities": ["6.0"],
        })
        self.assertEqual(result["warnings"], [])

    def test_cuda_12_8_rejects_pre_pascal_architecture(self):
        with self.assertRaisesRegex(SunshineCloudError, "Pascal"):
            self.validate_host("cuda-12.8", {
                "gpu_present": True,
                "driver_version": "570.124.06",
                "compute_capabilities": ["5.2"],
            })

    def test_cuda_13_0_minor_compatibility_floor_is_580(self):
        with self.assertRaisesRegex(SunshineCloudError, "driver 580 or newer"):
            self.validate_host("cuda-13.0", {
                "gpu_present": True,
                "driver_version": "579.99.99",
                "compute_capabilities": ["8.6"],
            })

    def test_cuda_13_0_compatibility_floor_warns_below_recommended_driver(self):
        result = self.validate_host("cuda-13.0", {
            "gpu_present": True,
            "driver_version": "580.10.01",
            "compute_capabilities": ["7.5"],
        })
        self.assertEqual(result["minimum_driver"], "580")
        self.assertEqual(result["recommended_driver"], "580.65.06")
        self.assertTrue(result["warnings"])

    def test_cuda_13_0_requires_turing_or_newer(self):
        with self.assertRaisesRegex(SunshineCloudError, "Turing"):
            self.validate_host("cuda-13.0", {
                "gpu_present": True,
                "driver_version": "580.95.05",
                "compute_capabilities": ["6.1"],
            })

    def test_cuda_13_0_accepts_supported_driver_and_architecture(self):
        result = self.validate_host("cuda-13.0", {
            "gpu_present": True,
            "driver_version": "580.95.05",
            "compute_capabilities": ["7.5", "8.6", "8.9"],
        })
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["minimum_compute_capability"], "7.5")

    def test_all_visible_gpus_must_meet_selected_architecture_policy(self):
        with self.assertRaisesRegex(SunshineCloudError, "Pascal"):
            self.validate_host("cuda-12.6", {
                "gpu_present": True,
                "driver_version": "560.35.05",
                "compute_capabilities": ["8.6", "5.2"],
            })

    def test_host_check_is_deferred_without_visible_gpu(self):
        for backend in ("cuda-12.6", "cuda-12.8", "cuda-13.0"):
            with self.subTest(backend=backend):
                result = validate_cuda_backend_host(backend, {
                    "gpu_present": False,
                    "driver_version": None,
                    "compute_capabilities": [],
                })
                self.assertEqual(result["status"], "deferred")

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

    @patch("sunshinecloud.hardware.subprocess.run")
    def test_cuda_runtime_status_reports_successful_tensor_smoke_test(self, run_mock):
        expected = {
            "available": True,
            "torch_version": "2.11.0+cu128",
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
            "torch_version": "2.11.0+cu128",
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
