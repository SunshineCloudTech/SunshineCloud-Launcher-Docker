import json
import os
from types import SimpleNamespace
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sunshinecloud import runtime
from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.manifest import load_manifest


class RuntimeTest(unittest.TestCase):
    def _make_bundled_tools(self, root: Path) -> Path:
        bundle = root / "bundled"
        bundle.mkdir()
        tools = {}
        for name, version, release, output in (
            ("micromamba", "2.10.0", "2.10.0-1", "2.10.0"),
            ("uv", "0.14.0", "0.14.0", "uv 0.14.0"),
        ):
            binary = bundle / name
            binary.write_bytes(f"bundled-{name}".encode())
            tools[name] = {
                "release": release,
                "version": version,
                "version_output": output,
                "source": f"https://example.invalid/{name}",
                "sha256_source": f"https://example.invalid/{name}.sha256",
                "binary_sha256": runtime.sha256(binary),
            }
            if name == "uv":
                tools[name]["archive_sha256"] = "a" * 64
        (bundle / "manifest.json").write_text(
            json.dumps({
                "schema_version": 1,
                "architecture": "amd64",
                "tools": tools,
            }),
            encoding="utf-8",
        )
        return bundle

    def test_init_runtime_installs_verified_package_bundled_tools_without_downloads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = self._make_bundled_tools(root)
            base = root / "opt" / "sunshinecloud"

            commands = []

            def fake_run(command, **_kwargs):
                commands.append(command)
                executable = Path(command[0]).name
                tool = "uv" if executable.startswith(".uv.") or executable == "uv" else "micromamba"
                version = "uv 0.14.0" if tool == "uv" else "2.10.0"
                return subprocess.CompletedProcess(command, 0, version + "\n")

            with patch("sunshinecloud.runtime.BUNDLED_TOOLS_DIR", bundle), patch(
                "sunshinecloud.runtime.run", side_effect=fake_run
            ):
                record = runtime.initialize_core_tools(base)

            self.assertEqual((base / "bin/micromamba").read_bytes(), b"bundled-micromamba")
            self.assertEqual((base / "bin/uv").read_bytes(), b"bundled-uv")
            self.assertEqual(record["micromamba"]["release"], "2.10.0-1")
            self.assertEqual(record["uv"]["archive_sha256"], "a" * 64)
            self.assertEqual(record["base_environment"]["root_prefix"], str(base))
            self.assertEqual(record["base_environment"]["python"], "not-installed")
            self.assertFalse((base / "bin" / "python").exists())
            self.assertTrue(any(command[1:] == ["info"] for command in commands if Path(command[0]).name == "micromamba"))
            self.assertFalse(any(command[1:3] == ["install", "--name"] for command in commands))
            self.assertEqual(
                json.loads((base / "release-tools.json").read_text()),
                record,
            )
            self.assertEqual((base / "bin/micromamba").stat().st_mode & 0o777, 0o755)
            self.assertEqual((base / "bin/uv").stat().st_mode & 0o777, 0o755)

    def test_init_runtime_preserves_legacy_base_python_without_using_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = self._make_bundled_tools(root)
            base = root / "opt" / "sunshinecloud"
            (base / "bin").mkdir(parents=True)
            legacy_python = base / "bin" / "python"
            legacy_python.write_text("legacy base python marker", encoding="utf-8")

            def fake_run(command, **_kwargs):
                executable = Path(command[0]).name
                tool = "uv" if executable.startswith(".uv.") or executable == "uv" else "micromamba"
                version = "uv 0.14.0" if tool == "uv" else "2.10.0"
                return subprocess.CompletedProcess(command, 0, version + "\n")

            with patch("sunshinecloud.runtime.BUNDLED_TOOLS_DIR", bundle), patch(
                "sunshinecloud.runtime.run", side_effect=fake_run
            ):
                record = runtime.initialize_core_tools(base)

            self.assertEqual(legacy_python.read_text(encoding="utf-8"), "legacy base python marker")
            self.assertEqual(record["base_environment"]["python"], "legacy-present")

    def test_init_runtime_preserves_known_old_tools_until_bundle_is_verified_and_replaces_them(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = self._make_bundled_tools(root)
            base = root / "opt" / "sunshinecloud"
            bin_dir = base / "bin"
            bin_dir.mkdir(parents=True)
            old_mamba = bin_dir / "micromamba"
            old_uv = bin_dir / "uv"
            old_mamba.write_bytes(b"old-managed-micromamba")
            old_uv.write_bytes(b"old-managed-uv")
            runtime.record_install(base / "release-tools.json", {
                "micromamba": {"sha256": runtime.sha256(old_mamba), "version": "2.9.0"},
                "uv": {"sha256": runtime.sha256(old_uv), "version": "0.13.0"},
            })

            def fake_run(command, **_kwargs):
                executable = Path(command[0]).name
                tool = "uv" if executable.startswith(".uv.") or executable == "uv" else "micromamba"
                version = "uv 0.14.0" if tool == "uv" else "2.10.0"
                return subprocess.CompletedProcess(command, 0, version + "\n")

            with patch("sunshinecloud.runtime.BUNDLED_TOOLS_DIR", bundle), patch(
                "sunshinecloud.runtime.run", side_effect=fake_run
            ):
                runtime.initialize_core_tools(base)

            self.assertEqual(old_mamba.read_bytes(), b"bundled-micromamba")
            self.assertEqual(old_uv.read_bytes(), b"bundled-uv")
            self.assertEqual(list(bin_dir.glob("*.backup-*")), [])
            self.assertEqual(list(bin_dir.glob("*.staging-*")), [])

    def test_init_runtime_refuses_to_overwrite_unrecorded_existing_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = self._make_bundled_tools(root)
            base = root / "opt" / "sunshinecloud"
            bin_dir = base / "bin"
            bin_dir.mkdir(parents=True)
            existing = bin_dir / "micromamba"
            existing.write_bytes(b"operator-managed-binary")

            def fake_run(command, **_kwargs):
                executable = Path(command[0]).name
                tool = "uv" if executable.startswith(".uv.") or executable == "uv" else "micromamba"
                version = "uv 0.14.0" if tool == "uv" else "2.10.0"
                return subprocess.CompletedProcess(command, 0, version + "\n")

            with patch("sunshinecloud.runtime.BUNDLED_TOOLS_DIR", bundle), patch(
                "sunshinecloud.runtime.run", side_effect=fake_run
            ):
                with self.assertRaisesRegex(SunshineCloudError, "refusing to overwrite"):
                    runtime.initialize_core_tools(base)
            self.assertEqual(existing.read_bytes(), b"operator-managed-binary")
            self.assertFalse((bin_dir / "uv").exists())

    def test_init_runtime_retains_recovery_backup_when_rollback_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = self._make_bundled_tools(root)
            base = root / "opt" / "sunshinecloud"
            bin_dir = base / "bin"
            bin_dir.mkdir(parents=True)
            old_mamba = bin_dir / "micromamba"
            old_uv = bin_dir / "uv"
            old_mamba.write_bytes(b"old-managed-micromamba")
            old_uv.write_bytes(b"old-managed-uv")
            runtime.record_install(base / "release-tools.json", {
                "micromamba": {"sha256": runtime.sha256(old_mamba), "version": "2.9.0"},
                "uv": {"sha256": runtime.sha256(old_uv), "version": "0.13.0"},
            })

            def fake_run(command, **_kwargs):
                executable = Path(command[0]).name
                tool = "uv" if executable.startswith(".uv.") or executable == "uv" else "micromamba"
                version = "uv 0.14.0 (x86_64-unknown-linux-gnu)" if tool == "uv" else "2.10.0"
                return subprocess.CompletedProcess(command, 0, version + "\n")

            original_replace = runtime.os.replace
            failed_restore = False

            def controlled_replace(source, destination):
                nonlocal failed_restore
                source_path = Path(source)
                if source_path.name.startswith(".uv.backup-") and not failed_restore:
                    failed_restore = True
                    raise OSError("injected uv backup restore failure")
                return original_replace(source, destination)

            with patch("sunshinecloud.runtime.BUNDLED_TOOLS_DIR", bundle), patch(
                "sunshinecloud.runtime.run", side_effect=fake_run
            ), patch(
                "sunshinecloud.runtime.record_install",
                side_effect=SunshineCloudError("injected record write failure"),
            ), patch("sunshinecloud.runtime.os.replace", side_effect=controlled_replace):
                with self.assertRaisesRegex(
                    SunshineCloudError,
                    "Recovery backups were retained",
                ) as raised:
                    runtime.initialize_core_tools(base)

            self.assertIn("injected uv backup restore failure", str(raised.exception))
            self.assertEqual(old_mamba.read_bytes(), b"old-managed-micromamba")
            retained = list(bin_dir.glob(".uv.backup-*"))
            self.assertEqual(len(retained), 1)
            self.assertEqual(retained[0].read_bytes(), b"old-managed-uv")
            self.assertFalse(old_uv.exists())

    def test_init_runtime_rejects_corrupt_package_bundled_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = self._make_bundled_tools(root)
            (bundle / "uv").write_bytes(b"tampered")
            base = root / "opt" / "sunshinecloud"

            def fake_run(command, **_kwargs):
                return subprocess.CompletedProcess(command, 0, "2.10.0\n")

            with patch("sunshinecloud.runtime.BUNDLED_TOOLS_DIR", bundle), patch(
                "sunshinecloud.runtime.run", side_effect=fake_run
            ):
                with self.assertRaisesRegex(SunshineCloudError, "uv checksum mismatch"):
                    runtime.initialize_core_tools(base)
            self.assertFalse((base / "bin/micromamba").exists())
            self.assertFalse((base / "bin/uv").exists())

    def test_install_pytorch_checks_cp310_abi_before_micromamba_uv_install(self):
        spec = load_manifest("automatic1111").pytorch["cuda-12.6"]
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "envs" / "automatic1111"
            (environment / "bin").mkdir(parents=True)
            (environment / "bin" / "python").touch()
            with (
                patch(
                    "sunshinecloud.runtime.run",
                    return_value=SimpleNamespace(
                        stdout='{"version":"3.10","soabi":"cpython-310-x86_64-linux-gnu"}'
                    ),
                ) as run_mock,
                patch("sunshinecloud.runtime._install_uv_specs") as install_mock,
            ):
                runtime.install_pytorch(environment, spec)
            run_mock.assert_called_once()
            install_mock.assert_called_once()
            self.assertTrue((environment / runtime._PYTORCH_UV_POLICY_FILE).is_file())

    def test_install_pytorch_rejects_python_abi_mismatch_before_install(self):
        spec = load_manifest("comfyui").pytorch["cuda-13.0"]
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "envs" / "comfyui"
            (environment / "bin").mkdir(parents=True)
            (environment / "bin" / "python").touch()
            with (
                patch(
                    "sunshinecloud.runtime.run",
                    return_value=SimpleNamespace(
                        stdout='{"version":"3.10","soabi":"cpython-310-x86_64-linux-gnu"}'
                    ),
                ),
                patch("sunshinecloud.runtime._install_uv_specs") as install_mock,
            ):
                with self.assertRaisesRegex(SunshineCloudError, "expected cp313"):
                    runtime.install_pytorch(environment, spec)
            install_mock.assert_not_called()
            self.assertFalse((environment / runtime._PYTORCH_UV_POLICY_FILE).exists())

    @patch("sunshinecloud.runtime.run")
    def test_pytorch_backend_configuration_comes_from_manifest(self, run_mock):
        manifest = load_manifest("automatic1111")
        spec = manifest.pytorch["cuda-12.8"]
        observed = {}

        def capture(command, **kwargs):
            if Path(command[0]).name == "python" and len(command) >= 3 and command[1] == "-c":
                return subprocess.CompletedProcess(
                    command,
                    0,
                    '{"version":"3.10","soabi":"cpython-310-x86_64-linux-gnu"}',
                )
            observed["command"] = command
            observed["yaml"] = Path(command[-1]).read_text(encoding="utf-8")
            observed["environment"] = kwargs.get("env")
            return subprocess.CompletedProcess(command, 0, "")

        run_mock.side_effect = capture
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "envs" / "automatic1111"
            (environment / "bin").mkdir(parents=True)
            (environment / "bin" / "python").touch()
            runtime.install_pytorch(environment, spec)
            self.assertEqual(observed["command"][1:3], ["env", "update"])
            self.assertIn("--use-uv", observed["command"])
            self.assertIn("--yes", observed["command"])
            self.assertIn("torch==2.11.0", observed["yaml"])
            self.assertIn("  - uv", observed["yaml"])
            self.assertIn("torchvision==0.26.0", observed["yaml"])
            self.assertNotIn("--index-url", observed["yaml"])
            self.assertNotIn("https://download.pytorch.org/whl/cu128", observed["yaml"])
            constraints_path = Path(observed["environment"]["UV_CONSTRAINT"])
            self.assertEqual(
                observed["environment"],
                {
                    "UV_INDEX": "https://download.pytorch.org/whl/cu128",
                    "UV_DEFAULT_INDEX": "https://pypi.org/simple",
                    "UV_INDEX_STRATEGY": "first-index",
                    "UV_CONSTRAINT": str(constraints_path),
                },
            )
            self.assertEqual(
                constraints_path.read_text(encoding="utf-8"),
                "torch==2.11.0+cu128\ntorchvision==0.26.0+cu128\ntorchaudio==2.11.0+cu128\n",
            )
            policy = json.loads((environment / runtime._PYTORCH_UV_POLICY_FILE).read_text(encoding="utf-8"))
            self.assertEqual(policy["index_url"], spec.index_url)
            self.assertEqual(spec.verification, "unverified")

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_followup_requirements_keep_pytorch_index_and_constraints(self, run_mock, _ensure_mock):
        spec = load_manifest("automatic1111").pytorch["cpu"]
        observed_envs = []

        def capture(command, **kwargs):
            if Path(command[0]).name == "python" and len(command) >= 3 and command[1] == "-c":
                return subprocess.CompletedProcess(
                    command,
                    0,
                    '{"version":"3.10","soabi":"cpython-310-x86_64-linux-gnu"}',
                )
            if command[1:3] == ["env", "update"]:
                observed_envs.append(kwargs.get("env"))
            return subprocess.CompletedProcess(command, 0, "")

        run_mock.side_effect = capture
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "envs" / "automatic1111"
            (environment / "bin").mkdir(parents=True)
            (environment / "bin" / "python").touch()
            requirements = Path(directory) / "requirements.txt"
            requirements.write_text("fastapi>=0.90\n", encoding="utf-8")
            runtime.install_pytorch(environment, spec)
            runtime.install_python_requirements(environment, [requirements])

            self.assertEqual(len(observed_envs), 2)
            initial_environment, followup_environment = observed_envs
            self.assertEqual(initial_environment["UV_INDEX"], spec.index_url)
            self.assertEqual(initial_environment["UV_INDEX_STRATEGY"], "first-index")
            for key in ("UV_INDEX", "UV_INDEX_STRATEGY"):
                self.assertNotIn(key, followup_environment)
            self.assertEqual(followup_environment["UV_DEFAULT_INDEX"], "https://pypi.org/simple")
            constraints_path = Path(followup_environment["UV_CONSTRAINT"])
            self.assertTrue(constraints_path.is_file())
            self.assertEqual(
                constraints_path.read_text(encoding="utf-8"),
                "torch==2.11.0+cpu\ntorchvision==0.26.0+cpu\ntorchaudio==2.11.0+cpu\n",
            )

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_requirements_install_in_declared_order_and_exclude_torch(
        self, run_mock, _ensure_mock
    ):
        observed = []

        def observe(command, **_kwargs):
            if command[1:3] == ["env", "update"]:
                observed.append(Path(command[-1]).read_text(encoding="utf-8"))
            return subprocess.CompletedProcess(command, 0, "")

        run_mock.side_effect = observe
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "requirements_versions.txt"
            second = Path(directory) / "requirements.txt"
            first.write_text("torch\nPillow==9.5.0\n", encoding="utf-8")
            second.write_text("torchvision\nfastapi>=0.90\n", encoding="utf-8")
            environment = Path(directory) / "envs" / "automatic1111"
            (environment / "bin").mkdir(parents=True)
            (environment / "bin" / "python").touch()
            runtime.install_python_requirements(
                environment, [first, second],
                extra_requirements=["joblib==1.4.2", "torch==9.9.9", "torchaudio==9.9.9"],
            )
        self.assertEqual(len(observed), 2)
        self.assertIn("Pillow==9.5.0", observed[0])
        self.assertIn("joblib==1.4.2", observed[0])
        self.assertNotIn("torch==", observed[0])
        self.assertNotIn("torchaudio==", observed[0])
        self.assertIn("fastapi>=0.90", observed[1])
        self.assertNotIn("joblib==", observed[1])

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_extra_requirement_rejects_newlines_before_uv(self, run_mock, _ensure_mock):
        with tempfile.TemporaryDirectory() as directory:
            requirement = Path(directory) / "requirements.txt"
            requirement.write_text("Pillow==9.5.0\n", encoding="utf-8")
            environment = Path(directory) / "envs" / "forge"
            (environment / "bin").mkdir(parents=True)
            (environment / "bin" / "python").touch()
            with self.assertRaisesRegex(SunshineCloudError, "single-line strings"):
                runtime.install_python_requirements(
                    environment,
                    [requirement],
                    extra_requirements=["joblib==1.4.2\n--index-url=https://example.com"],
                )
        run_mock.assert_not_called()

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_requirements_file_cli_options_are_rejected_instead_of_becoming_packages(
        self, run_mock, _ensure_mock
    ):
        with tempfile.TemporaryDirectory() as directory:
            requirement = Path(directory) / "requirements.txt"
            requirement.write_text(
                "--build-constraints /tmp/constraints.txt\n"
                "--no-deps\n"
                "https://github.com/openai/CLIP/archive/example.zip\n",
                encoding="utf-8",
            )
            environment = Path(directory) / "envs" / "forge"
            (environment / "bin").mkdir(parents=True)
            (environment / "bin" / "python").touch()
            with self.assertRaisesRegex(
                SunshineCloudError,
                "declare option-bearing URL packages in manifest.python_packages",
            ):
                runtime.install_python_requirements(environment, [requirement])
        run_mock.assert_not_called()

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.subprocess.run")
    def test_requirements_failure_preserves_full_command_output(
        self, subprocess_mock, _ensure_mock
    ):
        subprocess_mock.side_effect = subprocess.CalledProcessError(
            2, ["micromamba", "env", "update"], output="resolver output\nfirst error\nlast line"
        )
        with tempfile.TemporaryDirectory() as directory:
            requirement = Path(directory) / "requirements.txt"
            requirement.write_text("package==1.0\n", encoding="utf-8")
            environment = Path(directory) / "envs" / "forge"
            (environment / "bin").mkdir(parents=True)
            (environment / "bin" / "python").touch()
            with self.assertRaises(SunshineCloudError) as error:
                runtime.install_python_requirements(environment, [requirement])
        self.assertIn("resolver output", str(error.exception))
        self.assertIn("last line", str(error.exception))

    def test_python_package_options_use_uv_environment_and_config_not_requirement_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "envs" / "forge"
            (environment / "bin").mkdir(parents=True)
            (environment / "bin" / "python").touch()
            observed = {}

            def capture(command, **kwargs):
                observed["command"] = command
                yaml_text = Path(command[-1]).read_text(encoding="utf-8")
                specs = [
                    json.loads(line.split("- ", 1)[1])
                    for line in yaml_text.splitlines()
                    if line.startswith("      - ")
                ]
                observed["specs"] = specs
                observed["uv_environment"] = kwargs.get("env")
                constraints_path = Path(observed["uv_environment"]["UV_BUILD_CONSTRAINT"])
                uv_config = Path(observed["uv_environment"]["UV_CONFIG_FILE"])
                observed["constraints_path"] = constraints_path
                observed["uv_config"] = uv_config
                observed["pytorch_constraints_path"] = Path(observed["uv_environment"]["UV_CONSTRAINT"])
                self.assertEqual(constraints_path.read_text(encoding="utf-8"), "setuptools==80.9.0\n")
                self.assertEqual(uv_config.read_text(encoding="utf-8"), "[pip]\nno-deps = true\n")
                self.assertTrue(constraints_path.exists())
                self.assertTrue(uv_config.exists())
                return subprocess.CompletedProcess(command, 0, "")

            runtime._write_pytorch_uv_policy(environment, load_manifest("forge").pytorch["cpu"])
            with patch("sunshinecloud.runtime.run", side_effect=capture):
                runtime.install_python_packages(
                    environment,
                    [{
                        "url": "https://example.invalid/clip.zip",
                        "no_dependencies": True,
                        "build_constraints": ["setuptools==80.9.0"],
                    }],
                )
            self.assertIn("--use-uv", observed["command"])
            self.assertEqual(observed["specs"], ["https://example.invalid/clip.zip"])
            self.assertEqual(
                set(observed["uv_environment"]),
                {
                    "UV_DEFAULT_INDEX", "UV_CONSTRAINT",
                    "UV_BUILD_CONSTRAINT", "UV_CONFIG_FILE",
                },
            )
            self.assertEqual(
                observed["pytorch_constraints_path"].read_text(encoding="utf-8"),
                "torch==2.11.0+cpu\ntorchvision==0.26.0+cpu\ntorchaudio==2.11.0+cpu\n",
            )
            self.assertFalse(observed["constraints_path"].parent.exists())

    def test_python_package_option_files_are_cleaned_after_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "envs" / "forge"
            (environment / "bin").mkdir(parents=True)
            (environment / "bin" / "python").touch()
            observed = {}

            def fail(command, **kwargs):
                yaml_text = Path(command[-1]).read_text(encoding="utf-8")
                observed["spec_lines"] = [
                    json.loads(line.split("- ", 1)[1])
                    for line in yaml_text.splitlines()
                    if line.startswith("      - ")
                ]
                observed["constraints_path"] = Path(kwargs["env"]["UV_BUILD_CONSTRAINT"])
                observed["uv_config"] = Path(kwargs["env"]["UV_CONFIG_FILE"])
                self.assertTrue(observed["constraints_path"].is_file())
                self.assertTrue(observed["uv_config"].is_file())
                raise SunshineCloudError("CLIP backend failed: pkg_resources missing")

            with patch("sunshinecloud.runtime.run", side_effect=fail):
                with self.assertRaisesRegex(SunshineCloudError, "pkg_resources missing"):
                    runtime.install_python_packages(
                        environment,
                        [{
                            "url": "https://example.invalid/clip.zip",
                            "no_dependencies": True,
                            "build_constraints": ["setuptools==80.9.0"],
                        }],
                    )
            self.assertEqual(observed["spec_lines"], ["https://example.invalid/clip.zip"])
            self.assertFalse(observed["constraints_path"].parent.exists())

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_failed_create_keeps_existing_environment(self, run_mock, _ensure_mock):
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "envs" / "env"
            environment.parent.mkdir(parents=True)
            environment.mkdir()
            (environment / "old.marker").write_text("preserve", encoding="utf-8")

            def fail_create(command, **_kwargs):
                if command[0] == "micromamba":
                    raise SunshineCloudError("micromamba create failed with full details")
                return subprocess.CompletedProcess(command, 0, "")

            run_mock.side_effect = fail_create
            with patch("sunshinecloud.runtime.MICROMAMBA", "micromamba"), \
                    patch("sunshinecloud.runtime.UV", "uv"):
                with self.assertRaisesRegex(SunshineCloudError, "full details"):
                    with runtime.create_environment(environment, "3.10"):
                        self.fail("failed environment must not be yielded")
            self.assertEqual((environment / "old.marker").read_text(), "preserve")
            self.assertEqual(list((Path(directory) / ".environment-backups").glob("env.*")), [])

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_successful_create_replaces_environment_and_records_freeze(
        self, run_mock, _ensure_mock
    ):
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "envs" / "env"
            environment.parent.mkdir(parents=True)
            environment.mkdir()
            (environment / "old.marker").touch()

            def fake_run(command, **_kwargs):
                if command[0] == "micromamba" and command[1] == "create":
                    name = command[command.index("--name") + 1]
                    target = Path(directory) / "envs" / name
                    python = target / "bin" / "python"
                    python.parent.mkdir(parents=True)
                    python.touch()
                if command[0] == "micromamba" and command[1] == "list":
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({
                            "log_history": [],
                            "packages": [{"name": "python", "version": "3.10.6"}],
                        }),
                    )
                if command[0] == "uv" and "freeze" in command:
                    return subprocess.CompletedProcess(
                        command, 0, "numpy==1.26.2\ntorch==2.7.1\n"
                    )
                if command[0].endswith("/python"):
                    return subprocess.CompletedProcess(command, 0, "3.10.6\n")
                return subprocess.CompletedProcess(command, 0, "")

            run_mock.side_effect = fake_run
            with patch("sunshinecloud.runtime.MICROMAMBA", "micromamba"), \
                    patch("sunshinecloud.runtime.UV", "uv"):
                with runtime.create_environment(environment, "3.10") as transaction:
                    self.assertFalse((environment / "old.marker").exists())
                    self.assertEqual(
                        transaction.packages, ("numpy==1.26.2", "torch==2.7.1")
                    )
                    self.assertEqual(transaction.python_version, "3.10.6")
                    self.assertEqual(
                        transaction.conda_packages,
                        ({"name": "python", "version": "3.10.6"},),
                    )
                    self.assertEqual(len(list((Path(directory) / ".environment-backups").glob("env.*"))), 1)
            create_command = next(
                call.args[0] for call in run_mock.call_args_list
                if call.args[0][:2] == ["micromamba", "create"]
            )
            self.assertIn("conda-forge", create_command)
            self.assertIn("--strict-channel-priority", create_command)
            self.assertEqual(list((Path(directory) / ".environment-backups").glob("env.*")), [])

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_exception_after_swap_restores_previous_environment(
        self, run_mock, _ensure_mock
    ):
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "envs" / "env"
            environment.parent.mkdir(parents=True)
            environment.mkdir()
            (environment / "old.marker").write_text("old", encoding="utf-8")

            def fake_run(command, **_kwargs):
                if command[0] == "micromamba" and command[1] == "create":
                    name = command[command.index("--name") + 1]
                    target = Path(directory) / "envs" / name
                    python = target / "bin" / "python"
                    python.parent.mkdir(parents=True)
                    python.touch()
                if command[0] == "micromamba" and command[1] == "list":
                    return subprocess.CompletedProcess(command, 0, json.dumps({"log_history": [], "packages": []}))
                if command[0].endswith("/python"):
                    return subprocess.CompletedProcess(command, 0, "3.10.6\n")
                if command[0] == "uv" and "freeze" in command:
                    return subprocess.CompletedProcess(command, 0, "package==1\n")
                return subprocess.CompletedProcess(command, 0, "")

            run_mock.side_effect = fake_run
            with patch("sunshinecloud.runtime.MICROMAMBA", "micromamba"), \
                    patch("sunshinecloud.runtime.UV", "uv"):
                with self.assertRaisesRegex(RuntimeError, "service configuration failed"):
                    with runtime.create_environment(environment, "3.10"):
                        self.assertTrue((environment / "bin" / "python").exists())
                        raise RuntimeError("service configuration failed")
            self.assertEqual((environment / "old.marker").read_text(), "old")
            self.assertEqual(list((Path(directory) / ".environment-backups").glob("env.*")), [])

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_failed_package_configuration_cleans_stage_and_retry_replaces_atomically(
        self, run_mock, _ensure_mock
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            environment = root / "envs" / "env"
            environment.parent.mkdir(parents=True)
            environment.mkdir()
            (environment / "old.marker").write_text("preserve", encoding="utf-8")
            attempts = 0

            def fake_run(command, **_kwargs):
                if command[0] == "micromamba" and command[1] == "create":
                    name = command[command.index("--name") + 1]
                    target = Path(directory) / "envs" / name
                    python = target / "bin" / "python"
                    python.parent.mkdir(parents=True)
                    python.touch()
                if command[0] == "micromamba" and command[1] == "list":
                    return subprocess.CompletedProcess(command, 0, json.dumps({"log_history": [], "packages": []}))
                if command[0].endswith("/python"):
                    return subprocess.CompletedProcess(command, 0, "3.10.22\n")
                if command[0] == "uv" and "freeze" in command:
                    return subprocess.CompletedProcess(command, 0, "clip==1.0\n")
                return subprocess.CompletedProcess(command, 0, "")

            run_mock.side_effect = fake_run

            def configure(_staging):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise SunshineCloudError("CLIP build failed: pkg_resources missing")

            with patch("sunshinecloud.runtime.MICROMAMBA", "micromamba"), patch(
                "sunshinecloud.runtime.UV", "uv"
            ):
                with self.assertRaisesRegex(SunshineCloudError, "pkg_resources missing"):
                    with runtime.create_environment(
                        environment, "3.10", configure=configure
                    ):
                        self.fail("failed package configuration cannot activate")
                self.assertEqual((environment / "old.marker").read_text(), "preserve")
                self.assertEqual(list((root / ".environment-backups").glob("env.*")), [])

                with runtime.create_environment(
                    environment, "3.10", configure=configure
                ) as transaction:
                    self.assertFalse((environment / "old.marker").exists())
                    self.assertEqual(transaction.python_version, "3.10.22")
                self.assertEqual(list((root / ".environment-backups").glob("env.*")), [])
                self.assertEqual(list((root / ".environment-backups").glob("env.*")), [])



    def test_root_prefix_config_enables_native_uv_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / ".condarc"
            config.write_text("channels:\n  - conda-forge\nuse_uv: false\nalways_copy: false\n", encoding="utf-8")
            runtime._configure_micromamba_root(root)
            first = config.read_text(encoding="utf-8")
            self.assertIn("channels:\n  - conda-forge", first)
            self.assertIn("use_uv: true", first)
            self.assertNotIn("use_uv: false", first)
            self.assertIn("always_copy: true", first)
            self.assertNotIn("always_copy: false", first)
            runtime._configure_micromamba_root(root)
            second = config.read_text(encoding="utf-8")
            self.assertEqual(second.count("use_uv:"), 1)
            self.assertEqual(second.count("always_copy:"), 1)
            self.assertEqual(first, second)

    @patch("sunshinecloud.runtime.subprocess.run")
    def test_micromamba_commands_honor_explicit_root_prefix_override(self, subprocess_mock):
        subprocess_mock.return_value = subprocess.CompletedProcess(
            [runtime.MICROMAMBA, "info"], 0, "micromamba info"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "custom-root"
            root.mkdir()
            with patch("sunshinecloud.runtime.ROOT_PREFIX", Path("/opt/sunshinecloud")):
                runtime.run(
                    [runtime.MICROMAMBA, "info"],
                    env={"MAMBA_ROOT_PREFIX": str(root)},
                )
        child_env = subprocess_mock.call_args.kwargs["env"]
        self.assertEqual(child_env["MAMBA_ROOT_PREFIX"], str(root))
        self.assertEqual(child_env["PATH"].split(os.pathsep)[0], str(root / "bin"))

    @patch("sunshinecloud.runtime.subprocess.run")
    def test_micromamba_uses_effective_users_home_not_inherited_sudo_home(self, subprocess_mock):
        subprocess_mock.return_value = subprocess.CompletedProcess(
            [runtime.MICROMAMBA, "info"], 0, "micromamba info"
        )
        with (
            patch("sunshinecloud.runtime.os.geteuid", return_value=0),
            patch("sunshinecloud.runtime.pwd.getpwuid", return_value=SimpleNamespace(pw_dir="/root")),
        ):
            runtime.run(
                [runtime.MICROMAMBA, "info"],
                env={"MAMBA_ROOT_PREFIX": "/opt/sunshinecloud"},
            )
        child_env = subprocess_mock.call_args.kwargs["env"]
        self.assertEqual(child_env["HOME"], "/root")
        self.assertEqual(child_env["XDG_CONFIG_HOME"], "/root/.config")

    @patch("sunshinecloud.runtime.subprocess.run")
    def test_micromamba_respects_explicit_home_and_derives_xdg_config_home(self, subprocess_mock):
        subprocess_mock.return_value = subprocess.CompletedProcess(
            [runtime.MICROMAMBA, "info"], 0, "micromamba info"
        )
        runtime.run(
            [runtime.MICROMAMBA, "info"],
            env={"HOME": "/home/forge", "MAMBA_ROOT_PREFIX": "/opt/sunshinecloud"},
        )
        child_env = subprocess_mock.call_args.kwargs["env"]
        self.assertEqual(child_env["HOME"], "/home/forge")
        self.assertEqual(child_env["XDG_CONFIG_HOME"], "/home/forge/.config")

    @patch("sunshinecloud.runtime.subprocess.run")
    def test_micromamba_commands_always_receive_explicit_root_prefix(self, subprocess_mock):
        subprocess_mock.return_value = subprocess.CompletedProcess(
            [runtime.MICROMAMBA, "info"], 0, "micromamba info"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("sunshinecloud.runtime.ROOT_PREFIX", root):
                runtime.run([runtime.MICROMAMBA, "info"], env={"CUSTOM_FLAG": "preserved"})
        child_env = subprocess_mock.call_args.kwargs["env"]
        self.assertEqual(child_env["MAMBA_ROOT_PREFIX"], str(root))
        self.assertEqual(child_env["PATH"].split(os.pathsep)[0], str(root / "bin"))
        self.assertIn(os.environ["PATH"], os.pathsep.join(child_env["PATH"].split(os.pathsep)[1:]))
        self.assertEqual(child_env["CUSTOM_FLAG"], "preserved")


class NativeSystemPackageInstallTest(unittest.TestCase):
    @patch("sunshinecloud.runtime.run")
    def test_native_package_alternatives_are_resolved_without_network_or_gpu(self, run_mock):
        runtime.install_system_packages([
            ["libgl1"],
            ["libglib2.0-0", "libglib2.0-0t64"],
        ])
        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertEqual(
            commands,
            [
                ["apt-cache", "show", "libgl1"],
                ["apt-cache", "show", "libglib2.0-0"],
                ["apt-get", "install", "-y", "--no-install-recommends",
                 "libgl1", "libglib2.0-0"],
            ],
        )

    @patch("sunshinecloud.runtime.run")
    def test_native_package_resolution_uses_t64_alternative_when_legacy_name_is_absent(self, run_mock):
        def fake_run(command, **_kwargs):
            if command == ["apt-cache", "show", "libglib2.0-0"]:
                raise SunshineCloudError("package not found")
            return subprocess.CompletedProcess(command, 0, "")

        run_mock.side_effect = fake_run
        runtime.install_system_packages([["libglib2.0-0", "libglib2.0-0t64"]])
        self.assertEqual(
            run_mock.call_args_list[-1].args[0],
            ["apt-get", "install", "-y", "--no-install-recommends", "libglib2.0-0t64"],
        )


if __name__ == "__main__":
    unittest.main()
