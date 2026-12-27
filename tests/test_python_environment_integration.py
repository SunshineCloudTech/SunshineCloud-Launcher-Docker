"""Real Micromamba + uv integration coverage for managed Python environments.

Run after installing the SunshineCloud Platform package so both pinned runtime
binaries are available. Unit tests remain offline and do not require the package.
"""
import csv
import hashlib
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from sunshinecloud import python_environment as python_env
from sunshinecloud import runtime


MICROMAMBA = Path("/opt/sunshinecloud/bin/micromamba")
UV = Path("/opt/sunshinecloud/bin/uv")


def _write_probe_wheel(directory: Path) -> Path:
    name = "sunshinecloud_probe"
    version = "1.0"
    dist_info = f"{name}-{version}.dist-info"
    wheel = directory / f"{name}-{version}-py3-none-any.whl"
    files = {
        f"{name}/__init__.py": '__version__ = "1.0"\n',
        f"{dist_info}/METADATA": (
            "Metadata-Version: 2.1\n"
            "Name: sunshinecloud-probe\n"
            f"Version: {version}\n"
        ),
        f"{dist_info}/WHEEL": (
            "Wheel-Version: 1.0\n"
            "Generator: sunshinecloud-integration-test\n"
            "Root-Is-Purelib: true\n"
            "Tag: py3-none-any\n"
        ),
    }
    with zipfile.ZipFile(wheel, "w") as archive:
        records = []
        for path, data in files.items():
            payload = data.encode()
            archive.writestr(path, payload)
            digest = hashlib.sha256(payload).digest()
            import base64
            encoded = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            records.append((path, f"sha256={encoded}", str(len(payload))))
        records.append((f"{dist_info}/RECORD", "", ""))
        import io
        output = io.StringIO()
        csv.writer(output, lineterminator="\n").writerows(records)
        archive.writestr(f"{dist_info}/RECORD", output.getvalue())
    return wheel


@unittest.skipUnless(
    MICROMAMBA.is_file() and os.access(MICROMAMBA, os.X_OK)
    and UV.is_file() and os.access(UV, os.X_OK),
    "requires installed bundled Micromamba and uv",
)
class PythonEnvironmentRealRuntimeIntegrationTest(unittest.TestCase):
    def test_real_micromamba_and_uv_create_isolated_envs_install_local_wheel_and_rollback(self):
        with tempfile.TemporaryDirectory(prefix="sunshinecloud-python-env-") as raw:
            root = Path(raw)
            previous_root = runtime.ROOT_PREFIX
            previous_mamba_root = os.environ.get("MAMBA_ROOT_PREFIX")
            previous_path = os.environ.get("PATH", "")
            runtime.ROOT_PREFIX = root
            os.environ["MAMBA_ROOT_PREFIX"] = str(root)
            bundled_bin = str(UV.parent)
            path_entries = previous_path.split(os.pathsep)
            if bundled_bin not in path_entries:
                os.environ["PATH"] = os.pathsep.join([bundled_bin, *filter(None, path_entries)])

            def restore_runtime_environment():
                runtime.ROOT_PREFIX = previous_root
                if previous_mamba_root is None:
                    os.environ.pop("MAMBA_ROOT_PREFIX", None)
                else:
                    os.environ["MAMBA_ROOT_PREFIX"] = previous_mamba_root
                os.environ["PATH"] = previous_path

            self.addCleanup(restore_runtime_environment)
            (root / "envs").mkdir()
            (root / "pkgs").mkdir()
            runtime._configure_micromamba_root(root)
            requirements_dir = root / "inputs"
            requirements_dir.mkdir()
            wheel = _write_probe_wheel(requirements_dir)
            requirements = requirements_dir / "requirements.txt"
            requirements.write_text(
                f"--no-index\n--find-links {requirements_dir}\n"
                "sunshinecloud-probe==1.0\n",
                encoding="utf-8",
            )
            first = root / "envs" / "first"
            second = root / "envs" / "second"
            expected = "3.10"

            with python_env.create_python_environment(
                first,
                expected,
                application_id="first",
                expected_version=expected,
                configure=lambda staging: python_env.install_requirements(
                    staging, requirements, application_id="first",
                    dependency_input="local-wheel@1.0"
                ),
                dependency_input="local-wheel@1.0",
            ):
                probe = subprocess.run(
                    [str(first / "bin/python"), "-c",
                     "import pathlib, sys, sunshinecloud_probe; "
                     "assert pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]).resolve(); "
                     "print(sys.prefix, sunshinecloud_probe.__version__)",
                     str(first)],
                    check=False, text=True, capture_output=True,
                )
                self.assertEqual(
                    probe.returncode, 0,
                    f"managed Python could not import the installed wheel: {probe.stderr}",
                )
                self.assertIn("1.0", probe.stdout)
                validated = python_env.validate_python_environment(first, expected, application_id="first")
                self.assertIn("sunshinecloud-probe==1.0", validated.packages)
                self.assertEqual(validated.dependency_input, "local-wheel@1.0")

            with python_env.create_python_environment(
                second, expected, application_id="second", expected_version=expected
            ):
                result = subprocess.run(
                    [str(second / "bin/python"), "-c",
                     "import importlib.util; "
                     "assert importlib.util.find_spec('sunshinecloud_probe') is None; "
                     "print('isolated')"],
                    check=True, text=True, capture_output=True,
                )
                self.assertIn("isolated", result.stdout)

            marker = first / "preserve.marker"
            marker.write_text("previous environment")
            with self.assertRaisesRegex(RuntimeError, "integration rollback"):
                with python_env.create_python_environment(
                    first, expected, application_id="first", expected_version=expected
                ):
                    raise RuntimeError("integration rollback")
            self.assertEqual(marker.read_text(), "previous environment")
            self.assertEqual(list((root / ".environment-backups").glob("*")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
