import os
import unittest
import tempfile
from contextlib import nullcontext
import io
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sunshinecloud import cli
from sunshinecloud.adapters.base import AdapterCapabilities
from sunshinecloud.cli import application_lifecycle
from sunshinecloud.manifest import load_manifest


class CliTest(unittest.TestCase):
    def setUp(self):
        from sunshinecloud import locks

        self._lock_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._lock_directory.cleanup)
        lock_dir = Path(self._lock_directory.name)
        lock_dir.chmod(0o3770)
        self._lock_root_patch = patch.object(locks, "LOCK_DIR", lock_dir)
        self._lock_root_patch.start()
        self.addCleanup(self._lock_root_patch.stop)
        self._lock_group_patch = patch(
            "sunshinecloud.locks.grp.getgrnam",
            return_value=SimpleNamespace(gr_gid=os.getgid()),
        )
        self._lock_group_patch.start()
        self.addCleanup(self._lock_group_patch.stop)
        original_stat = Path.stat

        def safe_lock_directory_stat(path, *args, **kwargs):
            result = original_stat(path, *args, **kwargs)
            if path == lock_dir:
                return SimpleNamespace(
                    st_uid=0, st_gid=os.getgid(), st_mode=result.st_mode,
                )
            return result

        self._lock_stat_patch = patch.object(
            Path, "stat", autospec=True, side_effect=safe_lock_directory_stat
        )
        self._lock_stat_patch.start()
        self.addCleanup(self._lock_stat_patch.stop)

    def test_standalone_download_model_command_is_removed_and_model_is_an_install_option(self):
        with self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["download-model", "automatic1111", "meinamix-v11"])
        install = cli.build_parser().parse_args(
            ["install", "automatic1111", "--backend", "cpu", "--model", "meinamix-v11"]
        )
        launch = cli.build_parser().parse_args(
            ["launch", "comfyui", "--backend", "cuda-13.0", "--model", "meinamix-v11"]
        )
        self.assertEqual(install.model, "meinamix-v11")
        self.assertEqual(launch.model, "meinamix-v11")

    def test_first_launch_preloads_model_before_starting_service(self):
        install = unittest.mock.Mock()
        start = unittest.mock.Mock()
        adapter = SimpleNamespace(
            manifest=SimpleNamespace(id="automatic1111", default_model="meinamix-v11"),
            capabilities=AdapterCapabilities(
                compute_backends=("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0"),
                default_compute_backend="cpu",
            ),
            install=install,
            start=start,
            status=lambda: "running",
        )
        output = io.StringIO()
        record_path = Path("/var/lib/sunshinecloud/apps/automatic1111.json")
        original_is_file = Path.is_file
        original_exists = Path.exists

        def isolated_is_file(path):
            return False if path == record_path else original_is_file(path)

        def isolated_exists(path):
            return False if path == record_path else original_exists(path)

        with (
            patch("sunshinecloud.cli.configure_logging"),
            patch("sunshinecloud.cli.adapter_for", return_value=adapter),
            patch("sunshinecloud.cli.authorize_command"),
            patch.object(Path, "is_file", autospec=True, side_effect=isolated_is_file),
            patch.object(Path, "exists", autospec=True, side_effect=isolated_exists),
            patch("sunshinecloud.cli.ensure_preloaded_model", return_value={"id": "meinamix-v11", "state": "ready"}) as preload,
            patch("sunshinecloud.cli.operation_log", return_value=nullcontext(Path("/tmp/operation.log"))),
            redirect_stdout(output),
        ):
            result = application_lifecycle(["launch", "automatic1111"])
        self.assertEqual(result, 0)
        install.assert_called_once_with("cpu", defer_start=True)
        preload.assert_called_once_with(adapter.manifest, "meinamix-v11")
        start.assert_called_once_with()
        self.assertIn("model meinamix-v11 ready", output.getvalue())
    def test_install_preloads_model_before_any_service_start(self):
        events = []
        adapter = SimpleNamespace(
            manifest=SimpleNamespace(id="automatic1111", default_model="meinamix-v11"),
            capabilities=AdapterCapabilities(
                compute_backends=("cpu",), default_compute_backend="cpu"
            ),
            install=unittest.mock.Mock(side_effect=lambda *a, **k: events.append("install")),
            start=unittest.mock.Mock(side_effect=lambda: events.append("start")),
            stop=unittest.mock.Mock(side_effect=lambda: events.append("stop")),
        )
        output = io.StringIO()
        record_path = Path("/var/lib/sunshinecloud/apps/automatic1111.json")
        original_is_file = Path.is_file
        original_exists = Path.exists

        def isolated_is_file(path):
            return False if path == record_path else original_is_file(path)

        def isolated_exists(path):
            return False if path == record_path else original_exists(path)

        with (
            patch("sunshinecloud.cli.configure_logging"),
            patch("sunshinecloud.cli.adapter_for", return_value=adapter),
            patch("sunshinecloud.cli.authorize_command"),
            patch.object(Path, "is_file", autospec=True, side_effect=isolated_is_file),
            patch.object(Path, "exists", autospec=True, side_effect=isolated_exists),
            patch(
                "sunshinecloud.cli.ensure_preloaded_model",
                side_effect=lambda *a: (events.append("preload") or {"id": "meinamix-v11"}),
            ),
            patch("sunshinecloud.cli._validate_host_backend", return_value=None),
            patch("sunshinecloud.cli.operation_log", return_value=nullcontext(Path("/tmp/install.log"))),
            redirect_stdout(output),
        ):
            result = application_lifecycle(["install", "automatic1111"])
        self.assertEqual(result, 0)
        adapter.install.assert_called_once_with("cpu", defer_start=True)
        self.assertEqual(events, ["install", "preload", "start", "stop"])
        self.assertIn("model meinamix-v11 ready", output.getvalue())

    def test_python_package_version_matches_cli_version(self):
        project = Path(__file__).resolve().parents[1] / "pyproject.toml"
        version_line = next(line for line in project.read_text(encoding="utf-8").splitlines() if line.startswith("version = "))
        self.assertEqual(version_line.split('"')[1], cli.__version__)

    @patch("sunshinecloud.cli.configure_logging")
    def test_unknown_application_returns_error(self, logging_mock):
        logging_mock.return_value = unittest.mock.Mock()
        self.assertEqual(application_lifecycle(["status", "unknown"]), 1)

    def test_list_outputs_manifest(self):
        with patch("sys.stdout") as stdout:
            self.assertEqual(application_lifecycle(["list"]), 0)

    def test_doctor_returns_nonzero_for_unhealthy_application(self):
        manifest = SimpleNamespace(id="automatic1111")
        adapter = SimpleNamespace(
            capabilities=AdapterCapabilities(installation_report=True),
            installation_report=lambda: {
                "state": "unhealthy",
                "issues": ["process is running but HTTP health check failed"],
            },
            _installation_record=lambda: (_ for _ in ()).throw(
                cli.SunshineCloudError("not available")
            ),
        )
        output = io.StringIO()
        with patch("sunshinecloud.cli.list_manifests", return_value=[manifest]), \
                patch("sunshinecloud.cli.adapter_for", return_value=adapter), \
                patch("sunshinecloud.cli.nvidia_status", return_value={
                    "nvidia_smi": False, "gpus": [], "error": None,
                }), \
                patch("sunshinecloud.cli.shutil.which", return_value="/usr/bin/tool"), \
                redirect_stdout(output):
            result = cli.doctor()
        self.assertEqual(result, 1)
        self.assertIn("automatic1111: unhealthy", output.getvalue())
        self.assertIn("process is running but HTTP health check failed", output.getvalue())

    def test_upgrade_preserves_and_revalidates_recorded_model_preset(self):
        upgrade = unittest.mock.Mock()
        adapter = SimpleNamespace(
            manifest=SimpleNamespace(id="automatic1111", default_model="meinamix-v11"),
            capabilities=AdapterCapabilities(
                compute_backends=("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0"),
                default_compute_backend="cpu",
            ),
            installation_report=lambda: {"state": "stopped"},
            upgrade=upgrade,
            start=unittest.mock.Mock(),
            stop=unittest.mock.Mock(),
        )
        output = io.StringIO()
        with (
            patch("sunshinecloud.cli.configure_logging"),
            patch("sunshinecloud.cli.adapter_for", return_value=adapter),
            patch("sunshinecloud.cli.authorize_command"),
            patch("sunshinecloud.cli._read_install_record", return_value={"backend": "cpu"}),
            patch("sunshinecloud.cli.verify_preloaded_model", return_value={"id": "meinamix-v11"}) as verify_model,
            patch("sunshinecloud.cli.ensure_preloaded_model", return_value={"id": "meinamix-v11"}) as ensure_model,
            patch("sunshinecloud.cli._validate_host_backend", return_value=None),
            patch("sunshinecloud.cli.operation_log", return_value=nullcontext(Path("/tmp/operation.log"))),
            redirect_stdout(output),
        ):
            result = application_lifecycle(["upgrade", "automatic1111", "--backend", "cpu"])
        self.assertEqual(result, 0)
        verify_model.assert_called_once_with(adapter.manifest)
        upgrade.assert_called_once_with("cpu", defer_start=True)
        adapter.start.assert_called_once_with()
        adapter.stop.assert_called_once_with()
        ensure_model.assert_called_once_with(adapter.manifest, "meinamix-v11")

    def test_cuda_install_can_be_prepared_without_gpu_but_start_is_deferred(self):
        status = {
            "gpu_present": False,
            "driver_version": None,
            "compute_capabilities": [],
        }
        adapter = SimpleNamespace(manifest=load_manifest("automatic1111"))
        with patch("sunshinecloud.cli.nvidia_status", return_value=status):
            result = cli._validate_host_backend(adapter, "cuda-12.6")
            self.assertEqual(result["status"], "deferred")
            with self.assertRaisesRegex(cli.SunshineCloudError, "service start is deferred"):
                cli._validate_host_backend(adapter, "cuda-12.6", status, require_gpu=True)

    def test_doctor_reports_missing_preload_model_as_failure(self):
        manifest = SimpleNamespace(id="automatic1111")
        adapter = SimpleNamespace(
            capabilities=AdapterCapabilities(installation_report=True),
            installation_report=lambda: {
                "state": "installed", "issues": [], "model_state": "missing",
            },
            _installation_record=lambda: (_ for _ in ()).throw(
                cli.SunshineCloudError("not available")
            ),
        )
        output = io.StringIO()
        with patch("sunshinecloud.cli.list_manifests", return_value=[manifest]), \
                patch("sunshinecloud.cli.adapter_for", return_value=adapter), \
                patch("sunshinecloud.cli.Path.is_file", return_value=True), \
                patch("sunshinecloud.cli.verify_preloaded_model", side_effect=cli.SunshineCloudError("checkpoint missing")), \
                patch("sunshinecloud.cli.nvidia_status", return_value={
                    "nvidia_smi": False, "gpus": [], "error": None,
                }), \
                patch("sunshinecloud.cli.shutil.which", return_value="/usr/bin/tool"), \
                redirect_stdout(output):
            result = cli.doctor()
        self.assertEqual(result, 1)
        self.assertIn("automatic1111: installed", output.getvalue())
        self.assertIn("Preloaded model: missing or invalid", output.getvalue())

    def test_doctor_skips_cuda_kernel_execution_without_visible_gpu(self):
        manifest = replace(
            load_manifest("automatic1111"),
            environment_path="/opt/sunshinecloud/envs/automatic1111",
        )
        adapter = SimpleNamespace(
            capabilities=AdapterCapabilities(installation_report=True),
            installation_report=lambda: {"state": "installed", "issues": []},
            _installation_record=lambda: {"backend": "cuda-12.6"},
        )
        output = io.StringIO()
        original_is_file = Path.is_file
        def isolated_record_path(path):
            if path == Path("/var/lib/sunshinecloud/apps/automatic1111.json"):
                return False
            return original_is_file(path)
        with patch.object(Path, "is_file", autospec=True, side_effect=isolated_record_path), \
                patch("sunshinecloud.cli.list_manifests", return_value=[manifest]), \
                patch("sunshinecloud.cli.adapter_for", return_value=adapter), \
                patch("sunshinecloud.cli.nvidia_status", return_value={
                    "gpu_present": False, "nvidia_smi": False, "gpus": [],
                }), \
                patch("sunshinecloud.cli.cuda_runtime_status",
                      side_effect=AssertionError("GPU-less CI must not execute CUDA kernels")), \
                patch("sunshinecloud.cli.shutil.which", return_value="/usr/bin/tool"), \
                redirect_stdout(output):
            result = cli.doctor()
        self.assertEqual(result, 0)
        self.assertIn("CUDA runtime: skipped", output.getvalue())

    def test_internal_runner_accepts_manifest_command_without_second_file_argument(self):
        with tempfile.TemporaryDirectory() as directory:
            application = Path(directory)
            manifest = replace(
                load_manifest("automatic1111"),
                application_path=str(application),
                launch_command=("/usr/bin/env",),
                launch_environment=(
                    *load_manifest("automatic1111").launch_environment,
                    ("SUNSHINECLOUD_TEST", "enabled"),
                ),
            )
            with patch.object(cli, "adapter_for", return_value=SimpleNamespace(manifest=manifest, launch_command=manifest.launch_command)), \
                    patch("sys.argv", ["sunshinecloud-internal-run", "automatic1111"]), \
                    patch("sunshinecloud.cli.os.geteuid", return_value=1000), \
                    patch("sunshinecloud.cli.pwd.getpwuid", return_value=SimpleNamespace(pw_name=manifest.user)), \
                    patch("sunshinecloud.cli.os.chdir") as chdir, \
                    patch("sunshinecloud.cli.verify_preloaded_model", return_value={"id": "meinamix-v11", "state": "ready"}) as verify_model, \
                    patch("sunshinecloud.cli._validate_installed_host_backend") as validate_host, \
                    patch("sunshinecloud.cli.os.execvpe", side_effect=OSError("exec sentinel")) as execute:
                self.assertEqual(cli.internal_run_entry(), 1)
            chdir.assert_called_once_with(application)
            verify_model.assert_called_once_with(manifest)
            validate_host.assert_called_once()
            self.assertIs(validate_host.call_args.args[0].manifest, manifest)
            self.assertEqual(validate_host.call_args.kwargs, {"require_gpu": True})
            command, args, environment = execute.call_args.args
            self.assertEqual(command, "/usr/bin/env")
            self.assertEqual(args, ["/usr/bin/env"])
            self.assertEqual(environment["SUNSHINECLOUD_TEST"], "enabled")
            self.assertEqual(environment["SSL_CERT_FILE"], "/etc/ssl/certs/ca-certificates.crt")
            self.assertEqual(environment["SSL_CERT_DIR"], "/etc/ssl/certs")
            self.assertEqual(
                environment["STABLE_DIFFUSION_REPO"],
                "https://github.com/w-e-w/stablediffusion.git",
            )
            self.assertEqual(
                environment["STABLE_DIFFUSION_COMMIT_HASH"],
                "cf1d67a6fd5ea1aa600c4df58e5b47da45f6bdbf",
            )



    def test_reconfigure_command_requires_admin_and_calls_adapter(self):
        adapter = SimpleNamespace(
            capabilities=AdapterCapabilities(service_reconfiguration=True),
            reconfigure_service=lambda: True,
        )
        with patch("sunshinecloud.cli.configure_logging"), \
                patch("sunshinecloud.cli.adapter_for", return_value=adapter), \
                patch("sunshinecloud.cli.authorize_command") as authorize, \
                patch("sunshinecloud.cli.operation_log", return_value=nullcontext(Path("/tmp/operation.log"))), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(application_lifecycle(["reconfigure", "automatic1111"]), 0)
        authorize.assert_called_once_with("reconfigure")



    def test_uninstall_is_recorded_as_an_administrative_operation(self):
        adapter = SimpleNamespace(
            capabilities=AdapterCapabilities(
                compute_backends=("cpu",), default_compute_backend="cpu"
            ),
            manifest=SimpleNamespace(id="automatic1111"),
            uninstall=lambda purge: self.assertFalse(purge),
        )
        log_context = nullcontext(Path("/tmp/uninstall.log"))
        with patch("sunshinecloud.cli.configure_logging"), \
                patch("sunshinecloud.cli.adapter_for", return_value=adapter), \
                patch("sunshinecloud.cli.authorize_command") as authorize, \
                patch("sunshinecloud.cli.operation_log", return_value=log_context) as operation, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(application_lifecycle(["uninstall", "automatic1111"]), 0)
        authorize.assert_called_once_with("uninstall")
        operation.assert_called_once_with(
            "automatic1111", "uninstall", "cpu", ["uninstall", "automatic1111"]
        )

    def test_admin_entry_accepts_reconfigure_subcommand(self):
        with patch("sunshinecloud.cli.application_lifecycle", return_value=0) as lifecycle, \
                patch("sunshinecloud.cli.os.geteuid", return_value=0), \
                patch("sys.argv", ["sunshinecloud-admin", "reconfigure", "automatic1111"]):
            self.assertEqual(cli.admin_entry(), 0)
        lifecycle.assert_called_once_with(["reconfigure", "automatic1111"])

    def test_backend_selection_uses_adapter_capabilities_instead_of_global_choices(self):
        adapter = SimpleNamespace(
            manifest=SimpleNamespace(id="example"),
            capabilities=AdapterCapabilities(),
        )
        self.assertIsNone(cli._resolve_backend(adapter, None))
        with self.assertRaisesRegex(cli.UnsupportedApplicationError, "does not support"):
            cli._resolve_backend(adapter, "cpu")

    def test_backend_selection_uses_adapter_default_and_supported_values(self):
        adapter = SimpleNamespace(
            manifest=SimpleNamespace(id="automatic1111"),
            capabilities=AdapterCapabilities(
                compute_backends=("cpu", "cuda-12.6"),
                default_compute_backend="cpu",
            ),
        )
        self.assertEqual(cli._resolve_backend(adapter, None), "cpu")
        self.assertEqual(cli._resolve_backend(adapter, "cuda-12.6"), "cuda-12.6")
        with self.assertRaisesRegex(cli.SunshineCloudError, "unsupported compute backend"):
            cli._resolve_backend(adapter, "cuda-12.8")

    def test_cli_backend_option_is_not_hardcoded_to_automatic1111_choices(self):
        args = cli.build_parser().parse_args(
            ["install", "example_app", "--backend", "custom-accelerator"]
        )
        self.assertEqual(args.backend, "custom-accelerator")


    def test_doctor_uses_generic_health_contract_when_adapter_has_no_report(self):
        manifest = SimpleNamespace(id="example_app")
        adapter = SimpleNamespace(
            capabilities=AdapterCapabilities(),
            healthcheck=lambda: True,
            status=lambda: "running",
        )
        output = io.StringIO()
        with patch("sunshinecloud.cli.list_manifests", return_value=[manifest]), \
                patch("sunshinecloud.cli.adapter_for", return_value=adapter), \
                patch("sunshinecloud.cli.nvidia_status", return_value={
                    "nvidia_smi": False, "gpus": [], "error": None,
                }), \
                patch("sunshinecloud.cli.shutil.which", return_value="/usr/bin/tool"), \
                redirect_stdout(output):
            result = cli.doctor()
        self.assertEqual(result, 0)
        self.assertIn("example_app: healthy", output.getvalue())


    def test_platform_config_overrides_manifest_backend(self):
        adapter = SimpleNamespace(
            manifest=SimpleNamespace(id="automatic1111"),
            capabilities=AdapterCapabilities(
                compute_backends=("cpu", "cuda-12.6", "cuda-12.8"),
                default_compute_backend="cpu",
            ),
        )
        config = SimpleNamespace(applications={
            "automatic1111": SimpleNamespace(enabled=True, compute_backend="cuda-12.8")
        })
        self.assertEqual(cli._resolve_backend(adapter, None, config), "cuda-12.8")

    def test_platform_config_can_disable_application(self):
        adapter = SimpleNamespace(
            manifest=SimpleNamespace(id="automatic1111"),
            capabilities=AdapterCapabilities(
                compute_backends=("cpu",), default_compute_backend="cpu"
            ),
        )
        config = SimpleNamespace(applications={
            "automatic1111": SimpleNamespace(enabled=False, compute_backend=None)
        })
        with self.assertRaisesRegex(cli.UnsupportedApplicationError, "disabled"):
            cli._resolve_backend(adapter, None, config)

if __name__ == "__main__":
    unittest.main()
