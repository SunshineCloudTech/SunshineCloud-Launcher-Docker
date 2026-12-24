import unittest
import tempfile
import io
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sunshinecloud import cli
from sunshinecloud.cli import application_lifecycle
from sunshinecloud.manifest import load_manifest


class CliTest(unittest.TestCase):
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

    def test_doctor_accepts_installed_application_without_model(self):
        manifest = SimpleNamespace(id="automatic1111")
        adapter = SimpleNamespace(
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
                patch("sunshinecloud.cli.nvidia_status", return_value={
                    "nvidia_smi": False, "gpus": [], "error": None,
                }), \
                patch("sunshinecloud.cli.shutil.which", return_value="/usr/bin/tool"), \
                redirect_stdout(output):
            result = cli.doctor()
        self.assertEqual(result, 0)
        self.assertIn("automatic1111: installed", output.getvalue())

    def test_doctor_skips_cuda_kernel_execution_without_visible_gpu(self):
        manifest = SimpleNamespace(
            id="automatic1111",
            environment_path="/opt/sunshinecloud/runtimes/environments/automatic1111",
        )
        adapter = SimpleNamespace(
            installation_report=lambda: {"state": "installed", "issues": []},
            _installation_record=lambda: {"backend": "cuda-12.6"},
        )
        output = io.StringIO()
        with patch("sunshinecloud.cli.list_manifests", return_value=[manifest]), \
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

    def test_a1111_extension_installer_runs_without_full_environment_preparation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "data"
            data.mkdir()
            manifest = replace(
                load_manifest("automatic1111"),
                application_path=str(root),
                environment_path=str(root / "environment"),
                data_path=str(data),
            )
            adapter = SimpleNamespace(
                manifest=manifest,
                _installation_record=lambda: {"backend": "cuda-12.6"},
            )
            command = (
                "/fake/environment/bin/python",
                str(root / "launch.py"),
                "--skip-prepare-environment",
                "--data-dir",
                str(data),
            )

            def inspect_installer(args, *, cwd, env, check):
                self.assertEqual(args[0], command[0])
                self.assertEqual(args[1], "-c")
                self.assertIn("sys.argv = sys.argv[1:]", args[2])
                self.assertIn("run_extensions_installers", args[2])
                self.assertIn("errors.report = _record_extension_error", args[2])
                self.assertIn(str(data / "config.json"), args[2])
                self.assertNotIn("--skip-install", args)
                self.assertEqual(cwd, root)
                self.assertTrue(check)
                constraints = Path(env["PIP_CONSTRAINT"])
                self.assertEqual(
                    constraints.read_text(encoding="utf-8").splitlines(),
                    ["torch==2.7.1", "torchvision==0.22.1"],
                )
                self.assertEqual(
                    env["SSL_CERT_FILE"], "/etc/ssl/certs/ca-certificates.crt"
                )
                self.assertEqual(env["SSL_CERT_DIR"], "/etc/ssl/certs")
                self.assertTrue(constraints.is_file())

            with patch("sunshinecloud.cli.subprocess.run", side_effect=inspect_installer) as run:
                cli._run_automatic1111_extension_installers(
                    adapter,
                    command,
                    {
                        "SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt",
                        "SSL_CERT_DIR": "/etc/ssl/certs",
                    },
                    root,
                )
            run.assert_called_once()

    def test_a1111_extension_installer_rejects_unknown_backend_record(self):
        manifest = load_manifest("automatic1111")
        adapter = SimpleNamespace(
            manifest=manifest,
            _installation_record=lambda: {"backend": "unknown"},
        )
        with self.assertRaisesRegex(cli.SunshineCloudError, "unsupported backend"):
            cli._run_automatic1111_extension_installers(
                adapter,
                (manifest.environment_path + "/bin/python", manifest.application_path + "/launch.py"),
                {},
                Path(manifest.application_path),
            )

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
            with patch.object(cli, "adapter_for", return_value=SimpleNamespace(manifest=manifest)), \
                    patch("sys.argv", ["sunshinecloud-internal-run", "automatic1111"]), \
                    patch("sunshinecloud.cli.os.geteuid", return_value=1000), \
                    patch("sunshinecloud.cli.pwd.getpwuid", return_value=SimpleNamespace(pw_name=manifest.user)), \
                    patch("sunshinecloud.cli.os.chdir") as chdir,
                    patch("sunshinecloud.cli._run_automatic1111_extension_installers") as install_extensions, \
                    patch("sunshinecloud.cli.os.execvpe", side_effect=OSError("exec sentinel")) as execute:
                self.assertEqual(cli.internal_run_entry(), 1)
            chdir.assert_called_once_with(application)
            install_extensions.assert_called_once()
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
        adapter = SimpleNamespace(reconfigure_service=lambda: True)
        with patch("sunshinecloud.cli.configure_logging"), \
                patch("sunshinecloud.cli.adapter_for", return_value=adapter), \
                patch("sunshinecloud.cli.require_administrator") as require_admin, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(application_lifecycle(["reconfigure", "automatic1111"]), 0)
        require_admin.assert_called_once()


    def test_admin_entry_accepts_reconfigure_subcommand(self):
        with patch("sunshinecloud.cli.application_lifecycle", return_value=0) as lifecycle, \
                patch("sunshinecloud.cli.os.geteuid", return_value=0), \
                patch("sys.argv", ["sunshinecloud-admin", "reconfigure", "automatic1111"]):
            self.assertEqual(cli.admin_entry(), 0)
        lifecycle.assert_called_once_with(["reconfigure", "automatic1111"])

if __name__ == "__main__":
    unittest.main()
