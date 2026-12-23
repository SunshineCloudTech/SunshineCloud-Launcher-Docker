import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sunshinecloud import runtime
from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.manifest import load_manifest


class RuntimeTest(unittest.TestCase):
    @patch("sunshinecloud.runtime.run")
    def test_pytorch_backend_configuration_comes_from_manifest(self, run_mock):
        manifest = load_manifest("automatic1111")
        spec = manifest.pytorch["cuda-12.8"]
        runtime.install_pytorch(Path("/tmp/environment"), spec)
        command = run_mock.call_args.args[0]
        self.assertIn("torch==2.7.1", command)
        self.assertIn("torchvision==0.22.1", command)
        self.assertIn("https://download.pytorch.org/whl/cu128", command)
        self.assertNotIn("torchaudio==", " ".join(command))
        self.assertEqual(spec.verification, "unverified")

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_requirements_install_in_declared_order_and_exclude_torch(
        self, run_mock, _ensure_mock
    ):
        observed = []

        def observe(command, **kwargs):
            if "--requirements" in command:
                path = Path(command[command.index("--requirements") + 1])
                observed.append((kwargs["cwd"], path.read_text(encoding="utf-8")))
            return subprocess.CompletedProcess(command, 0, "")

        run_mock.side_effect = observe
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "requirements_versions.txt"
            second = Path(directory) / "requirements.txt"
            first.write_text("torch\nPillow==9.5.0\n", encoding="utf-8")
            second.write_text("torchvision\nfastapi>=0.90\n", encoding="utf-8")
            (Path(directory) / "bin").mkdir()
            python = Path(directory) / "bin" / "python"
            python.touch()
            with patch("sunshinecloud.runtime.UV", "uv"):
                runtime.install_python_requirements(
                    Path(directory), [first, second]
                )
        self.assertEqual(len(observed), 2)
        self.assertIn("Pillow==9.5.0", observed[0][1])
        self.assertNotIn("torch\n", observed[0][1])
        self.assertIn("fastapi>=0.90", observed[1][1])
        self.assertNotIn("torchvision", observed[1][1])

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.subprocess.run")
    def test_requirements_failure_preserves_full_command_output(
        self, subprocess_mock, _ensure_mock
    ):
        subprocess_mock.side_effect = subprocess.CalledProcessError(
            2, ["uv", "pip", "install"], output="resolver output\nfirst error\nlast line"
        )
        with tempfile.TemporaryDirectory() as directory:
            requirement = Path(directory) / "requirements.txt"
            requirement.write_text("package==1.0\n", encoding="utf-8")
            python = Path(directory) / "bin" / "python"
            python.parent.mkdir()
            python.touch()
            with patch("sunshinecloud.runtime.UV", "uv"):
                with self.assertRaises(SunshineCloudError) as error:
                    runtime.install_python_requirements(Path(directory), [requirement])
        self.assertIn("resolver output", str(error.exception))
        self.assertIn("last line", str(error.exception))

    def test_python_package_build_constraints_use_scoped_uv_option(self):
        with tempfile.TemporaryDirectory() as directory:
            python = Path(directory) / "bin" / "python"
            python.parent.mkdir()
            python.touch()
            observed = {}

            def capture(command):
                observed["command"] = command
                constraints_path = Path(
                    command[command.index("--build-constraints") + 1]
                )
                observed["constraints_path"] = constraints_path
                observed["constraints"] = constraints_path.read_text(encoding="utf-8")
                self.assertTrue(constraints_path.exists())
                return subprocess.CompletedProcess(command, 0, "")

            with patch("sunshinecloud.runtime.UV", "uv"), patch(
                "sunshinecloud.runtime.run", side_effect=capture
            ):
                runtime.install_python_packages(
                    Path(directory),
                    [{
                        "url": "https://example.invalid/clip.zip",
                        "no_dependencies": True,
                        "build_constraints": ["setuptools==80.9.0"],
                    }],
                )
            command = observed["command"]
            self.assertEqual(observed["constraints"], "setuptools==80.9.0\n")
            self.assertLess(
                command.index("--build-constraints"),
                command.index("--no-deps"),
            )
            self.assertEqual(command[-1], "https://example.invalid/clip.zip")
            self.assertFalse(observed["constraints_path"].parent.exists())

    def test_python_package_build_failure_cleans_constraints_and_preserves_error(self):
        with tempfile.TemporaryDirectory() as directory:
            python = Path(directory) / "bin" / "python"
            python.parent.mkdir()
            python.touch()
            observed = {}

            def fail(command):
                observed["constraints_path"] = Path(
                    command[command.index("--build-constraints") + 1]
                )
                raise SunshineCloudError("CLIP backend failed: pkg_resources missing")

            with patch("sunshinecloud.runtime.UV", "uv"), patch(
                "sunshinecloud.runtime.run", side_effect=fail
            ):
                with self.assertRaisesRegex(SunshineCloudError, "pkg_resources missing"):
                    runtime.install_python_packages(
                        Path(directory),
                        [{
                            "url": "https://example.invalid/clip.zip",
                            "build_constraints": ["setuptools==80.9.0"],
                        }],
                    )
            self.assertFalse(observed["constraints_path"].parent.exists())

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_failed_create_keeps_existing_environment(self, run_mock, _ensure_mock):
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "env"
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
            self.assertEqual(list(Path(directory).glob(".env.staging-*")), [])

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_successful_create_replaces_environment_and_records_freeze(
        self, run_mock, _ensure_mock
    ):
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "env"
            environment.mkdir()
            (environment / "old.marker").touch()

            def fake_run(command, **_kwargs):
                if command[0] == "micromamba" and command[1] == "create":
                    staging = Path(command[command.index("-p") + 1])
                    python = staging / "bin" / "python"
                    python.parent.mkdir(parents=True)
                    python.touch()
                if command[0] == "micromamba" and command[1] == "list":
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps([{"name": "python", "version": "3.10.6"}]),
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
                    self.assertEqual(len(list(Path(directory).glob(".env.backup-*"))), 1)
            create_command = next(
                call.args[0] for call in run_mock.call_args_list
                if call.args[0][:2] == ["micromamba", "create"]
            )
            self.assertIn("conda-forge", create_command)
            self.assertIn("--strict-channel-priority", create_command)
            self.assertEqual(list(Path(directory).glob(".env.backup-*")), [])

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_exception_after_swap_restores_previous_environment(
        self, run_mock, _ensure_mock
    ):
        with tempfile.TemporaryDirectory() as directory:
            environment = Path(directory) / "env"
            environment.mkdir()
            (environment / "old.marker").write_text("old", encoding="utf-8")

            def fake_run(command, **_kwargs):
                if command[0] == "micromamba" and command[1] == "create":
                    staging = Path(command[command.index("-p") + 1])
                    python = staging / "bin" / "python"
                    python.parent.mkdir(parents=True)
                    python.touch()
                if command[0] == "micromamba" and command[1] == "list":
                    return subprocess.CompletedProcess(command, 0, "[]")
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
            self.assertEqual(list(Path(directory).glob(".env.backup-*")), [])

    @patch("sunshinecloud.runtime.ensure_core_tools")
    @patch("sunshinecloud.runtime.run")
    def test_failed_package_configuration_cleans_stage_and_retry_replaces_atomically(
        self, run_mock, _ensure_mock
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            environment = root / "env"
            environment.mkdir()
            (environment / "old.marker").write_text("preserve", encoding="utf-8")
            attempts = 0

            def fake_run(command, **_kwargs):
                if command[0] == "micromamba" and command[1] == "create":
                    staging = Path(command[command.index("-p") + 1])
                    python = staging / "bin" / "python"
                    python.parent.mkdir(parents=True)
                    python.touch()
                if command[0] == "micromamba" and command[1] == "list":
                    return subprocess.CompletedProcess(command, 0, "[]")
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
                self.assertEqual(list(root.glob(".env.staging-*")), [])

                with runtime.create_environment(
                    environment, "3.10", configure=configure
                ) as transaction:
                    self.assertFalse((environment / "old.marker").exists())
                    self.assertEqual(transaction.python_version, "3.10.22")
                self.assertEqual(list(root.glob(".env.staging-*")), [])
                self.assertEqual(list(root.glob(".env.backup-*")), [])

    def test_download_rejects_untrusted_mismatched_checksum(self):
        payload = b"binary data"
        expected = hashlib.sha256(b"different").hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "micromamba"
            target.write_bytes(b"old executable")
            with patch(
                "sunshinecloud.runtime._read_url",
                side_effect=[f"{expected}  asset\n".encode(), payload],
            ):
                with self.assertRaisesRegex(SunshineCloudError, "SHA-256 verification failed"):
                    runtime._download_verified("https://release/asset", "https://release/asset.sha256", target)
            self.assertEqual(target.read_bytes(), b"old executable")

    def test_download_replaces_target_only_after_checksum_matches(self):
        payload = b"verified binary"
        expected = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "uv"
            with patch(
                "sunshinecloud.runtime._read_url",
                side_effect=[f"{expected}  asset\n".encode(), payload],
            ):
                actual = runtime._download_verified(
                    "https://release/asset",
                    "https://release/asset.sha256",
                    target,
                )
            self.assertEqual(actual, expected)
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(target.stat().st_mode & 0o777, 0o755)


if __name__ == "__main__":
    unittest.main()
