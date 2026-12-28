import json
import os
import shutil
import tempfile
from types import SimpleNamespace
from dataclasses import replace
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from sunshinecloud.adapters import create_adapter
from sunshinecloud.adapters.comfyui import ComfyUIAdapter, _application_source
from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.manifest import load_manifest


class ComfyUIAdapterTest(unittest.TestCase):
    def setUp(self):
        self.manifest = load_manifest("comfyui")
        self.adapter = ComfyUIAdapter(self.manifest)

    def test_registry_creates_independent_comfyui_adapter(self):
        adapter = create_adapter(self.manifest)
        self.assertIsInstance(adapter, ComfyUIAdapter)
        self.assertEqual(adapter.manifest.id, "comfyui")

    def test_cuda_backend_reconfiguration_rejects_driver_below_manifest_floor(self):
        status = {
            "gpu_present": True,
            "driver_version": "1.0",
            "compute_capabilities": ["9.0"],
        }
        with patch("sunshinecloud.adapters.comfyui.nvidia_status", return_value=status):
            with self.assertRaisesRegex(SunshineCloudError, "requires NVIDIA driver"):
                self.adapter._backend_gpu_available("cuda-13.0")

    def test_cuda_backend_reconfiguration_rejects_insufficient_compute_capability(self):
        spec = self.manifest.pytorch["cuda-13.0"]
        status = {
            "gpu_present": True,
            "driver_version": spec.minimum_driver,
            "compute_capabilities": ["1.0"],
        }
        with patch("sunshinecloud.adapters.comfyui.nvidia_status", return_value=status):
            with self.assertRaisesRegex(SunshineCloudError, "compute capability"):
                self.adapter._backend_gpu_available("cuda-13.0")

    def test_cuda_backend_reconfiguration_leaves_incompatible_host_stopped(self):
        status = {
            "gpu_present": True,
            "driver_version": "1.0",
            "compute_capabilities": ["9.0"],
        }
        with patch("sunshinecloud.adapters.comfyui.nvidia_status", return_value=status):
            self.assertFalse(
                self.adapter._backend_gpu_available("cuda-13.0", allow_missing_gpu=True)
            )

    def test_cpu_launch_command_forces_comfyui_cpu_mode(self):
        with patch.object(self.adapter, "_installation_record", return_value={"backend": "cpu"}):
            self.assertIn("--cpu", self.adapter.launch_command)

    @patch("sunshinecloud.adapters.comfyui.nvidia_status", return_value={"gpu_present": True, "driver_version": "560.35.05", "compute_capabilities": ["6.1"]})
    def test_cuda_launch_command_does_not_force_cpu_mode(self, _nvidia_status):
        with patch.object(
            self.adapter, "_installation_record", return_value={"backend": "cuda-12.6"}
        ):
            self.assertNotIn("--cpu", self.adapter.launch_command)

    @patch("sunshinecloud.adapters.comfyui.nvidia_status", return_value={"gpu_present": False})
    def test_cuda_launch_command_refuses_to_start_without_visible_gpu(self, _nvidia_status):
        with patch.object(
            self.adapter, "_installation_record", return_value={"backend": "cuda-12.6"}
        ):
            with self.assertRaisesRegex(SunshineCloudError, "requires a visible NVIDIA GPU"):
                _ = self.adapter.launch_command

    @patch("sunshinecloud.adapters.comfyui.nvidia_status", return_value={"gpu_present": False})
    def test_start_refuses_cuda_backend_without_visible_gpu(self, _nvidia_status):
        with (
            patch.object(self.adapter, "_installation_report", return_value={"state": "installed", "issues": []}),
            patch.object(self.adapter, "_installation_record", return_value={"backend": "cuda-12.6"}),
        ):
            with self.assertRaisesRegex(SunshineCloudError, "requires a visible NVIDIA GPU"):
                self.adapter.start()

    def test_ensure_data_directories_creates_owned_persistent_roots(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            uid, gid = os.getuid(), os.getgid()
            with (
                patch("sunshinecloud.adapters.comfyui.pwd.getpwnam", return_value=SimpleNamespace(pw_uid=uid)),
                patch("sunshinecloud.adapters.comfyui.grp.getgrnam", return_value=SimpleNamespace(gr_gid=gid)),
                patch("sunshinecloud.adapters.comfyui.os.chown"),
            ):
                self.adapter._ensure_data_directories(root)
            for name in ("models", "custom_nodes", "input", "output", "user", "temp"):
                path = root / name
                self.assertTrue(path.is_dir())
                self.assertEqual(path.stat().st_uid, uid)
                self.assertEqual(path.stat().st_gid, gid)
                self.assertEqual(path.stat().st_mode & 0o777, 0o750)

    def test_ensure_data_directories_refuses_symlinked_user_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "data"
            root.mkdir()
            outside = Path(directory) / "outside"
            outside.mkdir()
            (root / "models").symlink_to(outside, target_is_directory=True)
            with (
                patch("sunshinecloud.adapters.comfyui.pwd.getpwnam", return_value=SimpleNamespace(pw_uid=os.getuid())),
                patch("sunshinecloud.adapters.comfyui.grp.getgrnam", return_value=SimpleNamespace(gr_gid=os.getgid())),
            ):
                with self.assertRaisesRegex(SunshineCloudError, "symbolic link"):
                    self.adapter._ensure_data_directories(root)

    def test_capabilities_are_manifest_driven(self):
        capabilities = self.adapter.capabilities
        self.assertEqual(
            capabilities.compute_backends,
            ("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0"),
        )
        self.assertEqual(capabilities.default_compute_backend, "cpu")
        self.assertTrue(capabilities.installation_report)
        self.assertTrue(capabilities.service_reconfiguration)

    def test_healthcheck_requires_comfyui_system_stats_payload(self):
        response = MagicMock()
        response.status = 200
        response.read.return_value = json.dumps(
            {"system": {"comfyui_version": "0.50.0"}, "devices": []}
        ).encode()
        response.__enter__.return_value = response
        with patch(
            "sunshinecloud.adapters.comfyui.urllib.request.urlopen",
            return_value=response,
        ) as urlopen:
            self.assertTrue(self.adapter.healthcheck())
        urlopen.assert_called_once_with("http://127.0.0.1:8188/api/system_stats", timeout=4)

    def test_healthcheck_rejects_non_comfyui_json(self):
        response = MagicMock()
        response.status = 200
        response.read.return_value = b'{"status":"ok"}'
        response.__enter__.return_value = response
        with patch(
            "sunshinecloud.adapters.comfyui.urllib.request.urlopen",
            return_value=response,
        ):
            self.assertFalse(self.adapter.healthcheck())

    def test_healthcheck_rejects_http_failure(self):
        with patch(
            "sunshinecloud.adapters.comfyui.urllib.request.urlopen",
            side_effect=OSError("connection refused"),
        ):
            self.assertFalse(self.adapter.healthcheck())

    def test_installation_report_detects_clean_not_installed_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = replace(
                self.manifest,
                application_path=str(root / "source"),
                environment_path=str(root / "environment"),
                data_path=str(root / "data"),
            )
            adapter = ComfyUIAdapter(manifest)
            with (
                patch.object(adapter, "_state_path", return_value=root / "comfyui.json"),
                patch("sunshinecloud.adapters.comfyui.supervisor.CONFIG_DIR", root / "supervisor"),
            ):
                report = adapter.installation_report()
        self.assertEqual(report, {"state": "not-installed", "issues": []})

    def test_uninstall_refuses_orphaned_paths_without_trusted_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = replace(
                self.manifest,
                application_path=str(root / "source"),
                environment_path=str(root / "environment"),
                data_path=str(root / "data"),
            )
            adapter = ComfyUIAdapter(manifest)
            with (
                patch("sunshinecloud.adapters.comfyui.require_administrator"),
                patch("sunshinecloud.adapters.comfyui.application_lock"),
                patch.object(adapter, "_state_path", return_value=root / "missing.json"),
                patch.object(adapter, "_installation_record", return_value=None),
                patch.object(adapter, "_installation_report", return_value={
                    "state": "incomplete", "issues": ["orphaned environment"],
                }),
            ):
                with self.assertRaisesRegex(Exception, "without a trusted installation record"):
                    adapter.uninstall()

    def test_uninstall_preserves_managed_files_when_supervisor_stop_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            application = root / "source"
            environment = root / "environment"
            data = root / "data"
            supervisor_dir = root / "supervisor"
            for path in (application, environment, data, supervisor_dir):
                path.mkdir()
            state_path = root / "comfyui.json"
            state_path.write_text("{}", encoding="utf-8")
            config_path = supervisor_dir / f"{self.manifest.supervisor_program}.conf"
            config_path.write_text(
                f"[program:{self.manifest.supervisor_program}]\n"
                f"command=/usr/bin/sunshinecloud-internal-run {self.manifest.id}\n",
                encoding="utf-8",
            )
            manifest = replace(
                self.manifest,
                application_path=str(application),
                environment_path=str(environment),
                data_path=str(data),
            )
            adapter = ComfyUIAdapter(manifest)
            with (
                patch("sunshinecloud.adapters.comfyui.require_administrator"),
                patch("sunshinecloud.adapters.comfyui.application_lock"),
                patch.object(adapter, "_state_path", return_value=state_path),
                patch.object(adapter, "_installation_record", return_value={"application": "comfyui"}),
                patch.object(adapter, "_assert_uninstall_ownership"),
                patch("sunshinecloud.adapters.comfyui.supervisor.CONFIG_DIR", supervisor_dir),
                patch("sunshinecloud.adapters.comfyui.supervisor.manager_is_running", return_value=True),
                patch(
                    "sunshinecloud.adapters.comfyui.supervisor.control",
                    side_effect=[
                        "sunshinecloud-comfyui RUNNING pid 123",
                        SunshineCloudError("injected stop failure"),
                    ],
                ) as control,
                patch("sunshinecloud.adapters.comfyui.supervisor.remove_config") as remove_config,
            ):
                with self.assertRaisesRegex(SunshineCloudError, "injected stop failure"):
                    adapter.uninstall()
            self.assertTrue(application.is_dir())
            self.assertTrue(environment.is_dir())
            self.assertTrue(data.is_dir())
            self.assertTrue(state_path.is_file())
            remove_config.assert_not_called()
            self.assertEqual(control.call_count, 2)

    def test_uninstall_refuses_environment_without_trusted_ownership_metadata(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            environment = root / "environment"
            environment.mkdir()
            manifest = replace(
                self.manifest,
                application_path=str(root / "source"),
                environment_path=str(environment),
                data_path=str(root / "data"),
            )
            adapter = ComfyUIAdapter(manifest)
            record = {
                "application": manifest.id,
                "version": manifest.version,
                "commit": manifest.commit,
                "application_path": manifest.application_path,
                "environment_path": manifest.environment_path,
                "data_path": manifest.data_path,
            }
            state_path = root / "comfyui.json"
            state_path.write_text(json.dumps(record), encoding="utf-8")
            original_stat = Path.stat

            def fake_stat(path, *args, **kwargs):
                result = original_stat(path, *args, **kwargs)
                if path == state_path:
                    return SimpleNamespace(
                        st_uid=0, st_gid=120, st_mode=0o100640
                    )
                return result

            with (
                patch.object(adapter, "_state_path", return_value=state_path),
                patch("sunshinecloud.adapters.comfyui.grp.getgrnam", return_value=SimpleNamespace(gr_gid=120)),
                patch.object(Path, "stat", autospec=True, side_effect=fake_stat),
                patch(
                    "sunshinecloud.adapters.comfyui.validate_python_environment_ownership",
                    side_effect=SunshineCloudError("untrusted environment metadata"),
                ),
            ):
                with self.assertRaisesRegex(SunshineCloudError, "untrusted environment metadata"):
                    adapter._assert_uninstall_ownership(record, purge_data=False)

    @patch("sunshinecloud.adapters.comfyui.run")
    def test_torch_validation_checks_exact_wheel_versions_and_cuda(self, run_mock):
        run_mock.side_effect = [
            MagicMock(stdout=json.dumps({
                "torch": "2.11.0",
                "torchvision": "0.26.0",
                "torchaudio": "2.11.0",
                "cuda": "13.0",
            })),
            MagicMock(stdout=""),
        ]
        self.adapter._validate_torch("cuda-13.0", Path("/opt/env/bin/python"))
        self.assertEqual(run_mock.call_count, 2)
        self.assertIn("torchvision.__version__", run_mock.call_args_list[0].args[0][-1])
        self.assertIn("torchaudio.__version__", run_mock.call_args_list[0].args[0][-1])
        self.assertEqual(run_mock.call_args_list[1].kwargs["cwd"], Path(self.manifest.application_path))

    @patch("sunshinecloud.adapters.comfyui.run")
    def test_torch_validation_rejects_wrong_cuda_runtime(self, run_mock):
        run_mock.return_value = MagicMock(stdout=json.dumps({
            "torch": "2.11.0",
            "torchvision": "0.26.0",
            "torchaudio": "2.11.0",
            "cuda": "13.2",
        }))
        with self.assertRaisesRegex(Exception, "PyTorch runtime mismatch"):
            self.adapter._validate_torch("cuda-13.0", Path("/opt/env/bin/python"))


    def test_source_backup_cleanup_failure_does_not_rollback_committed_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            application = root / "app"
            application.mkdir()
            (application / ".git").mkdir()
            (application / "old.txt").write_text("old", encoding="utf-8")
            manifest = replace(self.manifest, application_path=str(application))

            def clone(_repository, _commit, destination):
                destination.mkdir()
                (destination / "new.txt").write_text("new", encoding="utf-8")

            original_rmtree = shutil.rmtree

            def fail_backup_cleanup(path, *args, **kwargs):
                if Path(path).name.startswith(".app.backup-"):
                    raise OSError("injected ComfyUI backup cleanup failure")
                return original_rmtree(path, *args, **kwargs)

            with (
                patch("sunshinecloud.adapters.comfyui.run", return_value=SimpleNamespace(stdout="")),
                patch("sunshinecloud.adapters.comfyui._clone_at_commit", side_effect=clone),
                patch("sunshinecloud.adapters.comfyui.shutil.rmtree", side_effect=fail_backup_cleanup),
            ):
                with _application_source(manifest) as staged:
                    self.assertTrue((staged / "new.txt").is_file())

            self.assertTrue((application / "new.txt").is_file())
            self.assertFalse((application / "old.txt").exists())
            self.assertEqual(len(list(root.glob(".app.backup-*"))), 1)

if __name__ == "__main__":
    unittest.main()
