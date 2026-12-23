import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.manifest import load_manifest
from sunshinecloud.services import caddy, supervisor


class SupervisorTest(unittest.TestCase):
    def test_config_has_non_root_user_and_process_group_cleanup(self):
        manifest = load_manifest("automatic1111")
        rendered = supervisor.render_config(manifest)
        self.assertIn("user=sdwebui", rendered)
        self.assertIn("stopasgroup=true", rendered)
        self.assertIn("killasgroup=true", rendered)
        self.assertIn("stdout_logfile_maxbytes=50MB", rendered)
        self.assertIn("stdout_logfile_backups=5", rendered)
        self.assertNotIn("user=root", rendered)

    @patch("sunshinecloud.services.supervisor.os.chown")
    @patch("sunshinecloud.services.supervisor.os.chmod")
    @patch("sunshinecloud.services.supervisor.grp.getgrnam")
    @patch("sunshinecloud.services.supervisor.reload_supervisor")
    @patch("sunshinecloud.services.supervisor.validate_config")
    def test_generate_config_writes_and_validates_separate_config(
        self, validate_mock, _reload_mock, group_mock, _chmod_mock, _chown_mock
    ):
        group_mock.return_value.gr_gid = 2000
        with tempfile.TemporaryDirectory() as directory:
            config_dir = Path(directory) / "supervisor"
            log_dir = Path(directory) / "logs"
            with patch("sunshinecloud.services.supervisor.CONFIG_DIR", config_dir), \
                    patch("sunshinecloud.services.supervisor.LOG_DIR", log_dir):
                path = supervisor.generate_config(load_manifest("automatic1111"))
            self.assertTrue(path.is_file())
            self.assertIn("sunshinecloud-automatic1111", path.read_text())
            validate_mock.assert_called_once()

    @patch("sunshinecloud.services.supervisor.os.chown")
    @patch("sunshinecloud.services.supervisor.os.chmod")
    @patch("sunshinecloud.services.supervisor.grp.getgrnam")
    @patch(
        "sunshinecloud.services.supervisor.reload_supervisor",
        side_effect=[SunshineCloudError("new configuration rejected"), None],
    )
    @patch("sunshinecloud.services.supervisor.validate_config")
    def test_failed_reload_restores_previous_config(
        self, _validate_mock, _reload_mock, group_mock, _chmod_mock, _chown_mock
    ):
        group_mock.return_value.gr_gid = 2000
        with tempfile.TemporaryDirectory() as directory:
            config_dir = Path(directory) / "supervisor"
            config_dir.mkdir()
            path = config_dir / "sunshinecloud-automatic1111.conf"
            path.write_text("old configuration\n", encoding="utf-8")
            with patch("sunshinecloud.services.supervisor.CONFIG_DIR", config_dir), \
                    patch("sunshinecloud.services.supervisor.LOG_DIR", Path(directory) / "logs"):
                with self.assertRaisesRegex(SunshineCloudError, "configuration update failed"):
                    supervisor.generate_config(load_manifest("automatic1111"))
            self.assertEqual(path.read_text(), "old configuration\n")


class CaddyTest(unittest.TestCase):
    def test_render_config_uses_https_auth_internal_ca_and_rotating_logs(self):
        rendered = caddy.render_config(load_manifest("automatic1111"), "$2a$hash")
        self.assertIn("tls internal", rendered)
        self.assertIn("basic_auth /*", rendered)
        self.assertIn("reverse_proxy 127.0.0.1:7860", rendered)
        self.assertIn("roll_size 50MiB", rendered)
        self.assertIn("$2a$hash", rendered)

    @patch("sunshinecloud.services.caddy.os.chown")
    @patch("sunshinecloud.services.caddy.os.chmod")
    @patch("sunshinecloud.services.caddy.reload_caddy")
    @patch("sunshinecloud.services.caddy.validate_config")
    @patch("sunshinecloud.services.caddy._password_hash", return_value="$2a$hash")
    @patch("sunshinecloud.services.caddy._caddy_path", return_value="/usr/bin/caddy")
    def test_generate_config_adds_import_and_writes_site_config(
        self, _caddy_path, _password, validate_mock, _reload, _chmod, _chown
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            caddyfile = root / "Caddyfile"
            caddyfile.write_text("{\n    admin off\n}\n", encoding="utf-8")
            with patch("sunshinecloud.services.caddy.CADDYFILE", caddyfile), \
                    patch("sunshinecloud.services.caddy.CONFIG_DIR", root / "conf.d"), \
                    patch("sunshinecloud.services.caddy.CREDENTIAL_DIR", root / "credentials"):
                path = caddy.generate_config(load_manifest("automatic1111"))
            self.assertTrue(path.is_file())
            self.assertIn("import /etc/caddy/conf.d/*.caddy", caddyfile.read_text())
            self.assertIn("tls internal", path.read_text())
            validate_mock.assert_called_once()

    @patch("sunshinecloud.services.caddy.os.chown")
    @patch("sunshinecloud.services.caddy.os.chmod")
    @patch(
        "sunshinecloud.services.caddy.reload_caddy",
        side_effect=[SunshineCloudError("caddy reload failed"), None],
    )
    @patch("sunshinecloud.services.caddy.validate_config")
    @patch("sunshinecloud.services.caddy._password_hash", return_value="$2a$hash")
    @patch("sunshinecloud.services.caddy._caddy_path", return_value="/usr/bin/caddy")
    def test_failed_reload_restores_previous_config(
        self, _caddy_path, _password, _validate, _reload, _chmod, _chown
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            caddyfile = root / "Caddyfile"
            caddyfile.write_text("old main config\n", encoding="utf-8")
            config_dir = root / "conf.d"
            config_dir.mkdir()
            path = config_dir / "sunshinecloud-automatic1111.caddy"
            path.write_text("old site config\n", encoding="utf-8")
            with patch("sunshinecloud.services.caddy.CADDYFILE", caddyfile), \
                    patch("sunshinecloud.services.caddy.CONFIG_DIR", config_dir), \
                    patch("sunshinecloud.services.caddy.CREDENTIAL_DIR", root / "credentials"):
                with self.assertRaisesRegex(SunshineCloudError, "configuration update failed"):
                    caddy.generate_config(load_manifest("automatic1111"))
            self.assertEqual(caddyfile.read_text(), "old main config\n")
            self.assertEqual(path.read_text(), "old site config\n")


if __name__ == "__main__":
    unittest.main()
