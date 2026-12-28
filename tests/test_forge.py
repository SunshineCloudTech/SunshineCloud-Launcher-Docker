import json
import os
import shutil
import tempfile
import unittest
import subprocess
from contextlib import ExitStack, nullcontext, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

from sunshinecloud.adapters import adapter_class_for, create_adapter
from sunshinecloud.adapters.base import ApplicationAdapter
from sunshinecloud.adapters.forge import (
    ForgeAdapter, _application_source, _clone_at_commit, _verify_repository, _verify_source,
)
from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.hardware import validate_backend, validate_cuda_backend_host
from sunshinecloud.manifest import load_manifest


class ForgeManifestAndRegistryTest(unittest.TestCase):
    def test_forge_manifest_pins_independent_runtime_and_upstream_inputs(self):
        manifest = load_manifest("forge")
        self.assertEqual(manifest.version, "2.0.1v1.10.1")
        self.assertEqual(manifest.commit, "dfdcbab685e57677014f05a3309b48cc87383167")
        self.assertEqual(manifest.python, "3.10")
        self.assertEqual(manifest.environment_manager, "micromamba")
        self.assertEqual(manifest.package_manager, "uv")
        self.assertEqual(manifest.application_path, "/app/stable-diffusion-webui-forge")
        self.assertEqual(manifest.environment_path, "/opt/sunshinecloud/envs/forge")
        self.assertEqual(manifest.data_path, "/var/lib/sunshinecloud/forge")
        self.assertEqual(manifest.user, "forge")
        self.assertEqual(manifest.supervisor_program, "sunshinecloud-forge")
        self.assertEqual(manifest.port, 7861)
        self.assertEqual(manifest.compute_backends, ("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0"))
        self.assertEqual(
            (manifest.pytorch["cpu"].torch, manifest.pytorch["cpu"].torchvision, manifest.pytorch["cpu"].torchaudio),
            ("2.11.0", "0.26.0", "2.11.0"),
        )
        for backend, index_url, cuda in (
            ("cuda-12.6", "https://download.pytorch.org/whl/cu126", "12.6"),
            ("cuda-12.8", "https://download.pytorch.org/whl/cu128", "12.8"),
            ("cuda-13.0", "https://download.pytorch.org/whl/cu130", "13.0"),
        ):
            spec = manifest.pytorch[backend]
            self.assertEqual((spec.torch, spec.torchvision, spec.torchaudio), ("2.11.0", "0.26.0", "2.11.0"))
            self.assertEqual(spec.index_url, index_url)
            self.assertEqual(spec.cuda, cuda)
        expected_repositories = {
            "stable-diffusion-webui-assets": (
                "https://github.com/AUTOMATIC1111/stable-diffusion-webui-assets.git",
                "6f7db241d2f8ba7457bac5ca9753331f0c266917",
            ),
            "huggingface_guess": (
                "https://github.com/lllyasviel/huggingface_guess.git",
                "84826248b49bb7ca754c73293299c4d4e23a548d",
            ),
            "BLIP": (
                "https://github.com/salesforce/BLIP.git",
                "48211a1594f1321b00f14c9f7a5b4813144b2fb9",
            ),
        }
        self.assertEqual(
            {item["name"]: (item["url"], item["commit"]) for item in manifest.repositories},
            expected_repositories,
        )
        self.assertEqual(manifest.requirements, ("requirements_versions.txt",))
        self.assertEqual(
            [package["url"] for package in manifest.python_packages],
            [
                "https://files.pythonhosted.org/packages/20/12/38679034af332785aac8774540895e234f4d07f7545804097de4b666afd8/packaging-25.0-py3-none-any.whl#sha256=29572ef2b1f17581046b3a2227d5c611fb25ec70ca1ba8554b24b0e69331a484",
                "https://github.com/openai/CLIP/archive/d05afc436d78f1c48dc0dbf8e5980a9d471f35f6.zip",
            ],
        )
        self.assertEqual(len(manifest.python_packages), 2)
        self.assertTrue(all(package["no_dependencies"] for package in manifest.python_packages))
        self.assertEqual(manifest.healthcheck_path, "/")
        self.assertEqual(manifest.python_requirements, ("joblib==1.4.2",))


    def test_deployment_workflow_checks_forge_micromamba_and_service_user_contract(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github" / "workflows" / "application-deployment.yml"
        )
        content = workflow.read_text(encoding="utf-8")
        # A duplicated top-level job key or appended truncated shell fragment makes
        # GitHub Actions reject the entire workflow before any deployment job starts.
        self.assertEqual(content.count("\n  gpu-runtime:\n"), 1)
        self.assertEqual(content.count("\n  forge-deployment:\n"), 1)
        self.assertNotIn("grep -qi '^stopped", content)
        self.assertNotIn("import ldm", content)
        self.assertIn('test -d "$environment/conda-meta"', content)
        self.assertIn('sudo -u forge mkdir -p "$data/models/ControlNetPreprocessor/clip_vision"', content)
        self.assertIn('PYTHONPATH="$application"', content)
        forge_smoke = content.split('echo "Running Forge module import smoke as forge"', 1)[1].split(
            'echo "Forge module imports passed"', 1
        )[0]
        comfyui_smoke = content.split("Verify ComfyUI account, source, Micromamba environment and inventories", 1)[1].split(
            "Start ComfyUI and verify real HTTP readiness", 1
        )[0]
        self.assertIn("assert args.skip_prepare_environment is True", forge_smoke)
        self.assertIn("assert args.disable_xformers is True", forge_smoke)
        self.assertIn("assert args.always_cpu is True", forge_smoke)
        self.assertIn("assert args.skip_torch_cuda_test is True", forge_smoke)
        self.assertIn('sys.argv = ["forge-smoke", *shlex.split(os.environ["COMMANDLINE_ARGS"])]', forge_smoke)
        self.assertIn("args.data_dir", forge_smoke)
        self.assertNotIn("launch_utils", comfyui_smoke)
        self.assertIn("soft_inpainting_path", forge_smoke)
        self.assertIn("processing_uses_inpainting", forge_smoke)
        self.assertIn("FORGE_APP_DIR", forge_smoke)
        self.assertIn('sudo sunshinecloud-restart forge', content)
        self.assertIn('sudo sunshinecloud-status forge', content)
        self.assertIn('sudo sunshinecloud-status forge >/tmp/forge-status-stopped.txt', content)
        self.assertIn('sudo sunshinecloud-logs forge --lines 20', content)
        self.assertIn("sudo sunshinecloud-admin reconfigure forge", content)
        self.assertIn("sudo sunshinecloud-stop forge", content)
        self.assertIn("grep -qi running", content)
        self.assertIn("grep -qi stopped", content)
        self.assertNotIn("grep -qi '^running", content)
        self.assertIn('record["service_state"] == "running"', content)
        self.assertIn('record["service_state"] == "stopped"', content)
        self.assertIn('record["service_state"] == "installed"', content)
        self.assertIn('record["backend"] == backend', content)
        self.assertIn('"cuda-12.6": ("2.11.0", "0.26.0", "2.11.0", "12.6")', content)
        self.assertIn('if: startsWith(matrix.backend, \'cuda-\')', content)
        self.assertNotIn("grep -q -- '--skip-prepare-environment' /tmp/forge-help.txt", content)
        self.assertIn('micromamba list --json --name forge', content)
        self.assertIn("import joblib", content)
        self.assertIn('assert joblib.__version__ == "1.4.2"', content)
        self.assertIn('"joblib==1.4.2" in record["dependencies"]', content)
        self.assertIn("sudo sunshinecloud-admin upgrade forge", content)
        self.assertIn('sudo -u forge test ! -w "$application"', content)
        self.assertIn("for name in models extensions outputs; do", content)
        self.assertIn('sudo -u forge test -d "$application/config_states"', content)
        self.assertIn("application=/app/stable-diffusion-webui-forge", content)

    def test_forge_adapter_is_independent_concrete_adapter(self):
        self.assertIs(adapter_class_for("forge"), ForgeAdapter)
        self.assertIsInstance(create_adapter(load_manifest("forge")), ForgeAdapter)
        self.assertTrue(issubclass(ForgeAdapter, ApplicationAdapter))
        from sunshinecloud.adapters.comfyui import ComfyUIAdapter
        from sunshinecloud.adapters.automatic1111 import Automatic1111Adapter
        self.assertFalse(issubclass(ForgeAdapter, ComfyUIAdapter))
        self.assertFalse(issubclass(ForgeAdapter, Automatic1111Adapter))


    def test_installation_report_returns_incomplete_for_invalid_record(self):
        adapter = ForgeAdapter(load_manifest("forge"))
        record = {
            "version": "invalid version",
            "commit": "not-a-git-sha",
            "backend": "invalid-backend",
            "python_requirement": "not-python",
            "dependencies": [],
            "conda_packages": [],
            "repositories": {},
            "healthcheck": {},
            "service_state": "unknown",
        }
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "forge.json"
            state_path.write_text("{}", encoding="utf-8")
            with patch.object(adapter, "_state_path", return_value=state_path), patch.object(
                adapter, "_installation_record", return_value=record
            ):
                report = adapter.installation_report()
        self.assertEqual(report["state"], "incomplete")
        self.assertTrue(any("version is invalid" in issue for issue in report["issues"]))
        self.assertTrue(any("commit is invalid" in issue for issue in report["issues"]))

    def test_forge_launch_contract_never_runs_upstream_bootstrap(self):
        adapter = ForgeAdapter(load_manifest("forge"))
        with patch.object(adapter, "_installation_record", return_value={"backend": "cpu"}), patch.object(adapter, "_require_gpu", return_value=True):
            command = adapter.launch_command
        self.assertIn("--skip-prepare-environment", command)
        self.assertIn("--always-cpu", command)
        self.assertIn("--skip-torch-cuda-test", command)
        self.assertIn("--disable-xformers", command)
        self.assertNotIn("--no-download-sd-model", command)
        self.assertIn("--data-dir", command)
        self.assertIn("{data}", command)
        self.assertNotIn("pip", " ".join(command))

    def test_cuda_12_6_backend_is_accepted_without_gpu_probe(self):
        with patch("sunshinecloud.hardware.nvidia_status", side_effect=AssertionError("must not probe GPU")):
            self.assertEqual(validate_backend("cuda-12.6"), {"backend": "cuda-12.6", "gpu": None})

    def test_cuda_12_6_driver_floor(self):
        manifest = load_manifest("forge")
        spec = manifest.pytorch["cuda-12.6"]
        with self.assertRaisesRegex(SunshineCloudError, "525.60.13"):
            validate_cuda_backend_host(
                "cuda-12.6",
                {"gpu_present": True, "driver_version": "525.60.12", "compute_capabilities": ["8.6"]},
                spec,
                manifest.multi_gpu_policy,
            )
        validate_cuda_backend_host(
            "cuda-12.6",
            {"gpu_present": True, "driver_version": "525.60.13", "compute_capabilities": ["5.0"]},
            spec,
            manifest.multi_gpu_policy,
        )
        self.assertEqual(
            validate_cuda_backend_host(
                "cuda-12.6",
                {"gpu_present": False, "driver_version": None, "compute_capabilities": []},
                spec,
                manifest.multi_gpu_policy,
            )["status"],
            "deferred",
        )
