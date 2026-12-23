import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.permissions import (
    prepare_user_data,
    require_administrator,
    require_application_access,
    secure_tree,
    verify_application_permissions,
)


class PermissionTest(unittest.TestCase):
    @patch("sunshinecloud.permissions.os.chown")
    @patch("sunshinecloud.permissions.grp.getgrnam")
    def test_secure_tree_removes_write_access_from_group_and_others(
        self, group_mock, _chown_mock
    ):
        group_mock.return_value.gr_gid = 2000
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "managed"
            root.mkdir(mode=0o777)
            executable = root / "entry"
            executable.write_text("#!/bin/sh\n", encoding="utf-8")
            executable.chmod(0o777)
            secure_tree(root)
            self.assertEqual(root.stat().st_mode & 0o777, 0o750)
            self.assertEqual(executable.stat().st_mode & 0o777, 0o750)
            self.assertFalse(executable.stat().st_mode & 0o022)

    @patch("sunshinecloud.permissions.pwd.getpwnam")
    @patch("sunshinecloud.permissions.os.chown")
    def test_prepare_user_data_moves_existing_files_and_is_idempotent(
        self, _chown_mock, user_mock
    ):
        user_mock.return_value = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            data = root / "data"
            (app / "models").mkdir(parents=True)
            (app / "models" / "checkpoint.safetensors").write_text(
                "keep", encoding="utf-8"
            )
            prepare_user_data(app, data, "sdwebui")
            self.assertTrue((app / "models").is_symlink())
            self.assertEqual(
                (data / "models" / "checkpoint.safetensors").read_text(),
                "keep",
            )
            prepare_user_data(app, data, "sdwebui")
            self.assertEqual(
                (data / "models" / "checkpoint.safetensors").read_text(),
                "keep",
            )

    @patch("sunshinecloud.permissions.pwd.getpwnam")
    @patch("sunshinecloud.permissions.os.chown")
    def test_prepare_user_data_refuses_colliding_user_data(
        self, _chown_mock, user_mock
    ):
        user_mock.return_value = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            data = root / "data"
            (app / "models").mkdir(parents=True)
            (app / "models" / "same.bin").touch()
            (data / "models").mkdir(parents=True)
            (data / "models" / "same.bin").touch()
            with self.assertRaisesRegex(SunshineCloudError, "merge these files manually"):
                prepare_user_data(app, data, "sdwebui")

    def test_verify_rejects_group_writable_production_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            environment = root / "environment"
            data = root / "data"
            app.mkdir(mode=0o750)
            environment.mkdir(mode=0o750)
            data.mkdir()
            (app / "writable").write_text("unsafe", encoding="utf-8")
            (app / "writable").chmod(0o660)
            with self.assertRaisesRegex(SunshineCloudError, "group/world writable"):
                verify_application_permissions(app, environment, data)

    @patch("sunshinecloud.permissions.os.geteuid", return_value=1000)
    def test_admin_operations_require_root(self, _euid):
        with self.assertRaisesRegex(SunshineCloudError, "requires root"):
            require_administrator()

    @patch("sunshinecloud.permissions.os.geteuid", return_value=1000)
    @patch("sunshinecloud.permissions.os.getegid", return_value=1000)
    @patch("sunshinecloud.permissions.os.getgroups", return_value=[1000])
    @patch("sunshinecloud.permissions.grp.getgrnam", side_effect=KeyError)
    def test_application_access_requires_a_management_group(
        self, _group, _groups, _egid, _euid
    ):
        with self.assertRaisesRegex(SunshineCloudError, "micromamba"):
            require_application_access()


if __name__ == "__main__":
    unittest.main()
