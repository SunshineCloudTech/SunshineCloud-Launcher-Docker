import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sunshinecloud import python_environment as python_env
from sunshinecloud.errors import SunshineCloudError


class PythonEnvironmentTest(unittest.TestCase):
    def test_inspect_python_uses_explicit_interpreter_and_preserves_path(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "python3.11"
            executable.touch()
            observed = []

            def fake_run(command, **_kwargs):
                observed.append(command)
                return subprocess.CompletedProcess(
                    command, 0,
                    json.dumps({"executable": str(executable), "version": "3.11.9"}),
                )

            with patch.object(python_env, "run", side_effect=fake_run):
                result = python_env.inspect_python(executable)

            self.assertEqual(result.executable, executable.absolute())
            self.assertEqual(result.version, "3.11.9")
            self.assertEqual(observed[0][0], str(executable))
            self.assertIn("-c", observed[0])

    def test_discover_python_uses_adapter_preference_order(self):
        with patch.object(
            python_env, "inspect_python",
            side_effect=[
                SunshineCloudError("missing python3.12"),
                python_env.PythonInterpreter(Path("/usr/bin/python3.11"), "3.11.9"),
            ],
        ) as inspect:
            result = python_env.discover_python(item for item in ("python3.12", "python3.11"))
        self.assertEqual(result.version, "3.11.9")
        self.assertEqual(inspect.call_count, 2)

    def test_create_environment_uses_selected_python_and_uv_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            selected = root / "python3.11"
            selected.touch()
            target = root / "apps" / "comfyui" / "venv"
            observed = []

            def fake_run(command, **_kwargs):
                observed.append(command)
                if command[0] == str(selected):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": str(selected), "version": "3.11.9"}),
                    )
                if command[:2] == ["/opt/sunshinecloud/bin/uv", "venv"]:
                    staging = Path(command[-1])
                    python = staging / "bin" / "python"
                    python.parent.mkdir(parents=True)
                    python.touch()
                    return subprocess.CompletedProcess(command, 0, "")
                if command[0].endswith("/bin/python"):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": command[0], "version": "3.11.9"}),
                    )
                if command[1:3] == ["pip", "freeze"]:
                    return subprocess.CompletedProcess(command, 0, "numpy==2.1.0\n")
                raise AssertionError(command)

            with patch.object(python_env, "_ensure_uv"), patch.object(
                python_env, "run", side_effect=fake_run
            ):
                with python_env.create_python_environment(
                    target, selected, expected_version="3.11",
                    dependency_input="requirements.lock@abc123",
                ) as transaction:
                    self.assertTrue((target / "bin" / "python").is_file())
                    self.assertEqual(transaction.environment.python_version, "3.11.9")
                    self.assertEqual(transaction.environment.packages, ("numpy==2.1.0",))
                    metadata = json.loads((target / "sunshinecloud-runtime.json").read_text())
                    self.assertEqual(metadata["dependency_input"], "requirements.lock@abc123")
                    self.assertEqual(metadata["packages"], ["numpy==2.1.0"])

            self.assertEqual(list((root / "apps" / "comfyui").glob(".*.backup-*")), [])
            self.assertTrue(any(command[:2] == ["/opt/sunshinecloud/bin/uv", "venv"] for command in observed))
            self.assertFalse(any(command[0] == "micromamba" for command in observed))


    def test_applications_receive_distinct_virtual_environment_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            selected = root / "python3.11"
            selected.touch()
            targets = [
                root / "apps" / "automatic1111" / "venv",
                root / "apps" / "comfyui" / "venv",
            ]
            created_python_paths = []

            def fake_run(command, **_kwargs):
                if command[0] == str(selected):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": str(selected), "version": "3.11.9"}),
                    )
                if command[1:2] == ["venv"]:
                    staging = Path(command[-1])
                    python = staging / "bin" / "python"
                    python.parent.mkdir(parents=True)
                    python.touch()
                    return subprocess.CompletedProcess(command, 0, "")
                if command[0].endswith("/bin/python"):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": command[0], "version": "3.11.9"}),
                    )
                if command[1:3] == ["pip", "freeze"]:
                    created_python_paths.append(command[command.index("--python") + 1])
                    return subprocess.CompletedProcess(command, 0, "")
                raise AssertionError(command)

            with patch.object(python_env, "_ensure_uv"), patch.object(
                python_env, "run", side_effect=fake_run
            ):
                for target in targets:
                    with python_env.create_python_environment(target, selected):
                        pass

            self.assertTrue(all((target / "bin" / "python").is_file() for target in targets))
            self.assertEqual(len(created_python_paths), 2)
            self.assertEqual(len(set(created_python_paths)), 2)
            self.assertNotEqual(targets[0], targets[1])

    def test_create_failure_preserves_existing_environment_and_cleans_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            selected = root / "python3.10"
            selected.touch()
            target = root / "venv"
            target.mkdir()
            (target / "old.marker").write_text("preserve")

            def fake_run(command, **_kwargs):
                if command[0] == str(selected):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": str(selected), "version": "3.10.14"}),
                    )
                if command[1:2] == ["venv"]:
                    staging = Path(command[-1])
                    (staging / "bin").mkdir(parents=True)
                    (staging / "bin" / "python").touch()
                    return subprocess.CompletedProcess(command, 0, "")
                if command[0].endswith("/bin/python"):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": command[0], "version": "3.10.14"}),
                    )
                raise AssertionError(command)

            with patch.object(python_env, "_ensure_uv"), patch.object(
                python_env, "run", side_effect=fake_run
            ):
                with self.assertRaisesRegex(SunshineCloudError, "configure failed"):
                    with python_env.create_python_environment(
                        target, selected, configure=lambda _path: (_ for _ in ()).throw(
                            SunshineCloudError("configure failed")
                        ),
                    ):
                        self.fail("failed setup must not yield")
            self.assertEqual((target / "old.marker").read_text(), "preserve")
            self.assertEqual(list(root.glob(".venv.staging-*")), [])
            self.assertEqual(list(root.glob(".venv.backup-*")), [])

    def test_create_environment_rolls_back_when_consumer_fails_after_activation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            selected = root / "python3.10"
            selected.touch()
            target = root / "venv"
            target.mkdir()
            (target / "old.marker").write_text("old")

            def fake_run(command, **_kwargs):
                if command[0] == str(selected):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": str(selected), "version": "3.10.14"}),
                    )
                if command[1:2] == ["venv"]:
                    staging = Path(command[-1])
                    (staging / "bin").mkdir(parents=True)
                    (staging / "bin" / "python").touch()
                    return subprocess.CompletedProcess(command, 0, "")
                if command[0].endswith("/bin/python"):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": command[0], "version": "3.10.14"}),
                    )
                if command[1:3] == ["pip", "freeze"]:
                    return subprocess.CompletedProcess(command, 0, "")
                raise AssertionError(command)

            with patch.object(python_env, "_ensure_uv"), patch.object(
                python_env, "run", side_effect=fake_run
            ):
                with self.assertRaisesRegex(RuntimeError, "service config failed"):
                    with python_env.create_python_environment(target, selected):
                        raise RuntimeError("service config failed")
            self.assertEqual((target / "old.marker").read_text(), "old")
            self.assertEqual(list(root.glob(".venv.backup-*")), [])


    def test_validate_environment_reads_and_checks_platform_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            python = root / "venv" / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.touch()
            (root / "venv" / "sunshinecloud-runtime.json").write_text(json.dumps({
                "schema_version": 1,
                "python_version": "3.10.14",
                "dependency_input": "requirements.lock@deadbeef",
                "packages": ["numpy==2.0.0"],
            }))
            def fake_run(command, **_kwargs):
                if command[0].endswith("/bin/python"):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": command[0], "version": "3.10.14"}),
                    )
                return subprocess.CompletedProcess(command, 0, "numpy==2.0.0\n")
            with patch.object(python_env, "run", side_effect=fake_run):
                result = python_env.validate_python_environment(root / "venv", "3.10")
            self.assertEqual(result.dependency_input, "requirements.lock@deadbeef")
            self.assertEqual(result.packages, ("numpy==2.0.0",))

    def test_validate_environment_rejects_mismatched_runtime_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "venv"
            python = root / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.touch()
            (root / "sunshinecloud-runtime.json").write_text(json.dumps({
                "schema_version": 1,
                "python_version": "3.9.0",
                "packages": [],
            }))
            def fake_run(command, **_kwargs):
                if command[0].endswith("/bin/python"):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": command[0], "version": "3.10.14"}),
                    )
                return subprocess.CompletedProcess(command, 0, "")
            with patch.object(python_env, "run", side_effect=fake_run):
                with self.assertRaisesRegex(SunshineCloudError, "metadata does not match"):
                    python_env.validate_python_environment(root)

    def test_install_requirements_binds_uv_to_environment_interpreter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            python = root / "venv" / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.touch()
            requirements = root / "requirements.txt"
            requirements.write_text("numpy==2.1.0\n")
            constraints = root / "constraints.txt"
            constraints.write_text("setuptools==80.9.0\n")
            observed = []
            def fake_run(command, **_kwargs):
                observed.append(command)
                if command[0].endswith("/bin/python"):
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"executable": command[0], "version": "3.11.9"}),
                    )
                if command[1:3] == ["pip", "freeze"]:
                    return subprocess.CompletedProcess(command, 0, "numpy==2.1.0\n")
                return subprocess.CompletedProcess(command, 0, "")
            with patch.object(python_env, "run", side_effect=fake_run):
                python_env.install_requirements(
                    python.parent.parent, requirements, constraints=constraints,
                    dependency_input="requirements.txt@cafebabe",
                )
            command = observed[0]
            self.assertEqual(command[:4], [
                "/opt/sunshinecloud/bin/uv", "pip", "install", "--python"
            ])
            self.assertEqual(command[4], str(python))
            self.assertIn("--constraint", command)
            self.assertEqual(command[-2:], ["--requirements", str(requirements)])
            metadata = json.loads(
                (python.parent.parent / "sunshinecloud-runtime.json").read_text()
            )
            self.assertEqual(metadata["dependency_input"], "requirements.txt@cafebabe")
            self.assertEqual(metadata["packages"], ["numpy==2.1.0"])

    def test_install_requirements_rejects_missing_environment_without_system_pip_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            requirements = Path(directory) / "requirements.txt"
            requirements.write_text("package==1\n")
            with self.assertRaisesRegex(SunshineCloudError, "missing or unsafe"):
                python_env.install_requirements(Path(directory) / "missing", requirements)


if __name__ == "__main__":
    unittest.main()