class ForgeSourceSafetyTest(unittest.TestCase):
    def test_clone_verifies_exact_remote_and_commit_before_atomic_activation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "checkout"
            def fake_run(command, **kwargs):
                if command[:2] == ["git", "clone"]:
                    Path(command[-1]).mkdir()
                    (Path(command[-1]) / ".git").mkdir()
                elif command[1:4] == ["remote", "get-url", "origin"]:
                    return SimpleNamespace(stdout="https://example.com/repo.git\n")
                elif command[1:3] == ["rev-parse", "HEAD"]:
                    return SimpleNamespace(stdout="a" * 40 + "\n")
                return SimpleNamespace(stdout="")
            with patch("sunshinecloud.adapters.forge.run", side_effect=fake_run):
                _clone_at_commit("https://example.com/repo.git", "a" * 40, target)
            self.assertTrue((target / ".git").is_dir())
            self.assertEqual(list(root.glob(".checkout.clone-*")), [])

    def test_clone_refuses_existing_unmanaged_target_without_touching_it(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "checkout"
            target.mkdir()
            marker = target / "keep.txt"
            marker.write_text("user data", encoding="utf-8")
            with patch("sunshinecloud.adapters.forge.run") as run:
                with self.assertRaisesRegex(SunshineCloudError, "refusing to replace existing"):
                    _clone_at_commit("https://example.com/repo.git", "a" * 40, target)
            run.assert_not_called()
            self.assertEqual(marker.read_text(encoding="utf-8"), "user data")

    def test_clone_commit_mismatch_cleans_staging_and_does_not_activate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "checkout"
            def fake_run(command, **kwargs):
                if command[:2] == ["git", "clone"]:
                    Path(command[-1]).mkdir()
                    (Path(command[-1]) / ".git").mkdir()
                elif command[1:4] == ["remote", "get-url", "origin"]:
                    return SimpleNamespace(stdout="https://example.com/repo.git\n")
                elif command[1:3] == ["rev-parse", "HEAD"]:
                    return SimpleNamespace(stdout="b" * 40 + "\n")
                return SimpleNamespace(stdout="")
            with patch("sunshinecloud.adapters.forge.run", side_effect=fake_run):
                with self.assertRaisesRegex(SunshineCloudError, "commit mismatch"):
                    _clone_at_commit("https://example.com/repo.git", "a" * 40, target)
            self.assertFalse(target.exists())
            self.assertEqual(list(root.glob(".checkout.clone-*")), [])

    def test_source_switch_failure_restores_previous_source_and_config_states(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = replace(load_manifest("forge"), application_path=str(root / "forge"))
            old = Path(manifest.application_path)
            (old / ".git").mkdir(parents=True)
            (old / "config_states").mkdir()
            (old / "config_states" / "user-state.json").write_text('{"keep":true}')
            (old / "old-source.txt").write_text("old")
            def clone(_repository, _commit, target):
                target.mkdir()
                (target / ".git").mkdir()
                (target / "new-source.txt").write_text("new")
            with patch("sunshinecloud.adapters.forge._clone_at_commit", side_effect=clone), patch("sunshinecloud.adapters.forge._install_pinned_repositories"), patch("sunshinecloud.adapters.forge._verify_source"):
                with self.assertRaisesRegex(RuntimeError, "injected"):
                    with _application_source(manifest):
                        raise RuntimeError("injected activation failure")
            self.assertTrue((old / "old-source.txt").is_file())
            self.assertFalse((old / "new-source.txt").exists())
            self.assertEqual((old / "config_states" / "user-state.json").read_text(), '{"keep":true}')
            self.assertEqual(list(root.glob(".forge.backup-*")), [])


    def test_reinstall_restores_config_states_from_persistent_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = replace(load_manifest("forge"), application_path=str(root / "forge"), data_path=str(root / "data"))
            persistent = Path(manifest.data_path) / "config_states"
            persistent.mkdir(parents=True)
            (persistent / "user-state.json").write_text('{"keep":true}')
            def clone(_repository, _commit, target):
                target.mkdir()
                (target / ".git").mkdir()
            with patch("sunshinecloud.adapters.forge._clone_at_commit", side_effect=clone), patch("sunshinecloud.adapters.forge._install_pinned_repositories"), patch("sunshinecloud.adapters.forge._verify_source"):
                with _application_source(manifest) as application:
                    self.assertEqual(
                        (application / "config_states" / "user-state.json").read_text(),
                        '{"keep":true}',
                    )
            self.assertFalse(persistent.exists())
            self.assertTrue((Path(manifest.application_path) / "config_states" / "user-state.json").is_file())


    def test_source_transaction_refuses_existing_unmanaged_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = replace(load_manifest("forge"), application_path=str(root / "forge"))
            app = Path(manifest.application_path)
            app.mkdir()
            marker = app / "user-file.txt"
            marker.write_text("keep")
            with self.assertRaisesRegex(SunshineCloudError, "unmanaged Forge source directory"):
                with _application_source(manifest):
                    pass
            self.assertEqual(marker.read_text(), "keep")

    def test_reconfigure_recovers_a_missing_supervisor_program_from_durable_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = replace(
                load_manifest("forge"),
                application_path=str(root / "app"),
                environment_path=str(root / "env"),
                data_path=str(root / "data"),
            )
            adapter = ForgeAdapter(manifest)
            data = Path(manifest.data_path)
            data.mkdir()
            record = {"backend": "cpu", "service_state": "running", "python_requirement": "3.10", "pytorch": {"torch": "2.11.0", "torchvision": "0.26.0", "torchaudio": "2.11.0", "cuda": None}}
            calls = []
            def control(program, action, app_id):
                calls.append(action)
                if action == "status" and calls.count("status") == 1:
                    raise SunshineCloudError("ERROR (no such process)")
                if action == "status":
                    return "sunshinecloud-forge STOPPED"
                return "ok"
            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value=record))
                stack.enter_context(patch.object(adapter, "_data_root", return_value=data))
                stack.enter_context(patch.object(adapter, "_ensure_data_directories"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.assert_no_symlink_components"))
                stack.enter_context(patch("sunshinecloud.adapters.forge._verify_source"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.secure_tree"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.secure_runtime_metadata"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.verify_application_permissions"))
                stack.enter_context(patch.object(adapter, "_prepare_config_states"))
                stack.enter_context(patch.object(adapter, "_configure_git_safe_directory"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.validate_python_environment", return_value=SimpleNamespace(python=Path("/usr/bin/python3"))))
                stack.enter_context(patch.object(adapter, "_validate_torch"))
                stack.enter_context(patch.object(adapter, "_require_gpu", return_value=True))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.manager_is_running", return_value=True))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.config_snapshot", return_value=None))
                generate = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.generate_config"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.control", side_effect=control))
                stack.enter_context(patch.object(adapter, "wait_for_healthcheck", return_value=True))
                set_state = stack.enter_context(patch.object(adapter, "_set_service_state"))
                self.assertTrue(adapter.reconfigure_service())
            generate.assert_called_once_with(manifest, allow_inactive=True, autostart=True)
            self.assertIn("start", calls)
            set_state.assert_called_once_with("running")


    def _make_minimal_git_source(self, root):
        app = root / "forge"
        app.mkdir()
        subprocess.run(["git", "init", str(app)], check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Forge Test"], cwd=app, check=True)
        subprocess.run(["git", "config", "user.email", "forge-test@example.invalid"], cwd=app, check=True)
        (app / ".gitignore").write_text("repositories/\nconfig_states/\n*.cache\n")
        (app / "tracked.txt").write_text("pinned source")
        subprocess.run(["git", "add", ".gitignore", "tracked.txt"], cwd=app, check=True)
        subprocess.run(["git", "commit", "-m", "fixture"], cwd=app, check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/lllyasviel/stable-diffusion-webui-forge"], cwd=app, check=True)
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=app, check=True, capture_output=True, text=True).stdout.strip()
        (app / "repositories").mkdir()
        (app / "repositories" / "assets-placeholder").write_text("runtime checkout")
        (app / "config_states").mkdir()
        (app / "config_states" / "state.json").write_text("{}")
        return app, commit

    def test_source_integrity_allows_only_the_two_ignored_runtime_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app, commit = self._make_minimal_git_source(root)
            manifest = replace(load_manifest("forge"), commit=commit)
            with patch("sunshinecloud.adapters.forge._verify_repository"):
                _verify_source(app, manifest)

    def test_source_integrity_rejects_unexpected_ignored_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app, commit = self._make_minimal_git_source(root)
            (app / "unexpected.cache").write_text("must not be ignored")
            manifest = replace(load_manifest("forge"), commit=commit)
            with patch("sunshinecloud.adapters.forge._verify_repository"):
                with self.assertRaisesRegex(SunshineCloudError, "unexpected local or ignored files"):
                    _verify_source(app, manifest)


    def _prepare_uninstall_fixture(self, root):
        manifest = replace(
            load_manifest("forge"),
            application_path=str(root / "app"),
            environment_path=str(root / "env"),
            data_path=str(root / "data"),
        )
        app = Path(manifest.application_path)
        environment = Path(manifest.environment_path)
        data = Path(manifest.data_path)
        config_dir = root / "supervisor"
        state_dir = root / "state"
        app.mkdir()
        environment.mkdir()
        data.mkdir()
        config_dir.mkdir()
        state_dir.mkdir()
        (app / "config_states").mkdir()
        (app / "config_states" / "saved.json").write_text('{"saved":true}')
        (data / "models").mkdir()
        (data / "models" / "keep.safetensors").write_text("user model")
        config = config_dir / "sunshinecloud-forge.conf"
        config.write_text(
            "[program:sunshinecloud-forge]\\n"
            "command=/usr/bin/sunshinecloud-internal-run forge\\n"
        )
        state = state_dir / "forge.json"
        state.write_text('{"application":"forge"}')
        return manifest, app, environment, data, config_dir, state_dir, config, state

    def test_default_uninstall_preserves_models_and_config_states(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, app, environment, data, config_dir, state_dir, config, state = self._prepare_uninstall_fixture(root)
            adapter = ForgeAdapter(manifest)
            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                stack.enter_context(patch("sunshinecloud.adapters.forge.STATE_DIR", state_dir))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value={"application": "forge"}))
                stack.enter_context(patch.object(adapter, "_assert_uninstall_ownership"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.CONFIG_DIR", config_dir))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.manager_is_running", return_value=False))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.config_snapshot", return_value=None))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.remove_config", side_effect=lambda _manifest: config.unlink(missing_ok=True)))
                stack.enter_context(patch("sunshinecloud.adapters.forge.pwd.getpwnam", return_value=SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())))
                adapter.uninstall()
            self.assertFalse(app.exists())
            self.assertFalse(environment.exists())
            self.assertFalse(state.exists())
            self.assertTrue((data / "models" / "keep.safetensors").is_file())
            self.assertEqual((data / "config_states" / "saved.json").read_text(), '{"saved":true}')

    def test_explicit_purge_uninstall_removes_persistent_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, app, environment, data, config_dir, state_dir, config, state = self._prepare_uninstall_fixture(root)
            adapter = ForgeAdapter(manifest)
            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                stack.enter_context(patch("sunshinecloud.adapters.forge.STATE_DIR", state_dir))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value={"application": "forge"}))
                stack.enter_context(patch.object(adapter, "_assert_uninstall_ownership"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.CONFIG_DIR", config_dir))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.manager_is_running", return_value=False))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.config_snapshot", return_value=None))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.remove_config", side_effect=lambda _manifest: config.unlink(missing_ok=True)))
                adapter.uninstall(purge_data=True)
            self.assertFalse(app.exists())
            self.assertFalse(environment.exists())
            self.assertFalse(state.exists())
            self.assertFalse(data.exists())



    def test_torch_smoke_import_uses_forge_cli_args_and_cpu_mode(self):
        adapter = ForgeAdapter(load_manifest("forge"))
        torch_info = json.dumps(
            {"torch": "2.11.0", "torchvision": "0.26.0", "torchaudio": "2.11.0", "cuda": None}
        )
        with patch(
            "sunshinecloud.adapters.forge.run",
            side_effect=[SimpleNamespace(stdout=torch_info), SimpleNamespace(stdout="")],
        ) as mocked_run:
            adapter._validate_torch("cpu", Path("/opt/sunshinecloud/envs/forge/bin/python"))
        command = mocked_run.call_args_list[1].args[0]
        self.assertEqual(command[:5], [
            shutil.which("runuser"), "--user", "forge", "--", "env"
        ])
        self.assertIn("HOME=/var/lib/sunshinecloud/forge", command)
        self.assertIn("PYTHONNOUSERSITE=1", command)
        self.assertIn("PYTHONDONTWRITEBYTECODE=1", command)
        self.assertIn("torchaudio.__version__", mocked_run.call_args_list[0].args[0][-1])
        cli_args = next(item for item in command if item.startswith("COMMANDLINE_ARGS="))
        self.assertIn("--data-dir /var/lib/sunshinecloud/forge", cli_args)
        self.assertIn("--always-cpu", cli_args)
        self.assertIn("--skip-prepare-environment", cli_args)
        self.assertEqual(command[10], "/opt/sunshinecloud/envs/forge/bin/python")
        self.assertNotIn("import ldm", command[-1])

    def test_upgrade_source_validation_uses_recorded_previous_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app, installed_commit = self._make_minimal_git_source(root)
            manifest = load_manifest("forge")
            previous_repositories = {
                item["name"]: item["commit"] for item in manifest.repositories
            }
            with patch("sunshinecloud.adapters.forge._verify_repository"):
                _verify_source(
                    app,
                    manifest,
                    expected_commit=installed_commit,
                    expected_repositories=previous_repositories,
                )
            with patch("sunshinecloud.adapters.forge._verify_repository"):
                with self.assertRaisesRegex(SunshineCloudError, "source revision mismatch"):
                    _verify_source(app, manifest)


    def test_application_source_uses_previous_record_when_staging_an_upgrade(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = replace(load_manifest("forge"), application_path=str(root / "forge"))
            app = Path(manifest.application_path)
            (app / ".git").mkdir(parents=True)
            (app / "config_states").mkdir()
            (app / "config_states" / "state.json").write_text('{"preserve":true}')
            previous_repositories = {
                item["name"]: item["commit"] for item in manifest.repositories
            }
            previous_record = {
                "commit": "a" * 40,
                "repositories": previous_repositories,
            }
            verified = []
            def fake_verify(source, selected_manifest, **kwargs):
                verified.append((source, kwargs))
            def fake_clone(_repository, _commit, target):
                target.mkdir()
                (target / ".git").mkdir()
            with patch("sunshinecloud.adapters.forge._verify_source", side_effect=fake_verify), \
                 patch("sunshinecloud.adapters.forge._clone_at_commit", side_effect=fake_clone), \
                 patch("sunshinecloud.adapters.forge._install_pinned_repositories"):
                with _application_source(manifest, previous_record=previous_record) as staged:
                    self.assertEqual(staged, app)
                    self.assertEqual(
                        (staged / "config_states" / "state.json").read_text(),
                        '{"preserve":true}',
                    )
            self.assertEqual(verified[0][1]["expected_commit"], "a" * 40)
            self.assertEqual(
                verified[0][1]["expected_repositories"],
                previous_repositories,
            )
            self.assertEqual(verified[1][1], {})


    def test_reconfigure_readiness_failure_restores_previous_running_service(self):
        manifest = load_manifest("forge")
        adapter = ForgeAdapter(manifest)
        data = Path("/var/lib/sunshinecloud/forge")
        record = {
            "backend": "cpu",
            "service_state": "running",
            "python_requirement": "3.10",
            "pytorch": {"torch": "2.11.0", "torchvision": "0.26.0", "torchaudio": "2.11.0", "cuda": None},
        }
        calls = []
        def control(_program, action, _application_id):
            calls.append(action)
            if action == "status" and calls.count("status") == 1:
                raise SunshineCloudError("ERROR (no such process)")
            if action == "status":
                return "sunshinecloud-forge STOPPED"
            return "OK"
        with ExitStack() as stack:
            stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
            stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
            stack.enter_context(patch.object(adapter, "_installation_record", return_value=record))
            stack.enter_context(patch.object(adapter, "_data_root", return_value=data))
            stack.enter_context(patch.object(adapter, "_ensure_data_directories"))
            stack.enter_context(patch("sunshinecloud.adapters.forge.assert_no_symlink_components"))
            stack.enter_context(patch("sunshinecloud.adapters.forge._verify_source"))
            stack.enter_context(patch("sunshinecloud.adapters.forge.secure_tree"))
            stack.enter_context(patch("sunshinecloud.adapters.forge.secure_runtime_metadata"))
            stack.enter_context(patch("sunshinecloud.adapters.forge.verify_application_permissions"))
            stack.enter_context(patch.object(adapter, "_prepare_config_states"))
            stack.enter_context(patch.object(adapter, "_configure_git_safe_directory"))
            stack.enter_context(patch("sunshinecloud.adapters.forge.validate_python_environment", return_value=SimpleNamespace(python=Path("/usr/bin/python3"))))
            stack.enter_context(patch.object(adapter, "_validate_torch"))
            stack.enter_context(patch.object(adapter, "_require_gpu", return_value=True))
            stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.manager_is_running", return_value=True))
            stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.config_snapshot", return_value={"old": "config"}))
            stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.generate_config"))
            stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.control", side_effect=control))
            restore = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.restore_config"))
            wait = stack.enter_context(patch.object(adapter, "wait_for_healthcheck", side_effect=[False, True]))
            set_state = stack.enter_context(patch.object(adapter, "_set_service_state"))
            with self.assertRaisesRegex(SunshineCloudError, "previous service state was restored"):
                adapter.reconfigure_service()
        self.assertEqual(calls, ["status", "status", "start", "stop", "start"])
        self.assertEqual(wait.call_count, 2)
        restore.assert_called_once_with(manifest, {"old": "config"})
        set_state.assert_called_once_with("running")

    def test_source_verification_rejects_symlinked_repository_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "forge"
            app.mkdir()
            (app / ".git").mkdir()
            outside = root / "outside"
            outside.mkdir()
            (app / "repositories").symlink_to(outside, target_is_directory=True)
            with patch("sunshinecloud.adapters.forge.run", side_effect=[
                SimpleNamespace(stdout="https://github.com/lllyasviel/stable-diffusion-webui-forge\n"),
                SimpleNamespace(stdout=load_manifest("forge").commit + "\n"),
                SimpleNamespace(stdout=""),
                SimpleNamespace(stdout=""),
            ]):
                with self.assertRaisesRegex(SunshineCloudError, "repositories directory is missing or unsafe"):
                    _verify_source(app, load_manifest("forge"))


    def test_clone_failure_cleans_staging_without_activating_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "checkout"

            def fake_run(command, **kwargs):
                if command[:2] == ["git", "clone"]:
                    Path(command[-1]).mkdir()
                    raise RuntimeError("injected network/clone failure")
                return SimpleNamespace(stdout="")

            with patch("sunshinecloud.adapters.forge.run", side_effect=fake_run):
                with self.assertRaisesRegex(RuntimeError, "injected network"):
                    _clone_at_commit("https://example.com/repo.git", "a" * 40, target)

            self.assertFalse(target.exists())
            self.assertEqual(list(root.glob(".checkout.clone-*")), [])

    def test_verify_repository_rejects_mismatched_remote_before_checkout_acceptance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch(
                "sunshinecloud.adapters.forge.run",
                return_value=SimpleNamespace(stdout="https://attacker.invalid/other.git\n"),
            ):
                with self.assertRaisesRegex(SunshineCloudError, "repository verification failed"):
                    _verify_repository(root, "https://github.com/lllyasviel/expected.git", "a" * 40)

    def test_config_states_rejects_symlink_without_touching_external_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            application = root / "forge"
            outside = root / "outside"
            application.mkdir()
            outside.mkdir()
            sentinel = outside / "keep.json"
            sentinel.write_text('{"keep":true}', encoding="utf-8")
            (application / "config_states").symlink_to(outside, target_is_directory=True)
            adapter = ForgeAdapter(replace(load_manifest("forge"), application_path=str(application)))
            with self.assertRaisesRegex(SunshineCloudError, "symbolic link"):
                adapter._prepare_config_states(application)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), '{"keep":true}')

    def test_torch_validation_rejects_wrong_backend_metadata_before_service_import(self):
        adapter = ForgeAdapter(load_manifest("forge"))
        actual = {"torch": "2.10.0", "torchvision": "0.26.0", "torchaudio": "2.11.0", "cuda": None}
        with patch(
            "sunshinecloud.adapters.forge.run",
            return_value=SimpleNamespace(stdout=json.dumps(actual)),
        ) as run:
            with self.assertRaisesRegex(SunshineCloudError, "PyTorch runtime mismatch"):
                adapter._validate_torch("cpu", Path("/tmp/forge-python"))
        run.assert_called_once()

    def test_failed_forge_upgrade_dependency_install_restores_record_config_and_running_service(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = replace(
                load_manifest("forge"),
                application_path=str(root / "app"),
                environment_path=str(root / "env"),
                data_path=str(root / "data"),
            )
            adapter = ForgeAdapter(manifest)
            app = Path(manifest.application_path)
            app.mkdir()
            data = Path(manifest.data_path)
            data.mkdir()
            state_dir = root / "state"
            state_dir.mkdir()
            state_path = state_dir / "forge.json"
            previous_record = {
                "application": "forge",
                "commit": "a" * 40,
                "backend": "cpu",
                "service_state": "running",
            }
            previous_bytes = (json.dumps(previous_record) + "\n").encode()
            state_path.write_bytes(previous_bytes)

            @contextmanager
            def interrupted_environment(_path, _python, **kwargs):
                staging = root / "staging-environment"
                staging.mkdir()
                try:
                    kwargs["configure"](staging)
                    yield SimpleNamespace(python_version="3.10.22", packages=(), conda_packages=())
                finally:
                    shutil.rmtree(staging, ignore_errors=True)

            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.STATE_DIR", state_dir))
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                stack.enter_context(patch.object(adapter, "validate"))
                stack.enter_context(patch.object(adapter, "_installation_report", return_value={"state": "running", "issues": []}))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value=previous_record))
                stack.enter_context(patch.object(adapter, "_data_root", return_value=data))
                stack.enter_context(patch.object(adapter, "_ensure_data_directories"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.install_system_packages"))
                stack.enter_context(patch("sunshinecloud.adapters.forge._application_source", return_value=nullcontext(app)))
                stack.enter_context(patch("sunshinecloud.adapters.forge.install_pytorch"))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.install_python_requirements",
                    side_effect=SunshineCloudError("injected uv dependency installation failure"),
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.create_python_environment",
                    side_effect=interrupted_environment,
                ))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.config_snapshot", return_value={"old": "config"}))
                control = stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.supervisor.control",
                    side_effect=["RUNNING", "OK", "OK"],
                ))
                restore = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.restore_config"))
                stack.enter_context(patch.object(adapter, "wait_for_healthcheck", return_value=True))
                stack.enter_context(patch("sunshinecloud.adapters.forge.os.chown"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.grp.getgrnam", return_value=SimpleNamespace(gr_gid=0)))
                with self.assertRaisesRegex(SunshineCloudError, "injected uv dependency installation failure"):
                    adapter.install("cpu", force=True)

            self.assertEqual(state_path.read_bytes(), previous_bytes)
            self.assertEqual(control.call_args_list[-1].args[1], "start")
            restore.assert_called_once()
            self.assertTrue(app.is_dir())
            self.assertFalse((root / "staging-environment").exists())

    def test_uninstall_preparation_failure_restores_config_and_running_service(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, app, environment, data, config_dir, state_dir, config, state = self._prepare_uninstall_fixture(root)
            adapter = ForgeAdapter(manifest)
            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                stack.enter_context(patch("sunshinecloud.adapters.forge.STATE_DIR", state_dir))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value={"application": "forge"}))
                stack.enter_context(patch.object(adapter, "_assert_uninstall_ownership"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.CONFIG_DIR", config_dir))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.manager_is_running", return_value=True))
                control = stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.supervisor.control",
                    side_effect=["RUNNING", "OK", "STOPPED", "OK"],
                ))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.config_snapshot", return_value={"old": "config"}))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.supervisor.remove_config",
                    side_effect=lambda _manifest: config.unlink(missing_ok=True),
                ))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.shutil.copytree",
                    side_effect=OSError("injected config_states preservation failure"),
                ))
                restore = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.restore_config"))
                stack.enter_context(patch.object(adapter, "wait_for_healthcheck", return_value=True))
                with self.assertRaisesRegex(OSError, "config_states preservation failure"):
                    adapter.uninstall()

            restore.assert_called_once()
            self.assertEqual(control.call_args_list[-1].args[1], "start")
            self.assertTrue(app.is_dir())
            self.assertTrue(environment.is_dir())
            self.assertTrue(state.is_file())
            self.assertTrue((data / "models" / "keep.safetensors").is_file())

    def test_uninstall_removal_failure_reports_failure_and_restores_running_service_when_intact(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, app, environment, data, config_dir, state_dir, config, state = self._prepare_uninstall_fixture(root)
            adapter = ForgeAdapter(manifest)
            original_rmtree = shutil.rmtree

            def fail_application_removal(path, *args, **kwargs):
                if Path(path) == app:
                    raise OSError("injected source removal failure")
                return original_rmtree(path, *args, **kwargs)

            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                stack.enter_context(patch("sunshinecloud.adapters.forge.STATE_DIR", state_dir))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value={"application": "forge"}))
                stack.enter_context(patch.object(adapter, "_assert_uninstall_ownership"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.CONFIG_DIR", config_dir))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.manager_is_running", return_value=True))
                control = stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.supervisor.control",
                    side_effect=["RUNNING", "OK", "STOPPED", "OK"],
                ))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.config_snapshot", return_value={"old": "config"}))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.supervisor.remove_config",
                    side_effect=lambda _manifest: config.unlink(missing_ok=True),
                ))
                stack.enter_context(patch("sunshinecloud.adapters.forge.pwd.getpwnam", return_value=SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())))
                stack.enter_context(patch("sunshinecloud.adapters.forge.os.chown"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.shutil.rmtree", side_effect=fail_application_removal))
                restore = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.restore_config"))
                stack.enter_context(patch.object(adapter, "wait_for_healthcheck", return_value=True))
                with self.assertRaisesRegex(OSError, "source removal failure"):
                    adapter.uninstall()

            restore.assert_called_once()
            self.assertEqual(control.call_args_list[-1].args[1], "start")
            self.assertTrue(app.is_dir())
            self.assertTrue(environment.is_dir())
            self.assertTrue(state.is_file())
            self.assertFalse((data / "config_states").exists())

    def test_purge_refuses_symlinked_data_root_without_touching_external_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = replace(
                load_manifest("forge"),
                application_path=str(root / "app"),
                environment_path=str(root / "env"),
                data_path=str(root / "data"),
            )
            app = Path(manifest.application_path)
            environment = Path(manifest.environment_path)
            app.mkdir()
            environment.mkdir()
            outside = root / "outside"
            outside.mkdir()
            sentinel = outside / "keep.txt"
            sentinel.write_text("preserve", encoding="utf-8")
            Path(manifest.data_path).symlink_to(outside, target_is_directory=True)
            state_dir = root / "state"
            state_dir.mkdir()
            adapter = ForgeAdapter(manifest)
            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.STATE_DIR", state_dir))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value={"application": "forge"}))
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                with self.assertRaisesRegex(SunshineCloudError, "symbolic link"):
                    adapter.uninstall(purge_data=True)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "preserve")
            self.assertTrue(app.is_dir())
            self.assertTrue(environment.is_dir())

    def test_uninstall_supervisor_stop_failure_leaves_all_managed_paths_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, app, environment, data, config_dir, state_dir, config, state = self._prepare_uninstall_fixture(root)
            adapter = ForgeAdapter(manifest)
            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                stack.enter_context(patch("sunshinecloud.adapters.forge.STATE_DIR", state_dir))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value={"application": "forge"}))
                stack.enter_context(patch.object(adapter, "_assert_uninstall_ownership"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.CONFIG_DIR", config_dir))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.manager_is_running", return_value=True))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.supervisor.control",
                    side_effect=["RUNNING", SunshineCloudError("injected Supervisor stop failure")],
                ))
                remove = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.remove_config"))
                with self.assertRaisesRegex(SunshineCloudError, "Supervisor stop failure"):
                    adapter.uninstall()

            remove.assert_not_called()
            self.assertTrue(app.is_dir())
            self.assertTrue(environment.is_dir())
            self.assertTrue(state.is_file())
            self.assertTrue((data / "models" / "keep.safetensors").is_file())
            self.assertTrue(config.is_file())

    def test_uninstall_record_removal_failure_is_reported_as_partial_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, app, environment, data, config_dir, state_dir, config, state = self._prepare_uninstall_fixture(root)
            adapter = ForgeAdapter(manifest)
            original_unlink = Path.unlink

            def fail_record_unlink(path, *args, **kwargs):
                if Path(path) == state:
                    raise OSError("injected install-record removal failure")
                return original_unlink(path, *args, **kwargs)

            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                stack.enter_context(patch("sunshinecloud.adapters.forge.STATE_DIR", state_dir))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value={"application": "forge"}))
                stack.enter_context(patch.object(adapter, "_assert_uninstall_ownership"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.CONFIG_DIR", config_dir))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.manager_is_running", return_value=False))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.config_snapshot", return_value=None))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.supervisor.remove_config",
                    side_effect=lambda _manifest: config.unlink(missing_ok=True),
                ))
                stack.enter_context(patch("sunshinecloud.adapters.forge.pwd.getpwnam", return_value=SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())))
                stack.enter_context(patch("sunshinecloud.adapters.forge.os.chown"))
                stack.enter_context(patch("pathlib.Path.unlink", new=fail_record_unlink))
                restore = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.restore_config"))
                with self.assertRaisesRegex(SunshineCloudError, "rollback incomplete.*partially removed"):
                    adapter.uninstall()

            restore.assert_called_once()
            self.assertFalse(app.exists())
            self.assertFalse(environment.exists())
            self.assertTrue(state.is_file())
            self.assertTrue((data / "models" / "keep.safetensors").is_file())
            self.assertFalse((data / "config_states").exists())

    def test_uninstall_snapshot_failure_does_not_stop_running_service(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, app, environment, data, config_dir, state_dir, config, state = self._prepare_uninstall_fixture(root)
            adapter = ForgeAdapter(manifest)
            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                stack.enter_context(patch("sunshinecloud.adapters.forge.STATE_DIR", state_dir))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value={"application": "forge"}))
                stack.enter_context(patch.object(adapter, "_assert_uninstall_ownership"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.CONFIG_DIR", config_dir))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.manager_is_running", return_value=True))
                control = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.control"))
                stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.supervisor.config_snapshot",
                    side_effect=OSError("injected Supervisor config snapshot failure"),
                ))
                remove = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.remove_config"))
                with self.assertRaisesRegex(OSError, "config snapshot failure"):
                    adapter.uninstall()

            control.assert_not_called()
            remove.assert_not_called()
            self.assertTrue(app.is_dir())
            self.assertTrue(environment.is_dir())
            self.assertTrue(state.is_file())
            self.assertTrue((data / "models" / "keep.safetensors").is_file())
            self.assertTrue(config.is_file())

    def test_start_readiness_failure_stops_service_disables_autostart_and_records_stopped(self):
        adapter = ForgeAdapter(load_manifest("forge"))
        record = {"backend": "cpu", "service_state": "stopped"}
        with ExitStack() as stack:
            stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
            stack.enter_context(patch.object(adapter, "_installation_report", return_value={"state": "stopped", "issues": []}))
            stack.enter_context(patch.object(adapter, "_installation_record", return_value=record))
            stack.enter_context(patch.object(adapter, "_require_gpu"))
            generate = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.generate_config_for_lifecycle"))
            control = stack.enter_context(patch(
                "sunshinecloud.adapters.forge.supervisor.control",
                side_effect=["STOPPED", "OK", "RUNNING", "OK", "STOPPED"],
            ))
            stack.enter_context(patch.object(adapter, "wait_for_healthcheck", return_value=False))
            set_state = stack.enter_context(patch.object(adapter, "_set_service_state"))
            with self.assertRaisesRegex(SunshineCloudError, "HTTP readiness.*autostart disabled"):
                adapter.start()

        self.assertEqual([call.kwargs["autostart"] for call in generate.call_args_list], [True, False])
        self.assertEqual(control.call_args_list[-1].args[1], "status")
        set_state.assert_called_once_with("stopped")

    def test_restart_readiness_failure_stops_service_disables_autostart_and_records_stopped(self):
        adapter = ForgeAdapter(load_manifest("forge"))
        record = {"backend": "cpu", "service_state": "running"}
        with ExitStack() as stack:
            stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
            stack.enter_context(patch.object(adapter, "_installation_report", return_value={"state": "running", "issues": []}))
            stack.enter_context(patch.object(adapter, "_installation_record", return_value=record))
            stack.enter_context(patch.object(adapter, "_require_gpu"))
            generate = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.generate_config_for_lifecycle"))
            control = stack.enter_context(patch(
                "sunshinecloud.adapters.forge.supervisor.control",
                side_effect=["RUNNING", "OK", "RUNNING", "OK", "STOPPED"],
            ))
            stack.enter_context(patch.object(adapter, "wait_for_healthcheck", return_value=False))
            set_state = stack.enter_context(patch.object(adapter, "_set_service_state"))
            with self.assertRaisesRegex(SunshineCloudError, "HTTP readiness.*autostart disabled"):
                adapter.restart()

        self.assertEqual([call.kwargs["autostart"] for call in generate.call_args_list], [True, False])
        self.assertEqual(control.call_args_list[-1].args[1], "status")
        set_state.assert_called_once_with("stopped")

    def test_start_stop_rollback_failure_records_unhealthy_not_stopped(self):
        adapter = ForgeAdapter(load_manifest("forge"))
        record = {"backend": "cpu", "service_state": "stopped"}
        with ExitStack() as stack:
            stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
            stack.enter_context(patch.object(adapter, "_installation_report", return_value={"state": "stopped", "issues": []}))
            stack.enter_context(patch.object(adapter, "_installation_record", return_value=record))
            stack.enter_context(patch.object(adapter, "_require_gpu"))
            generate = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.generate_config_for_lifecycle"))
            stack.enter_context(patch(
                "sunshinecloud.adapters.forge.supervisor.control",
                side_effect=["STOPPED", "OK", "RUNNING", SunshineCloudError("injected stop failure")],
            ))
            stack.enter_context(patch.object(adapter, "wait_for_healthcheck", return_value=False))
            set_state = stack.enter_context(patch.object(adapter, "_set_service_state"))
            with self.assertRaisesRegex(SunshineCloudError, "rollback incomplete"):
                adapter.start()

        self.assertEqual([call.kwargs["autostart"] for call in generate.call_args_list], [True, False])
        set_state.assert_called_once_with("unhealthy")

    def test_install_record_write_failure_restores_previous_record_config_and_running_service(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = replace(
                load_manifest("forge"),
                application_path=str(root / "app"),
                environment_path=str(root / "env"),
                data_path=str(root / "data"),
            )
            adapter = ForgeAdapter(manifest)
            application = Path(manifest.application_path)
            application.mkdir()
            environment = Path(manifest.environment_path)
            environment.mkdir()
            data = Path(manifest.data_path)
            data.mkdir()
            state_dir = root / "state"
            state_dir.mkdir()
            state_path = state_dir / "forge.json"
            previous_record = {
                "application": "forge",
                "commit": "a" * 40,
                "backend": "cpu",
                "service_state": "running",
            }
            previous_bytes = (json.dumps(previous_record) + "\n").encode()
            state_path.write_bytes(previous_bytes)
            validated = SimpleNamespace(
                python=environment / "bin/python",
                python_version="3.10.22",
                packages=("joblib==1.4.2",),
                conda_packages=(),
            )

            def write_then_fail(record):
                state_path.write_text(json.dumps(record), encoding="utf-8")
                raise OSError("injected install-record commit failure")

            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge.STATE_DIR", state_dir))
                stack.enter_context(patch("sunshinecloud.adapters.forge.require_administrator"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.application_lock", return_value=nullcontext()))
                stack.enter_context(patch.object(adapter, "validate"))
                stack.enter_context(patch.object(adapter, "_installation_report", return_value={"state": "running", "issues": []}))
                stack.enter_context(patch.object(adapter, "_installation_record", return_value=previous_record))
                stack.enter_context(patch.object(adapter, "_data_root", return_value=data))
                stack.enter_context(patch.object(adapter, "_ensure_data_directories"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.install_system_packages"))
                stack.enter_context(patch("sunshinecloud.adapters.forge._application_source", return_value=nullcontext(application)))
                stack.enter_context(patch("sunshinecloud.adapters.forge.install_pytorch"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.install_python_requirements"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.install_python_packages"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.create_python_environment", return_value=nullcontext()))
                stack.enter_context(patch("sunshinecloud.adapters.forge.secure_tree"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.secure_runtime_metadata"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.verify_application_permissions"))
                stack.enter_context(patch.object(adapter, "_prepare_config_states"))
                stack.enter_context(patch.object(adapter, "_configure_git_safe_directory"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.validate_python_environment", return_value=validated))
                stack.enter_context(patch.object(adapter, "_validate_torch"))
                stack.enter_context(patch.object(adapter, "_require_gpu", return_value=True))
                stack.enter_context(patch.object(adapter, "_write_record", side_effect=write_then_fail))
                stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.config_snapshot", return_value={"old": "config"}))
                generate = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.generate_config"))
                control = stack.enter_context(patch(
                    "sunshinecloud.adapters.forge.supervisor.control",
                    side_effect=["RUNNING", "OK", "OK"],
                ))
                restore = stack.enter_context(patch("sunshinecloud.adapters.forge.supervisor.restore_config"))
                stack.enter_context(patch.object(adapter, "wait_for_healthcheck", return_value=True))
                stack.enter_context(patch("sunshinecloud.adapters.forge.os.chown"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.grp.getgrnam", return_value=SimpleNamespace(gr_gid=0)))
                with self.assertRaisesRegex(OSError, "install-record commit failure"):
                    adapter.install("cpu", force=True)

            self.assertEqual(state_path.read_bytes(), previous_bytes)
            restore.assert_called_once()
            generate.assert_not_called()
            self.assertEqual(control.call_args_list[-1].args[1], "start")
            self.assertTrue(application.is_dir())
            self.assertTrue(environment.is_dir())

    def test_source_backup_cleanup_failure_does_not_rollback_committed_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            application = root / "app"
            application.mkdir()
            (application / ".git").mkdir()
            (application / "old.txt").write_text("old", encoding="utf-8")
            data = root / "data"
            data.mkdir()
            manifest = replace(
                load_manifest("forge"),
                application_path=str(application),
                data_path=str(data),
            )

            def clone(_repository, _commit, destination):
                destination.mkdir()
                (destination / "new.txt").write_text("new", encoding="utf-8")

            original_rmtree = shutil.rmtree

            def fail_backup_cleanup(path, *args, **kwargs):
                if Path(path).name.startswith(".app.backup-"):
                    raise OSError("injected backup cleanup failure")
                return original_rmtree(path, *args, **kwargs)

            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge._clone_at_commit", side_effect=clone))
                stack.enter_context(patch("sunshinecloud.adapters.forge._install_pinned_repositories"))
                stack.enter_context(patch("sunshinecloud.adapters.forge._verify_source"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.shutil.rmtree", side_effect=fail_backup_cleanup))
                with _application_source(manifest) as staged:
                    self.assertTrue((staged / "new.txt").is_file())

            self.assertTrue((application / "new.txt").is_file())
            self.assertFalse((application / "old.txt").exists())
            self.assertEqual(len(list(root.glob(".app.backup-*"))), 1)

    def test_persistent_config_states_cleanup_failure_keeps_hidden_recovery_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            application = root / "app"
            application.mkdir()
            (application / ".git").mkdir()
            (application / "old.txt").write_text("old", encoding="utf-8")
            data = root / "data"
            persistent = data / "config_states"
            persistent.mkdir(parents=True)
            (persistent / "keep.json").write_text("{}", encoding="utf-8")
            manifest = replace(
                load_manifest("forge"),
                application_path=str(application),
                data_path=str(data),
            )

            def clone(_repository, _commit, destination):
                destination.mkdir()
                (destination / "new.txt").write_text("new", encoding="utf-8")

            original_rmtree = shutil.rmtree

            def fail_persistent_backup_cleanup(path, *args, **kwargs):
                if Path(path).name.startswith(".config_states.backup-"):
                    raise OSError("injected persistent config_states cleanup failure")
                return original_rmtree(path, *args, **kwargs)

            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge._clone_at_commit", side_effect=clone))
                stack.enter_context(patch("sunshinecloud.adapters.forge._install_pinned_repositories"))
                stack.enter_context(patch("sunshinecloud.adapters.forge._verify_source"))
                stack.enter_context(patch("sunshinecloud.adapters.forge.shutil.rmtree", side_effect=fail_persistent_backup_cleanup))
                with _application_source(manifest) as staged:
                    self.assertTrue((staged / "config_states" / "keep.json").is_file())

            self.assertTrue((application / "new.txt").is_file())
            self.assertFalse(persistent.exists())
            recovery = list(data.glob(".config_states.backup-*"))
            self.assertEqual(len(recovery), 1)
            self.assertTrue((recovery[0] / "keep.json").is_file())

    def test_source_transaction_failure_restores_persistent_config_states(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            application = root / "app"
            application.mkdir()
            (application / ".git").mkdir()
            (application / "old.txt").write_text("old", encoding="utf-8")
            data = root / "data"
            persistent = data / "config_states"
            persistent.mkdir(parents=True)
            (persistent / "keep.json").write_text("{}", encoding="utf-8")
            manifest = replace(
                load_manifest("forge"),
                application_path=str(application),
                data_path=str(data),
            )

            def clone(_repository, _commit, destination):
                destination.mkdir()
                (destination / "new.txt").write_text("new", encoding="utf-8")

            with ExitStack() as stack:
                stack.enter_context(patch("sunshinecloud.adapters.forge._clone_at_commit", side_effect=clone))
                stack.enter_context(patch("sunshinecloud.adapters.forge._install_pinned_repositories"))
                stack.enter_context(patch("sunshinecloud.adapters.forge._verify_source"))
                with self.assertRaisesRegex(RuntimeError, "injected install failure"):
                    with _application_source(manifest):
                        raise RuntimeError("injected install failure")

            self.assertTrue((application / "old.txt").is_file())
            self.assertFalse((application / "new.txt").exists())
            self.assertTrue((persistent / "keep.json").is_file())
            self.assertEqual(list(data.glob(".config_states.backup-*")), [])

if __name__ == "__main__":
    unittest.main()
