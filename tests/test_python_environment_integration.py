"""Real uv integration coverage for isolated Python environments.

Run after installing the SunshineCloud Platform package so its pinned uv binary
is available at /opt/sunshinecloud/bin/uv. The normal unit-test suite remains
offline and does not require the platform installation.
"""
import csv
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from sunshinecloud import python_environment as python_env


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


@unittest.skipUnless(UV.is_file() and os.access(UV, os.X_OK), "requires installed bundled uv")
class PythonEnvironmentRealUvIntegrationTest(unittest.TestCase):
    def test_real_uv_creates_isolated_envs_installs_local_wheel_and_rolls_back(self):
        with tempfile.TemporaryDirectory(prefix="sunshinecloud-python-env-") as raw:
            root = Path(raw)
            requirements_dir = root / "inputs"
            requirements_dir.mkdir()
            wheel = _write_probe_wheel(requirements_dir)
            requirements = requirements_dir / "requirements.txt"
            requirements.write_text(\n                f"--no-index\n--find-links {requirements_dir}\n"\n                "sunshinecloud-probe==1.0\\n",\n                encoding="utf-8",\n            )
            first = root / "apps" / "first" / "venv"
            second = root / "apps" / "second" / "venv"
            selected_python = Path(sys.executable)
            expected = f"{sys.version_info.major}.{sys.version_info.minor}"

            with python_env.create_python_environment(
                first,
                selected_python,
                expected_version=expected,
                configure=lambda staging: python_env.install_requirements(
                    staging, requirements, dependency_input="local-wheel@1.0"
                ),
                dependency_input="local-wheel@1.0",
            ):
                probe = subprocess.run(
                    [str(first / "bin/python"), "-c",
                     "import sys, sunshinecloud_probe; "
                     "assert sys.prefix != sys.base_prefix; "
                     "print(sys.prefix, sunshinecloud_probe.__version__)"],
                    check=True, text=True, capture_output=True,
                )
                self.assertIn("1.0", probe.stdout)
                validated = python_env.validate_python_environment(first, expected)
                self.assertIn("sunshinecloud-probe==1.0", validated.packages)
                self.assertEqual(validated.dependency_input, "local-wheel@1.0")

            with python_env.create_python_environment(second, selected_python, expected_version=expected):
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
                with python_env.create_python_environment(first, selected_python, expected_version=expected):
                    raise RuntimeError("integration rollback")
            self.assertEqual(marker.read_text(), "previous environment")
            self.assertEqual(list(first.parent.glob(".venv.staging-*")), [])
            self.assertEqual(list(first.parent.glob(".venv.backup-*")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
