import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.permissions import (
    prepare_user_data,
    require_administrator,
    require_application_access,
    secure_tree,
    secure_runtime_metadata,
    verify_application_permissions,
    authorize_command,
)


class PermissionTest(unittest.TestCase):
    @staticmethod
    def _production_stat_as(root: Path, uid: int):
        original_stat = Path.stat

        def stat(path, *args, **kwargs):
            result = original_stat(path, *args, **kwargs)
            if path == root or root in path.parents:
                return SimpleNamespace(st_uid=uid, st_gid=os.getgid(), st_mode=result.st_mode)
            return result

        return patch.object(Path, "stat", autospec=True, side_effect=stat)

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
    @patch("sunshinecloud.permissions.grp.getgrnam")
    def test_secure_tree_can_be_owned_by_service_user_for_mutable_venv(
        self, group_mock, chown_mock, user_mock
    ):
        group_mock.return_value.gr_gid = 2000
        user_mock.return_value.pw_uid = 1234
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "environment"
            (root / "lib" / "python3.10" / "site-packages").mkdir(parents=True)
            package = root / "lib" / "python3.10" / "site-packages" / "module.so"
            package.write_text("binary", encoding="utf-8")
            secure_tree(root, owner_name="sdwebui")
            self.assertEqual(root.stat().st_mode & 0o777, 0o750)
            self.assertEqual(package.stat().st_mode & 0o777, 0o640)
            self.assertIn(call(root, 1234, 2000), chown_mock.call_args_list)
            self.assertIn(call(package, 1234, 2000), chown_mock.call_args_list)

    @patch("sunshinecloud.permissions.grp.getgrnam")
    @patch("sunshinecloud.permissions.pwd.getpwnam")
    def test_verify_accepts_service_owned_environment_but_root_owned_source(
        self, user_mock, group_mock
    ):
        user_mock.return_value.pw_uid = 1234
        group_mock.return_value.gr_gid = os.getgid()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            environment = root / "environment"
            data = root / "data"
            app.mkdir()
            environment.mkdir()
            environment.chmod(0o2770)
            data.mkdir()
            original_stat = Path.stat

            def stat(path, *args, **kwargs):
                result = original_stat(path, *args, **kwargs)
                if path == environment or environment in path.parents:
                    return SimpleNamespace(st_uid=1234, st_gid=os.getgid(), st_mode=result.st_mode)
                if path == app or app in path.parents:
                    return SimpleNamespace(st_uid=0, st_gid=0, st_mode=result.st_mode)
                return result

            with patch.object(Path, "stat", autospec=True, side_effect=stat):
                verify_application_permissions(
                    app, environment, data, environment_user="sdwebui"
                )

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
            (app / "config_states").mkdir()
            (app / "config_states" / "saved.json").write_text(
                "keep config state", encoding="utf-8"
            )
            prepare_user_data(app, data, "sdwebui")
            self.assertTrue((app / "models").is_symlink())
            self.assertTrue((app / "config_states").is_symlink())
            self.assertEqual(
                (data / "models" / "checkpoint.safetensors").read_text(),
                "keep",
            )
            self.assertEqual(
                (data / "config_states" / "saved.json").read_text(),
                "keep config state",
            )
            prepare_user_data(app, data, "sdwebui")
            self.assertEqual(
                (data / "models" / "checkpoint.safetensors").read_text(),
                "keep",
            )
            self.assertEqual(
                (data / "config_states" / "saved.json").read_text(),
                "keep config state",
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

    @patch("sunshinecloud.permissions.pwd.getpwnam")
    @patch("sunshinecloud.permissions.os.chown")
    def test_identical_tracked_template_is_deduplicated_during_reinstall(
        self, _chown_mock, user_mock
    ):
        user_mock.return_value = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            data = root / "data"
            placeholder = app / "extensions" / "put extensions here.txt"
            placeholder.parent.mkdir(parents=True)
            placeholder.write_text("upstream template\n", encoding="utf-8")
            data_placeholder = data / "extensions" / placeholder.name
            data_placeholder.parent.mkdir(parents=True)
            data_placeholder.write_text("upstream template\n", encoding="utf-8")
            prepare_user_data(
                app,
                data,
                "sdwebui",
                tracked_paths=frozenset({"extensions/put extensions here.txt"}),
            )
            self.assertTrue((app / "extensions").is_symlink())
            self.assertEqual(data_placeholder.read_text(encoding="utf-8"), "upstream template\n")

    @patch("sunshinecloud.permissions.pwd.getpwnam")
    @patch("sunshinecloud.permissions.os.chown")
    def test_tracked_file_conflicting_with_user_data_aborts_without_mutation(
        self, _chown_mock, user_mock
    ):
        user_mock.return_value = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            data = root / "data"
            placeholder = app / "models" / "upstream.bin"
            placeholder.parent.mkdir(parents=True)
            placeholder.write_text("upstream", encoding="utf-8")
            destination = data / "models" / placeholder.name
            destination.parent.mkdir(parents=True)
            destination.write_text("user version", encoding="utf-8")
            with self.assertRaisesRegex(SunshineCloudError, "merge these files manually"):
                prepare_user_data(
                    app,
                    data,
                    "sdwebui",
                    tracked_paths=frozenset({"models/upstream.bin"}),
                )
            self.assertEqual(placeholder.read_text(encoding="utf-8"), "upstream")
            self.assertEqual(destination.read_text(encoding="utf-8"), "user version")

    @patch("sunshinecloud.permissions.pwd.getpwnam")
    @patch("sunshinecloud.permissions.os.chown")
    def test_prepare_user_data_rejects_symlink_that_escapes_data_root(
        self, _chown_mock, user_mock
    ):
        user_mock.return_value = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            data = root / "data"
            outside = root / "outside"
            app.mkdir()
            outside.mkdir()
            data.mkdir()
            (app / "models").symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(SunshineCloudError, "unexpected application data symlink"):
                prepare_user_data(app, data, "sdwebui")

    @patch("sunshinecloud.permissions.pwd.getpwnam")
    @patch("sunshinecloud.permissions.os.chown")
    def test_prepare_user_data_rejects_nested_symlink_escape(
        self, _chown_mock, user_mock
    ):
        user_mock.return_value = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            data = root / "data"
            (app / "models").mkdir(parents=True)
            outside = root / "private.bin"
            outside.touch()
            (app / "models" / "external.bin").symlink_to(outside)
            with self.assertRaisesRegex(SunshineCloudError, "symlink escapes"):
                prepare_user_data(app, data, "sdwebui")
            self.assertTrue(outside.exists())
            self.assertFalse((data / "models").exists())

    @patch("sunshinecloud.permissions.pwd.getpwnam")
    @patch(
        "sunshinecloud.permissions.os.chown",
        side_effect=[None, OSError("injected ownership failure"), None, None],
    )
    def test_failed_data_migration_restores_source_file_and_removes_link(
        self, _chown_mock, user_mock
    ):
        user_mock.return_value = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            data = root / "data"
            (app / "models").mkdir(parents=True)
            checkpoint = app / "models" / "checkpoint.bin"
            checkpoint.write_text("preserve", encoding="utf-8")
            with self.assertRaisesRegex(SunshineCloudError, "migration failed"):
                prepare_user_data(app, data, "sdwebui")
            self.assertEqual(checkpoint.read_text(encoding="utf-8"), "preserve")
            self.assertFalse((app / "models").is_symlink())
            self.assertFalse((data / "models").exists())

    @patch("sunshinecloud.permissions.pwd.getpwnam")
    @patch(
        "sunshinecloud.permissions.os.chown",
        side_effect=[None, OSError("injected link ownership failure"), None, None, None],
    )
    def test_failed_merge_restores_source_directory_mode(
        self, _chown_mock, user_mock
    ):
        user_mock.return_value = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            data = root / "data"
            source_directory = app / "models"
            source_directory.mkdir(parents=True)
            source_directory.chmod(0o710)
            (source_directory / "checkpoint.bin").write_text("preserve", encoding="utf-8")
            (data / "models").mkdir(parents=True)
            with self.assertRaisesRegex(SunshineCloudError, "migration failed"):
                prepare_user_data(app, data, "sdwebui")
            self.assertFalse(source_directory.is_symlink())
            self.assertEqual(source_directory.stat().st_mode & 0o777, 0o710)
            self.assertEqual(
                (source_directory / "checkpoint.bin").read_text(encoding="utf-8"),
                "preserve",
            )

    def test_repository_upgrade_guard_detects_untracked_files(self):
        from sunshinecloud.adapters.automatic1111 import _assert_repository_has_no_local_files

        with tempfile.TemporaryDirectory() as directory:
            repository = Path(directory)
            subprocess.run(["git", "init", "-q", str(repository)], check=True)
            subprocess.run(
                ["git", "-C", str(repository), "config", "user.email", "test@example.invalid"],
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(repository), "config", "user.name", "Test"],
                check=True,
            )
            (repository / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            subprocess.run(
                ["git", "-C", str(repository), "add", "tracked.txt"], check=True
            )
            subprocess.run(
                ["git", "-C", str(repository), "commit", "-qm", "initial"], check=True
            )
            (repository / "user-file.txt").write_text("preserve\n", encoding="utf-8")
            with self.assertRaisesRegex(SunshineCloudError, "user-file.txt"):
                _assert_repository_has_no_local_files(repository)

    def test_repository_upgrade_guard_detects_ignored_files(self):
        from sunshinecloud.adapters.automatic1111 import _assert_repository_has_no_local_files

        with tempfile.TemporaryDirectory() as directory:
            repository = Path(directory)
            subprocess.run(["git", "init", "-q", str(repository)], check=True)
            subprocess.run(
                ["git", "-C", str(repository), "config", "user.email", "test@example.invalid"],
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(repository), "config", "user.name", "Test"],
                check=True,
            )
            (repository / ".gitignore").write_text("local-cache/\n", encoding="utf-8")
            (repository / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repository), "add", "."], check=True)
            subprocess.run(
                ["git", "-C", str(repository), "commit", "-qm", "initial"], check=True
            )
            (repository / "local-cache").mkdir()
            (repository / "local-cache" / "user.bin").write_text("preserve", encoding="utf-8")
            with self.assertRaisesRegex(SunshineCloudError, "local-cache"):
                _assert_repository_has_no_local_files(repository)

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
            with self._production_stat_as(root, 0):
                with self.assertRaisesRegex(SunshineCloudError, "group/world writable"):
                    verify_application_permissions(app, environment, data)

    def test_verify_rejects_world_writable_production_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            environment = root / "environment"
            data = root / "data"
            app.mkdir(mode=0o757)
            app.chmod(0o757)
            environment.mkdir(mode=0o750)
            data.mkdir()
            with self._production_stat_as(root, 0):
                with self.assertRaisesRegex(
                    SunshineCloudError, "production directory is group/world writable"
                ):
                    verify_application_permissions(app, environment, data)

    def test_verify_rejects_non_root_owned_production_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            environment = root / "environment"
            data = root / "data"
            app.mkdir(mode=0o750)
            environment.mkdir(mode=0o750)
            data.mkdir()
            with self._production_stat_as(root, os.getuid() or 1234):
                with self.assertRaisesRegex(
                    SunshineCloudError, "production directory is not root-owned"
                ):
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


    @patch("sunshinecloud.permissions.os.removexattr")
    @patch("sunshinecloud.permissions.os.chown")
    @patch("sunshinecloud.permissions.grp.getgrnam")
    def test_secure_tree_removes_access_and_default_acls(
        self, group_mock, _chown_mock, removexattr_mock
    ):
        group_mock.return_value.gr_gid = 2000
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "environment"
            (root / "lib").mkdir(parents=True)
            (root / "lib" / "module.py").write_text("value = 1\\n", encoding="utf-8")
            secure_tree(root, owner_name=None)
            calls = [
                call(root, "system.posix_acl_access", follow_symlinks=False),
                call(root, "system.posix_acl_default", follow_symlinks=False),
                call(root / "lib", "system.posix_acl_access", follow_symlinks=False),
                call(root / "lib", "system.posix_acl_default", follow_symlinks=False),
                call(root / "lib" / "module.py", "system.posix_acl_access", follow_symlinks=False),
                call(root / "lib" / "module.py", "system.posix_acl_default", follow_symlinks=False),
            ]
            for expected in calls:
                self.assertIn(expected, removexattr_mock.call_args_list)


    @patch("sunshinecloud.permissions.pwd.getpwnam")
    @patch("sunshinecloud.permissions.os.chown")
    @patch("sunshinecloud.permissions.grp.getgrnam")
    @patch("sunshinecloud.permissions.pwd.getpwnam")
    @patch("sunshinecloud.permissions.os.chown")
    @patch("sunshinecloud.permissions.grp.getgrnam")
    def test_secure_tree_supports_application_specific_service_group(
        self, group_mock, chown_mock, user_mock
    ):
        group_mock.return_value.gr_gid = 120
        user_mock.return_value.pw_uid = 1234
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "comfyui-environment"
            (root / "bin").mkdir(parents=True)
            executable = root / "bin" / "python"
            executable.write_text("#!/bin/sh\n", encoding="utf-8")
            executable.chmod(0o755)
            secure_tree(root, group_name="comfyui", owner_name="comfyui")
            self.assertEqual(root.stat().st_mode & 0o7777, 0o2770)
            self.assertEqual(executable.stat().st_mode & 0o777, 0o770)
            self.assertIn(call(root, 1234, 120), chown_mock.call_args_list)

    @patch("sunshinecloud.permissions.os.geteuid", return_value=0)
    @patch("sunshinecloud.permissions.os.chown")
    @patch("sunshinecloud.permissions.os.chmod")
    @patch("sunshinecloud.permissions._remove_posix_acls")
    def test_runtime_metadata_is_root_owned_and_read_only(
        self, acl_mock, chmod_mock, chown_mock, _euid
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            metadata = root / "sunshinecloud-runtime.json"
            metadata.write_text("{}", encoding="utf-8")
            secure_runtime_metadata(root)
            chown_mock.assert_called_once_with(metadata, 0, 0)
            chmod_mock.assert_called_once_with(metadata, 0o640)
            acl_mock.assert_called_once_with(metadata)

    def test_verify_rejects_symlink_escaping_managed_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "app"
            environment = root / "environment"
            data = root / "data"
            outside = root / "outside"
            app.mkdir()
            environment.mkdir()
            data.mkdir()
            outside.mkdir()
            (environment / "escape").symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(SunshineCloudError, "symlink escapes"):
                verify_application_permissions(app, environment, data)

    def test_secure_tree_uses_setgid_service_group_for_mutable_venv(
        self, group_mock, chown_mock, user_mock
    ):
        group_mock.return_value.gr_gid = 120
        user_mock.return_value.pw_uid = 1234
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "environment"
            (root / "bin").mkdir(parents=True)
            executable = root / "bin" / "python"
            executable.write_text("#!/bin/sh\n", encoding="utf-8")
            executable.chmod(0o755)
            package = root / "module.py"
            package.write_text("value = 1\n", encoding="utf-8")
            secure_tree(root, group_name="sdwebui", owner_name="sdwebui")
            self.assertEqual(root.stat().st_mode & 0o7777, 0o2770)
            self.assertEqual((root / "bin").stat().st_mode & 0o7777, 0o2770)
            self.assertEqual(executable.stat().st_mode & 0o777, 0o770)
            self.assertEqual(package.stat().st_mode & 0o777, 0o660)
            self.assertIn(call(root, 1234, 120), chown_mock.call_args_list)


    def test_cli_permission_matrix_uses_application_and_admin_boundaries(self):
        with patch("sunshinecloud.permissions.require_administrator") as admin, patch("sunshinecloud.permissions.require_application_access") as app_access:
            authorize_command("install")
            admin.assert_called_once_with()
            app_access.assert_not_called()

        with patch("sunshinecloud.permissions.require_administrator") as admin, patch("sunshinecloud.permissions.require_application_access") as app_access:
            authorize_command("launch", application_installed=True)
            app_access.assert_called_once_with()
            admin.assert_not_called()

        with patch("sunshinecloud.permissions.require_administrator") as admin, patch("sunshinecloud.permissions.require_application_access") as app_access:
            authorize_command("launch", application_installed=False)
            admin.assert_called_once_with()
            app_access.assert_not_called()

    def test_cli_permission_matrix_rejects_undefined_commands(self):
        with self.assertRaisesRegex(SunshineCloudError, "no permission policy"):
            authorize_command("unexpected-command")

    def test_cli_permission_matrix_covers_application_and_read_only_commands(self):
        application_commands = ("start", "stop", "restart", "status", "logs", "health")
        for command in application_commands:
            with self.subTest(command=command):
                with patch("sunshinecloud.permissions.require_administrator") as admin, patch("sunshinecloud.permissions.require_application_access") as app_access:
                    authorize_command(command)
                    app_access.assert_called_once_with()
                    admin.assert_not_called()

        for command in ("list", "version", "doctor"):
            with self.subTest(command=command):
                with patch("sunshinecloud.permissions.require_administrator") as admin, patch("sunshinecloud.permissions.require_application_access") as app_access:
                    authorize_command(command)
                    app_access.assert_not_called()
                    admin.assert_not_called()

if __name__ == "__main__":
    unittest.main()
