import json
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sunshinecloud import python_environment as python_env
from sunshinecloud.errors import SunshineCloudError


class PythonEnvironmentTest(unittest.TestCase):
    def test_create_environment_delegates_prefix_creation_to_micromamba(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "apps" / "example" / "environment"
            observed = []

            @contextmanager
            def fake_create(path, version, *, configure=None, validate=None):
                observed.append((path, version))
                staging = path.parent / ".environment.staging-test"
                (staging / "conda-meta").mkdir(parents=True)
                (staging / "bin").mkdir()
                (staging / "bin" / "python").touch()
                with patch.object(
                    python_env, "inspect_python",
                    return_value=python_env.PythonInterpreter(staging / "bin/python", "3.10.14"),
                ):
                    configure(staging)
                staging.rename(path)
                yield SimpleNamespace(
                    python_version="3.10.14",
                    packages=("numpy==2.1.0",),
                    conda_packages=({"name": "python", "version": "3.10.14"},),
                    backup=None,
                )

            with patch.object(python_env, "create_managed_environment", fake_create):
                with python_env.create_python_environment(
                    target, "3.10", application_id="example",
                    dependency_input="requirements.lock@abc123",
                ) as transaction:
                    self.assertEqual(transaction.environment.python_version, "3.10.14")
                    self.assertEqual(transaction.environment.packages, ("numpy==2.1.0",))

            self.assertEqual(observed, [(target, "3.10")])
            metadata = json.loads((target / "sunshinecloud-runtime.json").read_text())
            self.assertEqual(metadata["environment_manager"], "micromamba")
            self.assertEqual(metadata["package_manager"], "uv")
            self.assertEqual(metadata["application_id"], "example")
            self.assertEqual(metadata["environment_path"], str(target))
            self.assertEqual(metadata["conda_packages"][0]["name"], "python")

    def test_create_environment_refuses_existing_unmanaged_prefix(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "environment"
            target.mkdir()
            (target / "unmanaged.marker").write_text("preserve")
            with patch.object(python_env, "create_managed_environment") as create:
                with self.assertRaisesRegex(SunshineCloudError, "not a Micromamba-managed"):
                    with python_env.create_python_environment(
                        target, "3.10", application_id="example"
                    ):
                        pass
            create.assert_not_called()
            self.assertEqual((target / "unmanaged.marker").read_text(), "preserve")

    def test_validate_environment_checks_owner_python_and_package_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "environment"
            (target / "bin").mkdir(parents=True)
            (target / "bin" / "python").touch()
            (target / "conda-meta").mkdir()
            metadata = {
                "schema_version": 1,
                "application_id": "example",
                "environment_manager": "micromamba",
                "package_manager": "uv",
                "environment_path": str(target),
                "python_version": "3.10.14",
                "dependency_input": "requirements.lock@deadbeef",
                "packages": ["numpy==2.0.0"],
                "conda_packages": [{"name": "python", "version": "3.10.14"}],
            }
            (target / "sunshinecloud-runtime.json").write_text(json.dumps(metadata))
            def fake_run(command, **_kwargs):
                if command[0] == python_env.MICROMAMBA:
                    return subprocess.CompletedProcess(
                        command, 0,
                        json.dumps({"log_history": [], "packages": metadata["conda_packages"]}),
                    )
                return subprocess.CompletedProcess(command, 0, "numpy==2.0.0\n")

            with patch.object(
                python_env, "inspect_python",
                return_value=python_env.PythonInterpreter(target / "bin/python", "3.10.14"),
            ), patch.object(python_env, "ensure_core_tools"), patch.object(
                python_env, "run", side_effect=fake_run
            ):
                result = python_env.validate_python_environment(
                    target, "3.10", application_id="example"
                )
            self.assertEqual(result.dependency_input, "requirements.lock@deadbeef")
            self.assertEqual(result.packages, ("numpy==2.0.0",))
            self.assertEqual(result.conda_packages, ({"name": "python", "version": "3.10.14"},))

    def test_validation_can_require_root_owned_runtime_metadata(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "environment"
            (target / "bin").mkdir(parents=True)
            (target / "bin" / "python").touch()
            (target / "conda-meta").mkdir()
            metadata_path = target / "sunshinecloud-runtime.json"
            metadata_path.write_text(json.dumps({
                "schema_version": 1,
                "application_id": "example",
                "environment_manager": "micromamba",
                "package_manager": "uv",
                "environment_path": str(target),
                "python_version": "3.10.14",
                "packages": [],
                "conda_packages": [],
            }))
            original_stat = Path.stat

            def fake_stat(path, *args, **kwargs):
                if path == metadata_path:
                    return SimpleNamespace(
                        st_uid=1000, st_gid=1000, st_mode=0o100640
                    )
                return original_stat(path, *args, **kwargs)

            with patch.object(Path, "stat", autospec=True, side_effect=fake_stat):
                with self.assertRaisesRegex(SunshineCloudError, "root-owned"):
                    python_env.validate_python_environment(
                        target,
                        application_id="example",
                        require_root_owned_metadata=True,
                    )

    def test_validate_environment_rejects_wrong_application_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "environment"
            (target / "bin").mkdir(parents=True)
            (target / "bin" / "python").touch()
            (target / "conda-meta").mkdir()
            (target / "sunshinecloud-runtime.json").write_text(json.dumps({
                "schema_version": 1,
                "application_id": "other",
                "environment_manager": "micromamba",
                "package_manager": "uv",
                "environment_path": str(target),
                "python_version": "3.10.14",
                "packages": [],
                "conda_packages": [],
            }))
            with self.assertRaisesRegex(SunshineCloudError, "metadata does not match"):
                python_env.validate_python_environment(
                    target, application_id="example"
                )

    def test_validate_environment_rejects_package_inventory_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "environment"
            (target / "bin").mkdir(parents=True)
            (target / "bin" / "python").touch()
            (target / "conda-meta").mkdir()
            (target / "sunshinecloud-runtime.json").write_text(json.dumps({
                "schema_version": 1,
                "application_id": "example",
                "environment_manager": "micromamba",
                "package_manager": "uv",
                "environment_path": str(target),
                "python_version": "3.10.14",
                "packages": ["numpy==1.0"],
                "conda_packages": [],
            }))
            def fake_run(command, **_kwargs):
                if command[0] == python_env.MICROMAMBA:
                    return subprocess.CompletedProcess(command, 0, json.dumps({"log_history": [], "packages": []}))
                return subprocess.CompletedProcess(command, 0, "numpy==2.0\n")

            with patch.object(
                python_env, "inspect_python",
                return_value=python_env.PythonInterpreter(target / "bin/python", "3.10.14"),
            ), patch.object(python_env, "ensure_core_tools"), patch.object(
                python_env, "run", side_effect=fake_run
            ):
                with self.assertRaisesRegex(SunshineCloudError, "uv package inventory"):
                    python_env.validate_python_environment(
                        target, application_id="example"
                    )

    def test_install_requirements_uses_uv_for_the_owned_staging_prefix(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "envs" / "example"
            staging = target
            (staging / "bin").mkdir(parents=True)
            (staging / "bin" / "python").touch()
            (staging / "conda-meta").mkdir()
            requirements = root / "requirements.txt"
            requirements.write_text("numpy==2.1.0\n")
            metadata_path = staging / "sunshinecloud-runtime.json"
            metadata_path.write_text(json.dumps({
                "schema_version": 1,
                "application_id": "example",
                "environment_manager": "micromamba",
                "package_manager": "uv",
                "environment_path": str(target),
                "python_version": "3.10.14",
                "dependency_input": None,
                "packages": [],
                "conda_packages": [{"name": "python", "version": "3.10.14"}],
            }))
            nested_requirements = root / "nested-requirements.txt"
            nested_requirements.write_text("pillow==11.0.0\n", encoding="utf-8")
            requirements.write_text("--no-index\n--find-links wheels\n-r nested-requirements.txt\nnumpy==2.1.0\n", encoding="utf-8")
            (root / "wheels").mkdir()
            constraints = root / "constraints.txt"
            constraints.write_text("numpy<2.2\n", encoding="utf-8")
            commands = []
            yaml_inputs = []
            observed_constraint_contents = []
            observed_uv_config = []

            def fake_run(command, **kwargs):
                commands.append(command)
                if command[0] == python_env.MICROMAMBA and command[1:3] == ["env", "update"]:
                    yaml_inputs.append(Path(command[-1]).read_text(encoding="utf-8"))
                    constraint_path = Path(kwargs["env"]["UV_CONSTRAINT"])
                    observed_constraint_contents.append(
                        constraint_path.read_text(encoding="utf-8")
                    )
                    uv_config_path = Path(kwargs["env"]["UV_CONFIG_FILE"])
                    observed_uv_config.append(uv_config_path.read_text(encoding="utf-8"))
                if command[1:3] == ["pip", "freeze"]:
                    return subprocess.CompletedProcess(command, 0, "numpy==2.1.0\npillow==11.0.0\n")
                return subprocess.CompletedProcess(command, 0, "")

            with patch.object(python_env, "_ensure_uv"), patch.object(
                python_env, "_pytorch_uv_environment", return_value={}
            ), patch(
                "sunshinecloud.runtime.run", side_effect=fake_run
            ), patch.object(
                python_env, "run", side_effect=fake_run
            ), patch.object(
                python_env, "inspect_python",
                return_value=python_env.PythonInterpreter(staging / "bin/python", "3.10.14"),
            ):
                python_env.install_requirements(
                    staging, requirements, application_id="example",
                    constraints=constraints,
                    dependency_input="requirements.txt@abc123",
                )

            self.assertEqual(commands[0][0], python_env.MICROMAMBA)
            self.assertEqual(commands[0][1:3], ["env", "update"])
            self.assertEqual(len(yaml_inputs), 1)
            self.assertIn('"numpy==2.1.0"', yaml_inputs[0])
            self.assertIn('"pillow==11.0.0"', yaml_inputs[0])
            self.assertNotIn('"-r"', yaml_inputs[0])
            self.assertNotIn('"--constraint"', yaml_inputs[0])
            self.assertEqual(observed_constraint_contents, ["numpy<2.2\n"])
            self.assertEqual(len(observed_uv_config), 1)
            self.assertIn("no-index = true", observed_uv_config[0])
            self.assertIn("find-links = ", observed_uv_config[0])
            self.assertEqual(
                requirements.read_text(encoding="utf-8"),
                "--no-index\n--find-links wheels\n-r nested-requirements.txt\nnumpy==2.1.0\n",
            )
            updated = json.loads(metadata_path.read_text())
            self.assertEqual(updated["packages"], ["numpy==2.1.0", "pillow==11.0.0"])
            self.assertEqual(updated["dependency_input"], "requirements.txt@abc123")

    def test_install_requirements_rejects_active_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "environment"
            (target / "bin").mkdir(parents=True)
            (target / "bin" / "python").touch()
            (target / "conda-meta").mkdir()
            (target / "sunshinecloud-runtime.json").write_text(json.dumps({
                "schema_version": 1,
                "application_id": "example",
                "environment_manager": "micromamba",
                "package_manager": "uv",
                "environment_path": str(target),
                "python_version": "3.10.14",
                "dependency_input": None,
                "packages": [],
                "conda_packages": [{"name": "python", "version": "3.10.14"}],
            }))
            requirements = root / "requirements.txt"
            requirements.write_text("numpy==2.1.0\n")
            with self.assertRaisesRegex(SunshineCloudError, "named envs"):
                python_env.install_requirements(
                    target, requirements, application_id="example"
                )

    def test_install_requirements_requires_micromamba_ownership_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "environment"
            (target / "bin").mkdir(parents=True)
            (target / "bin" / "python").touch()
            requirements = Path(directory) / "requirements.txt"
            requirements.write_text("numpy==2.1.0\n")
            with self.assertRaisesRegex(SunshineCloudError, "not a Micromamba-managed"):
                python_env.install_requirements(
                    target, requirements, application_id="example"
                )


if __name__ == "__main__":
    unittest.main()
