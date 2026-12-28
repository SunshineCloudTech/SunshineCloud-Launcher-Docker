import json
import os
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sunshinecloud.adapters import AdapterRegistry, adapter_class_for, create_adapter
from sunshinecloud.adapters.base import AdapterCapabilities, ApplicationAdapter
from sunshinecloud.adapters.automatic1111 import Automatic1111Adapter
from sunshinecloud.adapters.comfyui import ComfyUIAdapter
from sunshinecloud.adapters.forge import ForgeAdapter
from sunshinecloud.adapters.automatic1111 import (
    _application_source,
    _install_pinned_repositories,
    _validate_environment,
)
from sunshinecloud.errors import SunshineCloudError, UnsupportedApplicationError
from sunshinecloud.manifest import load_manifest
from sunshinecloud.services import supervisor


class AdapterLifecycleTest(unittest.TestCase):
    def _manifest(self, root):
        manifest = load_manifest("automatic1111")
        return replace(
            manifest,
            application_path=str(root / "apps" / "automatic1111"),
            environment_path=str(root / "runtimes" / "automatic1111"),
            data_path=str(root / "data" / "automatic1111"),
        )

    def test_automatic1111_cpu_launch_command_forces_all_components_to_cpu(self):
        adapter = Automatic1111Adapter(load_manifest("automatic1111"))
        with patch.object(adapter, "_installation_record", return_value={"backend": "cpu"}):
            command = adapter.launch_command
        self.assertIn("--use-cpu", command)
        self.assertEqual(command[command.index("--use-cpu") + 1], "all")
        self.assertEqual(command[command.index("--precision") + 1], "full")
        self.assertIn("--no-half", command)
        self.assertIn("--skip-torch-cuda-test", command)

    def test_automatic1111_cuda_launch_command_does_not_force_cpu(self):
        adapter = Automatic1111Adapter(load_manifest("automatic1111"))
        with patch.object(adapter, "_installation_record", return_value={"backend": "cuda-12.8"}):
            command = adapter.launch_command
        self.assertNotIn("--use-cpu", command)

    def test_automatic1111_start_generates_cpu_specific_supervisor_command(self):
        adapter = Automatic1111Adapter(load_manifest("automatic1111"))
        with (
            patch.object(adapter, "_installed", return_value=True),
            patch.object(adapter, "_installation_record", return_value={"backend": "cpu"}),
            patch("sunshinecloud.adapters.automatic1111._require_checkpoint"),
            patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config_for_lifecycle") as generate_config,
            patch("sunshinecloud.adapters.automatic1111.supervisor.control"),
            patch.object(adapter, "_set_service_state"),
        ):
            adapter.start()
        generated_manifest = generate_config.call_args.args[0]
        self.assertIn("--use-cpu", generated_manifest.launch_command)
        self.assertEqual(
            generated_manifest.launch_command[
                generated_manifest.launch_command.index("--use-cpu") + 1
            ],
            "all",
        )
        self.assertIn("--precision", generated_manifest.launch_command)
        self.assertEqual(
            generated_manifest.launch_command[
                generated_manifest.launch_command.index("--precision") + 1
            ],
            "full",
        )
        self.assertIn("--no-half", generated_manifest.launch_command)

    def test_cuda_environment_validation_does_not_require_a_visible_gpu(self):
        manifest = load_manifest("automatic1111")
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory)
            with patch(
                "sunshinecloud.adapters.automatic1111.run",
                return_value=SimpleNamespace(stdout=""),
            ) as run_mock:
                _validate_environment(environment, manifest, "cuda-12.8")
            command = run_mock.call_args.args[0]
            code = command[-1]
            self.assertIn("torch.version.cuda == '12.8'", code)
            self.assertIn("torchaudio.__version__", code)
            self.assertIn("'sm_75' in (torch._C._cuda_getArchFlags() or '').split()", code)
            self.assertNotIn("torch.cuda.is_available()", code)
            self.assertNotIn("torch.cuda.synchronize()", code)

    def test_pascal_cuda_environment_validation_checks_wheel_architecture_without_gpu(self):
        manifest = load_manifest("automatic1111")
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory)
            with patch(
                "sunshinecloud.adapters.automatic1111.run",
                return_value=SimpleNamespace(stdout=""),
            ) as run_mock:
                _validate_environment(environment, manifest, "cuda-12.6")
            code = run_mock.call_args.args[0][-1]
            self.assertIn("torch.version.cuda == '12.6'", code)
            self.assertIn("torchaudio.__version__", code)
            self.assertIn("'sm_50' in (torch._C._cuda_getArchFlags() or '').split()", code)
            self.assertNotIn("torch.cuda.is_available()", code)
            self.assertNotIn("torch.cuda.synchronize()", code)

    def test_cuda_13_environment_validation_requires_turing_wheel_architecture(self):
        manifest = load_manifest("automatic1111")
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory)
            with patch(
                "sunshinecloud.adapters.automatic1111.run",
                return_value=SimpleNamespace(stdout=""),
            ) as run_mock:
                _validate_environment(environment, manifest, "cuda-13.0")
            code = run_mock.call_args.args[0][-1]
            self.assertIn("torch.version.cuda == '13.0'", code)
            self.assertIn("'sm_75' in (torch._C._cuda_getArchFlags() or '').split()", code)
            self.assertNotIn("torch.cuda.is_available()", code)
    def test_torch_load_compatibility_patch_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            application = Path(directory)
            modules = application / "modules"
            modules.mkdir()
            safe_module = modules / "safe.py"
            safe_module.write_text(
                "import torch\nunsafe_torch_load = torch.load\n",
                encoding="utf-8",
            )
            from sunshinecloud.adapters.automatic1111 import _patch_torch_load_compatibility

            _patch_torch_load_compatibility(application)
            patched = safe_module.read_text(encoding="utf-8")
            self.assertIn("_original_torch_load = torch.load", patched)
            self.assertIn("kwargs.setdefault('weights_only', False)", patched)
            compile(patched, str(safe_module), "exec")

            _patch_torch_load_compatibility(application)
            self.assertEqual(safe_module.read_text(encoding="utf-8"), patched)

    def test_managed_torch_patch_is_recognized_only_when_exactly_based_on_git_head(self):
        with tempfile.TemporaryDirectory() as directory:
            application = Path(directory)
            modules = application / "modules"
            modules.mkdir()
            safe_module = modules / "safe.py"
            original = "import torch\nunsafe_torch_load = torch.load\n"
            safe_module.write_text(original, encoding="utf-8")
            from sunshinecloud.adapters.automatic1111 import (
                _is_managed_torch_load_patch,
                _patch_torch_load_compatibility,
            )

            _patch_torch_load_compatibility(application)
            with patch(
                "sunshinecloud.adapters.automatic1111.run",
                return_value=SimpleNamespace(stdout=original),
            ):
                self.assertTrue(_is_managed_torch_load_patch(application))

            safe_module.write_text(
                safe_module.read_text(encoding="utf-8") + "# unrelated local edit\n",
                encoding="utf-8",
            )
            with patch(
                "sunshinecloud.adapters.automatic1111.run",
                return_value=SimpleNamespace(stdout=original),
            ):
                self.assertFalse(_is_managed_torch_load_patch(application))

    def test_dirty_checker_allows_only_explicitly_managed_paths(self):
        from sunshinecloud.adapters.automatic1111 import _assert_repository_has_no_local_files

        repository = Path("/apps/automatic1111")
        status = SimpleNamespace(stdout=" M modules/safe.py\n")
        with patch(
            "sunshinecloud.adapters.automatic1111.run",
            return_value=status,
        ):
            _assert_repository_has_no_local_files(
                repository, allowed_paths=frozenset({"modules/safe.py"})
            )
        with patch(
            "sunshinecloud.adapters.automatic1111.run",
            return_value=status,
        ):
            with self.assertRaisesRegex(SunshineCloudError, "modules/safe.py"):
                _assert_repository_has_no_local_files(repository)

    def test_torch_load_compatibility_patch_refuses_unknown_upstream_source(self):
        with tempfile.TemporaryDirectory() as directory:
            application = Path(directory)
            modules = application / "modules"
            modules.mkdir()
            safe_module = modules / "safe.py"
            safe_module.write_text("unsafe_torch_load = custom_loader\n", encoding="utf-8")
            from sunshinecloud.adapters.automatic1111 import _patch_torch_load_compatibility

            with self.assertRaisesRegex(SunshineCloudError, "no longer matches"):
                _patch_torch_load_compatibility(application)
            self.assertEqual(
                safe_module.read_text(encoding="utf-8"),
                "unsafe_torch_load = custom_loader\n",
            )

    def test_git_safe_directory_is_added_for_service_user(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            home = Path(manifest.data_path)
            home.mkdir(parents=True)
            calls = []
            run_kwargs = []
            trusted_paths = []
            expected_paths = list(dict.fromkeys([
                manifest.application_path,
                str(Path(manifest.application_path) / "repositories" / "stable-diffusion-webui-assets"),
                *[
                    str(Path(manifest.application_path) / "repositories" / repository["name"])
                    for repository in manifest.repositories
                ],
            ]))

            def fake_run(command, **kwargs):
                calls.append(command)
                run_kwargs.append(kwargs)
                if "--get-all" in command:
                    return SimpleNamespace(
                        returncode=0 if trusted_paths else 1,
                        stdout="\n".join(trusted_paths),
                    )
                if "--add" in command:
                    trusted_paths.append(command[-1])
                    (home / ".gitconfig").write_text(
                        "[safe]\n" + "".join(
                            f"\tdirectory = {path}\n" for path in trusted_paths
                        ),
                        encoding="utf-8",
                    )
                return SimpleNamespace(returncode=0, stdout="")

            with patch("sunshinecloud.adapters.automatic1111.pwd.getpwnam",
                       return_value=SimpleNamespace(pw_uid=os.stat(home).st_uid, pw_gid=os.stat(home).st_gid)), \
                    patch("sunshinecloud.adapters.automatic1111.shutil.which",
                          return_value="/usr/sbin/runuser"), \
                    patch("sunshinecloud.adapters.automatic1111.run", side_effect=fake_run):
                from sunshinecloud.adapters.automatic1111 import _configure_git_safe_directory
                _configure_git_safe_directory(manifest)

            self.assertTrue((home / ".gitconfig").is_file())
            self.assertEqual(os.stat(home / ".gitconfig").st_mode & 0o777, 0o600)
            self.assertEqual(sum("--add" in command for command in calls), len(expected_paths))
            self.assertEqual(set(trusted_paths), set(expected_paths))
            self.assertTrue(all(command[1:4] == ["--user", manifest.user, "--"]
                                for command in calls))
            self.assertTrue(all("--file" in command for command in calls))
            self.assertTrue(all("--no-includes" in command for command in calls))
            self.assertTrue(all(kwargs.get("cwd") == home for kwargs in run_kwargs))

    def test_git_safe_directory_is_idempotent_and_preserves_other_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            home = Path(manifest.data_path)
            home.mkdir(parents=True)
            config = home / ".gitconfig"
            expected_paths = [
                manifest.application_path,
                str(Path(manifest.application_path) / "repositories" / "stable-diffusion-webui-assets"),
                *[
                    str(Path(manifest.application_path) / "repositories" / repository["name"])
                    for repository in manifest.repositories
                ],
            ]
            config.write_text(
                "[safe]\n\tdirectory = /apps/another-repository\n"
                + "".join(f"\tdirectory = {path}\n" for path in expected_paths),
                encoding="utf-8",
            )
            calls = []

            def fake_run(command, **kwargs):
                calls.append(command)
                return SimpleNamespace(
                    returncode=0,
                    stdout="\n".join(["/apps/another-repository", *expected_paths]),
                )

            with patch("sunshinecloud.adapters.automatic1111.pwd.getpwnam",
                       return_value=SimpleNamespace(pw_uid=os.stat(home).st_uid, pw_gid=os.stat(home).st_gid)), \
                    patch("sunshinecloud.adapters.automatic1111.shutil.which",
                          return_value="/usr/sbin/runuser"), \
                    patch("sunshinecloud.adapters.automatic1111.run", side_effect=fake_run):
                from sunshinecloud.adapters.automatic1111 import _configure_git_safe_directory
                _configure_git_safe_directory(manifest)

            self.assertEqual(sum("--add" in command for command in calls), 0)
            self.assertIn("/apps/another-repository", config.read_text(encoding="utf-8"))

    def test_git_safe_directory_rejects_symlinked_gitconfig(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            home = Path(manifest.data_path)
            home.mkdir(parents=True)
            target = root / "external-gitconfig"
            target.write_text("", encoding="utf-8")
            (home / ".gitconfig").symlink_to(target)
            with patch("sunshinecloud.adapters.automatic1111.pwd.getpwnam",
                       return_value=SimpleNamespace(pw_uid=os.stat(home).st_uid, pw_gid=os.stat(home).st_gid)):
                from sunshinecloud.adapters.automatic1111 import _configure_git_safe_directory
                with self.assertRaisesRegex(SunshineCloudError, "symlink"):
                    _configure_git_safe_directory(manifest)

    def test_install_without_checkpoint_succeeds_and_leaves_service_stopped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = Automatic1111Adapter(self._manifest(root))
            events = []
            with ExitStack() as stack:
                self._install_patches(stack, adapter, root, events)
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111._has_checkpoint",
                    return_value=False,
                ))
                start = stack.enter_context(patch.object(adapter, "start"))
                set_state = stack.enter_context(patch.object(adapter, "_set_service_state"))
                healthcheck = stack.enter_context(patch.object(adapter, "wait_for_healthcheck"))
                supervisor_control = stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.control",
                    side_effect=(
                        f"{adapter.manifest.supervisor_program} STARTING",
                        "stopped",
                        f"{adapter.manifest.supervisor_program} STOPPED",
                    ),
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.generate_config"
                ))
                adapter.install("cpu")
            start.assert_not_called()
            healthcheck.assert_not_called()
            set_state.assert_called_once_with("installed")
            self.assertEqual(
                [call.args[1] for call in supervisor_control.call_args_list],
                ["status", "stop", "status"],
            )

    def test_status_reports_missing_checkpoint_without_marking_install_incomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = Automatic1111Adapter(self._manifest(Path(directory)))
            report = {"state": "installed", "issues": []}
            with patch.object(adapter, "_installation_report", return_value=report), \
                    patch("sunshinecloud.adapters.automatic1111._has_checkpoint",
                          return_value=False):
                details = adapter.installation_report()
                status = adapter.status()
            self.assertEqual(details["state"], "installed")
            self.assertEqual(details["model_state"], "missing")
            self.assertIn("installed:", status)
            self.assertIn("no Stable Diffusion checkpoint", status)

    def test_start_requires_a_user_provided_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = Automatic1111Adapter(self._manifest(Path(directory)))
            with patch.object(adapter, "_installed", return_value=True), \
                    patch("sunshinecloud.adapters.automatic1111._has_checkpoint",
                          return_value=False), \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.control") as control:
                with self.assertRaisesRegex(SunshineCloudError, "no verified preload checkpoint"):
                    adapter.start()
            control.assert_not_called()

    def test_start_accepts_installed_application_in_stopped_state(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = Automatic1111Adapter(self._manifest(Path(directory)))
            with patch.object(adapter, "_installed", return_value=True), \
                    patch("sunshinecloud.adapters.automatic1111._has_checkpoint", return_value=True), \
                    patch.object(adapter, "_installation_record", return_value={"backend": "cpu"}), \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.control",
                          return_value="sunshinecloud-automatic1111: started") as control, \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config_for_lifecycle") as generate, \
                    patch.object(adapter, "_set_service_state") as set_state:
                expected_manifest = adapter._manifest_for_backend()
                adapter.start()
            generate.assert_called_once_with(expected_manifest, autostart=True)
            control.assert_called_once_with(
                adapter.manifest.supervisor_program, "start", adapter.manifest.id
            )
            set_state.assert_called_once_with("running")

    def test_stop_disables_supervisor_autostart(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = Automatic1111Adapter(self._manifest(Path(directory)))
            with patch.object(adapter, "_installed", return_value=True), \
                    patch.object(adapter, "_installation_record", return_value={"backend": "cpu"}), \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config_for_lifecycle") as generate, \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.control") as control, \
                    patch.object(adapter, "_set_service_state") as set_state:
                expected_manifest = adapter._manifest_for_backend()
                adapter.stop()
            generate.assert_called_once_with(expected_manifest, autostart=False)
            control.assert_called_once_with(
                adapter.manifest.supervisor_program, "stop", adapter.manifest.id
            )
            set_state.assert_called_once_with("stopped")

    def test_restart_of_stopped_application_uses_start_transition(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = Automatic1111Adapter(self._manifest(Path(directory)))
            with patch.object(adapter, "_installed", return_value=True), \
                    patch("sunshinecloud.adapters.automatic1111._has_checkpoint", return_value=True), \
                    patch.object(adapter, "_installation_record", return_value={"backend": "cpu"}), \
                    patch(
                        "sunshinecloud.adapters.automatic1111.supervisor.control",
                        side_effect=("STOPPED", "started"),
                    ) as control, \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config_for_lifecycle") as generate, \
                    patch.object(adapter, "_set_service_state") as set_state:
                expected_manifest = adapter._manifest_for_backend()
                adapter.restart()
            generate.assert_called_once_with(expected_manifest, autostart=True)
            self.assertEqual(
                [entry.args[1] for entry in control.call_args_list],
                ["status", "start"],
            )
            set_state.assert_called_once_with("running")

    def test_restart_of_running_application_uses_supervisor_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = Automatic1111Adapter(self._manifest(Path(directory)))
            with patch.object(adapter, "_installed", return_value=True), \
                    patch("sunshinecloud.adapters.automatic1111._has_checkpoint", return_value=True), \
                    patch.object(adapter, "_installation_record", return_value={"backend": "cpu"}), \
                    patch(
                        "sunshinecloud.adapters.automatic1111.supervisor.control",
                        side_effect=("RUNNING pid 1234", "restarted"),
                    ) as control, \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config_for_lifecycle") as generate, \
                    patch.object(adapter, "_set_service_state") as set_state:
                expected_manifest = adapter._manifest_for_backend()
                adapter.restart()
            generate.assert_called_once_with(expected_manifest, autostart=True)
            self.assertEqual(
                [call.args[1] for call in control.call_args_list],
                ["status", "restart"],
            )
            set_state.assert_called_once_with("running")

    def test_uninstall_preserves_models_outputs_and_user_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            app = Path(manifest.application_path)
            environment = Path(manifest.environment_path)
            data = Path(manifest.data_path)
            app.mkdir(parents=True)
            environment.mkdir(parents=True)
            (data / "models").mkdir(parents=True)
            (data / "models" / "user-model.bin").write_text("preserve", encoding="utf-8")
            (data / "outputs").mkdir()
            (data / "outputs" / "image.png").write_text("preserve", encoding="utf-8")
            (data / "config").mkdir()
            (data / "config" / "ui.json").write_text("preserve", encoding="utf-8")

            adapter = Automatic1111Adapter(manifest)
            state_dir = root / "state"
            state_dir.mkdir()
            (state_dir / "automatic1111.json").write_text(
                json.dumps({"application": "automatic1111"}), encoding="utf-8"
            )
            with patch("sunshinecloud.adapters.automatic1111.STATE_DIR", state_dir), \
                    patch("sunshinecloud.adapters.automatic1111.require_administrator"), \
                    patch(
                        "sunshinecloud.adapters.automatic1111.supervisor.remove_config"
                    ) as supervisor_remove, \
                    patch.object(adapter, "status", return_value="STOPPED"):
                adapter.uninstall()

            supervisor_remove.assert_called_once_with(manifest)
            self.assertFalse(app.exists())
            self.assertFalse(environment.exists())
            self.assertFalse((state_dir / "automatic1111.json").exists())
            self.assertEqual(
                (data / "models" / "user-model.bin").read_text(), "preserve"
            )
            self.assertEqual((data / "outputs" / "image.png").read_text(), "preserve")
            self.assertEqual((data / "config" / "ui.json").read_text(), "preserve")

    def test_uninstall_requires_administrator_before_removing_managed_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            app = Path(manifest.application_path)
            environment = Path(manifest.environment_path)
            app.mkdir(parents=True)
            environment.mkdir(parents=True)
            adapter = Automatic1111Adapter(manifest)
            with patch(
                "sunshinecloud.adapters.automatic1111.require_administrator",
                side_effect=SunshineCloudError("administrator privileges are required"),
            ):
                with self.assertRaisesRegex(SunshineCloudError, "administrator privileges"):
                    adapter.uninstall()
            self.assertTrue(app.is_dir())
            self.assertTrue(environment.is_dir())

    def test_manifest_launch_repository_must_match_installed_dependency_pin(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = self._manifest(Path(directory))
            launch_environment = tuple(
                (name, "https://example.invalid/other.git" if name == "STABLE_DIFFUSION_REPO" else value)
                for name, value in manifest.launch_environment
            )
            adapter = Automatic1111Adapter(
                replace(manifest, launch_environment=launch_environment)
            )
            with self.assertRaisesRegex(SunshineCloudError, "must match the pinned dependency"):
                adapter.validate("cpu")

    def test_failed_install_does_not_replace_previous_success_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            app = Path(manifest.application_path)
            app.mkdir(parents=True)
            state_dir = root / "state"
            state_dir.mkdir()
            state_path = state_dir / "automatic1111.json"
            previous = json.dumps({"commit": "old", "backend": "cpu"})
            state_path.write_text(previous, encoding="utf-8")
            adapter = Automatic1111Adapter(manifest)

            @contextmanager
            def source_context(_manifest):
                yield app

            @contextmanager
            def failing_environment(*_args, **_kwargs):
                raise SunshineCloudError("simulated environment setup failure")
                yield None

            with patch("sunshinecloud.adapters.automatic1111.STATE_DIR", state_dir), \
                    patch.object(adapter, "validate"), \
                    patch.object(adapter, "_installation_report", return_value={"state": "stopped", "issues": []}), \
                    patch.object(adapter, "_installation_record", return_value={"commit": "old", "backend": "cpu"}), \
                    patch.object(adapter, "_verify_restored_state", return_value=[]), \
                    patch("sunshinecloud.adapters.automatic1111.ensure_core_tools"), \
                    patch("sunshinecloud.adapters.automatic1111.install_system_packages"), \
                    patch("sunshinecloud.adapters.automatic1111._installation_lock", source_context), \
                    patch("sunshinecloud.adapters.automatic1111._application_source", source_context), \
                    patch("sunshinecloud.adapters.automatic1111._install_pinned_repositories"), \
                    patch("sunshinecloud.adapters.automatic1111._patch_torch_load_compatibility"), \
                    patch("sunshinecloud.adapters.automatic1111._tracked_repository_paths", return_value=frozenset()), \
                    patch("sunshinecloud.adapters.automatic1111.prepare_user_data"), \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.config_snapshot", return_value={}), \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.control", return_value="STOPPED"), \
                    patch("sunshinecloud.adapters.automatic1111.os.chown"), \
                    patch("sunshinecloud.adapters.automatic1111.create_environment", failing_environment):
                with self.assertRaisesRegex(SunshineCloudError, "simulated"):
                    adapter.install("cpu", force=True)

            self.assertEqual(json.loads(state_path.read_text()), json.loads(previous))

    @contextmanager
    def _source(self, app, events):
        try:
            yield app
        except Exception:
            events.append("source-rollback")
            raise

    @contextmanager
    def _environment(self, events):
        try:
            yield SimpleNamespace(
                python_version="3.10.6",
                packages=("torch==2.7.1",),
                conda_packages=({"name": "python", "version": "3.10.6"},),
            )
        except Exception:
            events.append("environment-rollback")
            raise

    def _install_patches(self, stack, adapter, root, events, report_state="not-installed"):
        app = root / "app"
        app.mkdir(parents=True, exist_ok=True)
        state_dir = root / "state"
        state_dir.mkdir(exist_ok=True)
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.STATE_DIR", state_dir))
        stack.enter_context(patch.object(adapter, "validate"))
        stack.enter_context(patch.object(
            adapter, "_installation_report",
            return_value={"state": report_state, "issues": []},
        ))
        previous = {"commit": "old", "backend": "cpu"} if report_state != "not-installed" else None
        stack.enter_context(patch.object(adapter, "_installation_record", return_value=previous))
        stack.enter_context(patch.object(adapter, "_verify_restored_state", return_value=[]))
        stack.enter_context(patch(
            "sunshinecloud.adapters.automatic1111._installation_lock",
            lambda *_args: self._source(app, events),
        ))
        stack.enter_context(patch(
            "sunshinecloud.adapters.automatic1111._application_source",
            lambda *_args: self._source(app, events),
        ))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111._install_pinned_repositories"))
        stack.enter_context(patch(
            "sunshinecloud.adapters.automatic1111._tracked_repository_paths",
            return_value=frozenset(),
        ))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.prepare_user_data"))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.install_python_requirements"))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.install_python_packages"))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.install_system_packages"))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.install_pytorch"))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.ensure_core_tools"))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.secure_tree"))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111._has_checkpoint", return_value=True))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111._patch_torch_load_compatibility"))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111._configure_git_safe_directory"))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.verify_application_permissions"))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.os.chown"))
        stack.enter_context(patch(
            "sunshinecloud.adapters.automatic1111.grp.getgrnam",
            return_value=SimpleNamespace(gr_gid=os.getgid()),
        ))
        stack.enter_context(patch(
            "sunshinecloud.adapters.automatic1111.create_environment",
            lambda *_args, **_kwargs: self._environment(events),
        ))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.config_snapshot", return_value={}))
        stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.control", return_value="STOPPED"))
        stack.enter_context(patch.object(adapter, "start"))
        stack.enter_context(patch.object(adapter, "stop"))

    def test_supervisor_activation_failure_restores_service_and_application_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = []
            adapter = Automatic1111Adapter(self._manifest(root))
            with ExitStack() as stack:
                self._install_patches(stack, adapter, root, events)
                supervisor_path = supervisor.CONFIG_DIR / f"{adapter.manifest.supervisor_program}.conf"
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.config_snapshot",
                    return_value={supervisor_path: None},
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.generate_config",
                    side_effect=SunshineCloudError("injected Supervisor activation failure"),
                ))
                restore = stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.restore_config",
                    side_effect=lambda *_args: events.append("supervisor-restored"),
                ))
                with self.assertRaisesRegex(SunshineCloudError, "Supervisor activation failure"):
                    adapter.install("cpu")
            restore.assert_called_once()
            self.assertIsNone(restore.call_args.args[1][supervisor_path])
            self.assertIn("supervisor-restored", events)
            self.assertIn("environment-rollback", events)
            self.assertIn("source-rollback", events)

    def test_failed_health_check_rolls_back_application_and_supervisor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = []
            adapter = Automatic1111Adapter(self._manifest(root))
            with ExitStack() as stack:
                self._install_patches(stack, adapter, root, events)
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config"))
                restore = stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.restore_config"))
                stack.enter_context(patch.object(adapter, "wait_for_healthcheck", return_value=False))
                with self.assertRaisesRegex(SunshineCloudError, "health check failed"):
                    adapter.install("cpu")
            restore.assert_called_once()
            self.assertIn("environment-rollback", events)
            self.assertIn("source-rollback", events)

    def test_supervisor_rollback_error_names_component_and_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = Automatic1111Adapter(self._manifest(root))
            with ExitStack() as stack:
                self._install_patches(stack, adapter, root, [])
                supervisor_path = supervisor.CONFIG_DIR / f"{adapter.manifest.supervisor_program}.conf"
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.config_snapshot",
                    return_value={supervisor_path: None},
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.generate_config",
                    side_effect=SunshineCloudError("new Supervisor config rejected"),
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.restore_config",
                    side_effect=SunshineCloudError("old Supervisor config also rejected"),
                ))
                with self.assertRaisesRegex(SunshineCloudError, "Supervisor: old Supervisor config also rejected"):
                    adapter.install("cpu")

    def test_install_running_application_is_idempotent_without_source_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = Automatic1111Adapter(self._manifest(root))
            with patch.object(adapter, "validate"), \
                    patch.object(adapter, "_installation_report", return_value={"state": "running", "issues": []}), \
                    patch.object(adapter, "_installation_record", return_value={
                        "commit": adapter.manifest.commit, "backend": "cpu"
                    }), \
                    patch("sunshinecloud.adapters.automatic1111._installation_lock"), \
                    patch("sunshinecloud.adapters.automatic1111._application_source") as source:
                adapter.install("cpu")
            source.assert_not_called()

    def test_install_running_application_requires_upgrade_before_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = Automatic1111Adapter(self._manifest(root))
            with patch.object(adapter, "validate"), \
                    patch.object(adapter, "_installation_report", return_value={"state": "running", "issues": []}), \
                    patch.object(adapter, "_installation_record", return_value={
                        "commit": "old", "backend": "cpu"
                    }), \
                    patch("sunshinecloud.adapters.automatic1111._installation_lock"):
                with self.assertRaisesRegex(SunshineCloudError, "use sunshinecloud-admin upgrade"):
                    adapter.install("cpu")

    def test_upgrade_uses_transactional_install_path(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = Automatic1111Adapter(self._manifest(Path(directory)))
            with patch.object(adapter, "_installation_report", return_value={"state": "running", "issues": []}), \
                    patch.object(adapter, "install") as install:
                adapter.upgrade("cpu")
            install.assert_called_once_with("cpu", force=True, defer_start=False)

    def test_running_upgrade_failure_restarts_the_previous_service(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = []
            adapter = Automatic1111Adapter(self._manifest(root))
            with ExitStack() as stack:
                self._install_patches(stack, adapter, root, events, report_state="running")
                state_dir = root / "state"
                (state_dir / "automatic1111.json").write_text(
                    json.dumps({
                        "application": "automatic1111",
                        "commit": "old",
                        "backend": "cpu",
                        "service_state": "running",
                    }),
                    encoding="utf-8",
                )
                control = stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.control",
                    side_effect=["RUNNING", "STOPPED", "RUNNING"],
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.create_environment",
                    side_effect=SunshineCloudError("injected upgrade environment failure"),
                ))
                stack.enter_context(patch.object(
                    adapter, "wait_for_healthcheck", return_value=True
                ))
                with self.assertRaisesRegex(SunshineCloudError, "upgrade environment failure"):
                    adapter.install("cpu", force=True)
            self.assertEqual(control.call_args_list[-1].args[1], "start")

    def test_install_record_without_environment_is_reported_incomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = Automatic1111Adapter(self._manifest(root))
            state_dir = root / "state"
            state_dir.mkdir()
            (state_dir / "automatic1111.json").write_text(
                json.dumps({"application": "automatic1111"}), encoding="utf-8"
            )
            with patch("sunshinecloud.adapters.automatic1111.STATE_DIR", state_dir), \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.CONFIG_DIR", root / "supervisor"):
                report = adapter.installation_report()
            self.assertEqual(report["state"], "incomplete")
            self.assertTrue(any("environment or interpreter is missing" in issue for issue in report["issues"]))

    def test_failed_source_staging_rolls_back_without_creating_services(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = Automatic1111Adapter(self._manifest(root))
            events = []
            with ExitStack() as stack:
                self._install_patches(stack, adapter, root, events)
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111._application_source",
                    side_effect=SunshineCloudError("injected source switch failure"),
                ))
                supervisor_generate = stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config"))
                with self.assertRaisesRegex(SunshineCloudError, "source switch failure"):
                    adapter.install("cpu")
            supervisor_generate.assert_not_called()

    def test_dependency_install_failure_rolls_back_install_before_service_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = Automatic1111Adapter(self._manifest(root))
            events = []
            with ExitStack() as stack:
                self._install_patches(stack, adapter, root, events)
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111._install_pinned_repositories",
                    side_effect=SunshineCloudError(
                        "failed to install Git dependency stable-diffusion-stability-ai"
                    ),
                ))
                supervisor_generate = stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.generate_config"
                ))
                with self.assertRaisesRegex(SunshineCloudError, "stable-diffusion-stability-ai"):
                    adapter.install("cpu")
            supervisor_generate.assert_not_called()
            self.assertFalse((root / "state" / "automatic1111.json").exists())
            self.assertIn("source-rollback", events)

    def test_clip_build_failure_rolls_back_staging_without_success_record_or_data_loss(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = Automatic1111Adapter(self._manifest(root))
            events = []
            user_data = Path(adapter.manifest.data_path) / "models" / "keep.safetensors"
            user_data.parent.mkdir(parents=True)
            user_data.write_text("user model", encoding="utf-8")

            @contextmanager
            def environment_with_configure(*_args, **kwargs):
                try:
                    kwargs["configure"](root / "temporary-environment")
                    yield SimpleNamespace(
                        python_version="3.10.22",
                        packages=("clip==1.0",),
                        conda_packages=(),
                    )
                except Exception:
                    events.append("environment-rollback")
                    raise

            with ExitStack() as stack:
                self._install_patches(stack, adapter, root, events)
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.create_environment",
                    side_effect=environment_with_configure,
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.install_python_packages",
                    side_effect=SunshineCloudError(
                        "command failed (uv pip install --build-constraints ...): "
                        "ModuleNotFoundError: No module named 'pkg_resources'"
                    ),
                ))
                supervisor_generate = stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.generate_config"
                ))
                with self.assertRaisesRegex(SunshineCloudError, "pkg_resources"):
                    adapter.install("cpu")
            supervisor_generate.assert_not_called()
            self.assertFalse((root / "state" / "automatic1111.json").exists())
            self.assertEqual(user_data.read_text(encoding="utf-8"), "user model")
            self.assertIn("environment-rollback", events)
            self.assertIn("source-rollback", events)

    def test_backend_pytorch_installs_before_requirements_can_pull_transitive_torch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = Automatic1111Adapter(self._manifest(root))
            events = []

            @contextmanager
            def configured_environment(_path, _python, *, configure, validate):
                configure(root / "staging")
                yield SimpleNamespace(
                    python_version="3.10.22",
                    packages=("torch==2.7.1",),
                    conda_packages=(),
                )

            with ExitStack() as stack:
                self._install_patches(stack, adapter, root, events)
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.create_environment",
                    side_effect=configured_environment,
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.install_pytorch",
                    side_effect=lambda *_args: events.append("pytorch"),
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.install_python_requirements",
                    side_effect=lambda *_args: events.append("requirements"),
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.install_python_packages",
                    side_effect=lambda *_args: events.append("python-packages"),
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.generate_config"
                ))
                stack.enter_context(patch.object(
                    adapter, "wait_for_healthcheck", return_value=True
                ))
                adapter.install("cpu")
            self.assertEqual(
                events[:3],
                ["pytorch", "requirements", "python-packages"],
            )

    def test_pinned_dependency_clone_failure_names_repository_url_commit_and_cleans_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            repository = {
                "name": "missing-dependency",
                "url": "https://github.com/example/missing-dependency.git",
                "commit": "a" * 40,
            }
            manifest = replace(manifest, repositories=(repository,))

            def failed_clone(command, **_kwargs):
                if command[:2] == ["git", "clone"]:
                    raise SunshineCloudError("fatal: repository not found")
                raise AssertionError(f"unexpected git command: {command}")

            with patch(
                "sunshinecloud.adapters.automatic1111.run",
                side_effect=failed_clone,
            ):
                with self.assertRaises(SunshineCloudError) as raised:
                    _install_pinned_repositories(root / "app", manifest)
            message = str(raised.exception)
            self.assertIn(repository["name"], message)
            self.assertIn(repository["url"], message)
            self.assertIn(repository["commit"], message)
            self.assertIn("repository not found", message)
            self.assertFalse((root / "app/repositories/missing-dependency").exists())
            self.assertEqual(list((root / "app/repositories").glob("*.clone-*")), [])
            self.assertEqual(
                list((root / "app/repositories").glob(".missing-dependency.clone-*")),
                [],
            )

    def test_missing_dependency_commit_fails_with_dependency_context_and_cleans_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            repository = {
                "name": "missing-commit",
                "url": "https://github.com/example/missing-commit.git",
                "commit": "b" * 40,
            }
            manifest = replace(manifest, repositories=(repository,))

            def missing_commit(command, **_kwargs):
                if command[:2] == ["git", "clone"]:
                    Path(command[-1]).mkdir()
                    return SimpleNamespace(stdout="")
                if command[:2] == ["git", "checkout"]:
                    raise SunshineCloudError("pathspec did not match any file(s) known to git")
                raise AssertionError(f"unexpected git command: {command}")

            with patch(
                "sunshinecloud.adapters.automatic1111.run",
                side_effect=missing_commit,
            ):
                with self.assertRaises(SunshineCloudError) as raised:
                    _install_pinned_repositories(root / "app", manifest)
            message = str(raised.exception)
            self.assertIn(repository["name"], message)
            self.assertIn(repository["url"], message)
            self.assertIn(repository["commit"], message)
            self.assertIn("pathspec did not match", message)
            self.assertFalse((root / "app/repositories/missing-commit").exists())
            self.assertEqual(
                list((root / "app/repositories").glob(".missing-commit.clone-*")),
                [],
            )

    def test_application_source_reports_unavailable_pinned_commit_and_preserves_old_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            application = Path(manifest.application_path)
            application.mkdir(parents=True)
            (application / ".git").mkdir()
            marker = application / "existing-file"
            marker.write_text("keep", encoding="utf-8")

            def missing_commit(command, **_kwargs):
                if command[:2] == ["git", "clone"]:
                    Path(command[-1]).mkdir()
                    return SimpleNamespace(stdout="")
                raise SunshineCloudError("pathspec did not match any file(s) known to git")

            with patch(
                "sunshinecloud.adapters.automatic1111._assert_repository_has_no_local_files"
            ), patch(
                "sunshinecloud.adapters.automatic1111._tracked_repository_paths",
                return_value=frozenset(),
            ), patch(
                "sunshinecloud.adapters.automatic1111.prepare_user_data"
            ), patch(
                "sunshinecloud.adapters.automatic1111.run",
                side_effect=missing_commit,
            ):
                with self.assertRaisesRegex(
                    SunshineCloudError,
                    "AUTOMATIC1111 source.*82a973c04367123ae98bd9abdf80d9eda9b910e2",
                ):
                    with _application_source(manifest):
                        self.fail("source context should not yield for a missing commit")
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
            self.assertEqual(
                list(application.parent.glob(".automatic1111.source-*.clone-*")),
                [],
            )

    def test_retry_keeps_existing_pinned_dependency_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            repository = {
                "name": "stable-diffusion-stability-ai",
                "url": "https://github.com/w-e-w/stablediffusion.git",
                "commit": "cf1d67a6fd5ea1aa600c4df58e5b47da45f6bdbf",
            }
            manifest = replace(manifest, repositories=(repository,))
            target = root / "app/repositories" / repository["name"]
            (target / ".git").mkdir(parents=True)
            marker = target / "user-marker"
            marker.write_text("preserve", encoding="utf-8")

            def git_output(command, **_kwargs):
                if command[1:4] == ["remote", "get-url", "origin"]:
                    return SimpleNamespace(stdout=repository["url"])
                if command[1:3] == ["rev-parse", "HEAD"]:
                    return SimpleNamespace(stdout=repository["commit"])
                raise AssertionError(f"unexpected git command: {command}")

            with patch("sunshinecloud.adapters.automatic1111._assert_repository_has_no_local_files"), \
                    patch(
                        "sunshinecloud.adapters.automatic1111.run",
                        side_effect=git_output,
                    ), patch(
                        "sunshinecloud.adapters.automatic1111._clone_at_commit"
                    ) as clone:
                _install_pinned_repositories(root / "app", manifest)
            clone.assert_not_called()
            self.assertEqual(marker.read_text(encoding="utf-8"), "preserve")

    def test_environment_switch_failure_does_not_leave_service_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = Automatic1111Adapter(self._manifest(root))
            events = []
            with ExitStack() as stack:
                self._install_patches(stack, adapter, root, events)
                stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.create_environment",
                    side_effect=SunshineCloudError("injected environment switch failure"),
                ))
                supervisor_generate = stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config"))
                with self.assertRaisesRegex(SunshineCloudError, "environment switch failure"):
                    adapter.install("cpu")
            supervisor_generate.assert_not_called()

    def test_source_switch_failure_restores_previous_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            application = Path(manifest.application_path)
            application.mkdir(parents=True)
            (application / ".git").mkdir()
            marker = application / "upstream-marker"
            marker.write_text("old source", encoding="utf-8")
            events = []

            def clone(_repository, _commit, target, _dependency_name=None):
                target.mkdir()
                (target / ".git").mkdir()
                (target / "upstream-marker").write_text("new source", encoding="utf-8")

            with patch(
                "sunshinecloud.adapters.automatic1111._assert_repository_has_no_local_files"
            ), patch(
                "sunshinecloud.adapters.automatic1111._tracked_repository_paths",
                return_value=frozenset(),
            ), patch(
                "sunshinecloud.adapters.automatic1111.prepare_user_data"
            ), patch(
                "sunshinecloud.adapters.automatic1111._clone_at_commit", side_effect=clone
            ):
                with self.assertRaisesRegex(RuntimeError, "injected post-switch failure"):
                    with _application_source(manifest) as staged:
                        self.assertEqual(
                            (staged / "upstream-marker").read_text(encoding="utf-8"),
                            "new source",
                        )
                        raise RuntimeError("injected post-switch failure")
            self.assertEqual(marker.read_text(encoding="utf-8"), "old source")
            self.assertEqual(
                list(application.parent.glob(".automatic1111.backup-*")), []
            )



    def test_package_reconfigure_preserves_environment_data_and_stopped_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            for value in (manifest.application_path, manifest.environment_path, manifest.data_path):
                Path(value).mkdir(parents=True)
            config_dir = root / "supervisor"
            config_dir.mkdir()
            config_path = config_dir / f"{manifest.supervisor_program}.conf"
            config_path.write_text(supervisor.render_config(manifest), encoding="utf-8")
            state_dir = root / "state"
            state_dir.mkdir()
            record = {
                "application": manifest.id,
                "application_path": manifest.application_path,
                "environment_path": manifest.environment_path,
                "data_path": manifest.data_path,
                "service_state": "stopped",
            }
            adapter = Automatic1111Adapter(manifest)
            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.STATE_DIR", state_dir))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111._installation_lock"))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.require_administrator"))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value=record))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.CONFIG_DIR", config_dir))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.manager_is_running", return_value=True))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.secure_tree"))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.verify_application_permissions"))
                configure_git = stack.enter_context(patch("sunshinecloud.adapters.automatic1111._configure_git_safe_directory"))
                generate = stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config"))
                control = stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.control",
                    side_effect=("sunshinecloud-automatic1111 STOPPED", "sunshinecloud-automatic1111 RUNNING", "sunshinecloud-automatic1111 stopped"),
                ))
                self.assertTrue(adapter.reconfigure_service())
            configure_git.assert_called_once_with(manifest)
            generate.assert_called_once_with(
                adapter._manifest_for_backend(), allow_inactive=True, autostart=False
            )
            self.assertEqual([call.args[1] for call in control.call_args_list], ["status", "status", "stop"])
            self.assertTrue(Path(manifest.environment_path).is_dir())
            self.assertTrue(Path(manifest.data_path).is_dir())

    def test_package_reconfigure_defers_previously_running_cuda_service_without_gpu(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            for value in (manifest.application_path, manifest.environment_path, manifest.data_path):
                Path(value).mkdir(parents=True)
            config_dir = root / "supervisor"
            config_dir.mkdir()
            config_path = config_dir / f"{manifest.supervisor_program}.conf"
            config_path.write_text(supervisor.render_config(manifest), encoding="utf-8")
            record = {
                "application": manifest.id,
                "application_path": manifest.application_path,
                "environment_path": manifest.environment_path,
                "data_path": manifest.data_path,
                "backend": "cuda-12.6",
                "service_state": "running",
            }
            adapter = Automatic1111Adapter(manifest)
            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111._installation_lock"))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.require_administrator"))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value=record))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.CONFIG_DIR", config_dir))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.manager_is_running", return_value=True))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.secure_tree"))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.verify_application_permissions"))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111._configure_git_safe_directory"))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.nvidia_status", return_value={"gpu_present": False}))
                generate = stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config"))
                control = stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.control",
                    side_effect=(
                        "sunshinecloud-automatic1111 RUNNING pid 1234",
                        "sunshinecloud-automatic1111 RUNNING pid 1234",
                        "sunshinecloud-automatic1111 stopped",
                    ),
                ))
                self.assertTrue(adapter.reconfigure_service())
            generate.assert_called_once_with(
                adapter._manifest_for_backend(), allow_inactive=True, autostart=False
            )
            self.assertEqual(
                [call.args[1] for call in control.call_args_list],
                ["status", "status", "stop"],
            )

    def test_package_reconfigure_restarts_running_service_to_apply_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            for value in (manifest.application_path, manifest.environment_path, manifest.data_path):
                Path(value).mkdir(parents=True)
            config_dir = root / "supervisor"
            config_dir.mkdir()
            config_path = config_dir / f"{manifest.supervisor_program}.conf"
            config_path.write_text(supervisor.render_config(manifest), encoding="utf-8")
            state_dir = root / "state"
            state_dir.mkdir()
            record = {
                "application": manifest.id,
                "application_path": manifest.application_path,
                "environment_path": manifest.environment_path,
                "data_path": manifest.data_path,
                "service_state": "running",
            }
            adapter = Automatic1111Adapter(manifest)
            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.STATE_DIR", state_dir))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111._installation_lock"))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.require_administrator"))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value=record))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.CONFIG_DIR", config_dir))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.manager_is_running", return_value=True))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.secure_tree"))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.verify_application_permissions"))
                configure_git = stack.enter_context(patch("sunshinecloud.adapters.automatic1111._configure_git_safe_directory"))
                stack.enter_context(patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config"))
                control = stack.enter_context(patch(
                    "sunshinecloud.adapters.automatic1111.supervisor.control",
                    side_effect=("sunshinecloud-automatic1111 RUNNING pid 123", "sunshinecloud-automatic1111 RUNNING pid 456", "restarted"),
                ))
                stack.enter_context(patch.object(adapter, "wait_for_healthcheck", return_value=True))
                self.assertTrue(adapter.reconfigure_service())
            self.assertEqual([call.args[1] for call in control.call_args_list], ["status", "status", "restart"])

    def test_package_reconfigure_does_not_touch_uninstalled_application(self):
        adapter = Automatic1111Adapter(self._manifest(Path("/tmp/sunshinecloud-reconfigure-test")))
        with patch("sunshinecloud.adapters.automatic1111._installation_lock"), \
                patch("sunshinecloud.adapters.automatic1111.require_administrator"), \
                patch.object(adapter, "_installation_record", return_value=None), \
                patch("sunshinecloud.adapters.automatic1111.supervisor.generate_config") as generate:
            self.assertFalse(adapter.reconfigure_service())
        generate.assert_not_called()

class AdapterRegistryContractTest(unittest.TestCase):
    def test_registry_supports_independent_explicit_registration(self):
        class ExampleAdapter(ApplicationAdapter):
            def validate(self, backend=None): pass
            def install(self, backend=None, *, force=False): pass
            def start(self): pass
            def stop(self): pass
            def restart(self): pass
            def status(self): return "stopped"
            def logs(self, lines=200): return ""
            def healthcheck(self): return True
            def upgrade(self, backend=None): pass
            def uninstall(self, purge_data=False): pass

        registry = AdapterRegistry()
        registry.register("example_app", ExampleAdapter)
        manifest = replace(load_manifest("automatic1111"), id="example_app")
        self.assertIs(registry.adapter_class_for("example_app"), ExampleAdapter)
        self.assertIsInstance(registry.create(manifest), ExampleAdapter)
        self.assertEqual(registry.application_ids, ("example_app",))

    def test_registry_rejects_duplicate_or_invalid_registration(self):
        registry = AdapterRegistry()
        registry.register("example_app", Automatic1111Adapter)
        with self.assertRaisesRegex(ValueError, "already registered"):
            registry.register("example_app", Automatic1111Adapter)
        with self.assertRaisesRegex(ValueError, "valid lowercase"):
            registry.register("Invalid ID", Automatic1111Adapter)
        with self.assertRaisesRegex(TypeError, "concrete ApplicationAdapter"):
            registry.register("other_app", object)

    def test_registry_rejects_abstract_adapter_classes(self):
        class IncompleteAdapter(ApplicationAdapter):
            pass

        with self.assertRaisesRegex(TypeError, "concrete ApplicationAdapter"):
            AdapterRegistry().register("example_app", IncompleteAdapter)

    def test_registry_requires_a_validated_manifest_instance(self):
        with self.assertRaisesRegex(TypeError, "validated Manifest"):
            AdapterRegistry().create({"id": "automatic1111"})


class AdapterRegistryAndCapabilityTest(unittest.TestCase):
    def test_builtin_registry_resolves_only_explicitly_registered_adapters(self):
        self.assertIs(adapter_class_for("automatic1111"), Automatic1111Adapter)
        self.assertIs(adapter_class_for("comfyui"), ComfyUIAdapter)
        self.assertIs(adapter_class_for("forge"), ForgeAdapter)

    def test_registry_creates_adapter_from_validated_manifest(self):
        adapter = create_adapter(load_manifest("automatic1111"))
        self.assertIsInstance(adapter, Automatic1111Adapter)

    def test_registry_rejects_registered_manifest_without_adapter(self):
        manifest = replace(load_manifest("automatic1111"), id="unregistered_app")
        with self.assertRaisesRegex(
            UnsupportedApplicationError, "no adapter implementation is registered"
        ):
            create_adapter(manifest)

    def test_base_capabilities_are_conservative_and_immutable(self):
        capabilities = AdapterCapabilities()
        self.assertEqual(capabilities.compute_backends, ())
        self.assertIsNone(capabilities.default_compute_backend)
        self.assertFalse(capabilities.installation_report)
        self.assertFalse(capabilities.service_reconfiguration)
        with self.assertRaises((AttributeError, TypeError)):
            capabilities.installation_report = True

    def test_automatic1111_declares_its_application_specific_capabilities(self):
        adapter = Automatic1111Adapter(load_manifest("automatic1111"))
        capabilities = adapter.capabilities
        self.assertEqual(capabilities.compute_backends, ("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0"))
        self.assertEqual(capabilities.default_compute_backend, "cpu")
        self.assertTrue(capabilities.installation_report)
        self.assertTrue(capabilities.service_reconfiguration)

    def test_capability_backend_collection_must_be_immutable_and_well_formed(self):
        with self.assertRaisesRegex(TypeError, "tuple of non-empty strings"):
            AdapterCapabilities(compute_backends=["cpu"])
        with self.assertRaisesRegex(TypeError, "tuple of non-empty strings"):
            AdapterCapabilities(compute_backends=("cpu", ""))

    def test_capability_flags_must_be_booleans(self):
        with self.assertRaisesRegex(TypeError, "installation_report must be a boolean"):
            AdapterCapabilities(installation_report=1)

    def test_capability_default_must_be_a_supported_backend(self):
        with self.assertRaisesRegex(ValueError, "one of compute_backends"):
            AdapterCapabilities(
                compute_backends=("cpu",),
                default_compute_backend="cuda-12.8",
            )


if __name__ == "__main__":
    unittest.main()
