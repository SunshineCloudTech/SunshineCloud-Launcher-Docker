import os
import subprocess
import tempfile
import unittest
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[1]


class DebianMaintainerScriptTest(unittest.TestCase):
    def _sandbox(self, directory, reread_output="sunshinecloud-automatic1111: disappeared"):
        root = Path(directory)
        bindir = root / "bin"
        bindir.mkdir()
        log = root / "calls.log"
        scripts = {
            "rm": 'printf "rm %s\\n" "$*" >> "$TEST_LOG"\n',
            "supervisorctl": (
                'printf "supervisorctl %s\\n" "$*" >> "$TEST_LOG"\n'
                'if [ "$1" = status ]; then echo "sunshinecloud-automatic1111 RUNNING pid 123"; fi\n'
                'if [ "$1" = reread ]; then echo "$TEST_REREAD_OUTPUT"; fi\n'
            ),
        }
        for name, body in scripts.items():
            executable = bindir / name
            executable.write_text(f"#!/bin/sh\n{body}", encoding="utf-8")
            executable.chmod(0o755)
        env = os.environ.copy()
        env["PATH"] = f"{bindir}:{env['PATH']}"
        env["TEST_LOG"] = str(log)
        env["TEST_REREAD_OUTPUT"] = reread_output
        return env, log

    def test_package_upgrade_does_not_stop_or_remove_running_application(self):
        with tempfile.TemporaryDirectory() as directory:
            env, log = self._sandbox(directory)
            subprocess.run(
                ["sh", str(REPOSITORY / "debian/prerm"), "upgrade"],
                env=env, check=True,
            )
            self.assertFalse(log.exists())

    def test_remove_stops_only_its_supervisor_program_and_preserves_user_data(self):
        with tempfile.TemporaryDirectory() as directory:
            env, log = self._sandbox(directory)
            subprocess.run(
                ["sh", str(REPOSITORY / "debian/prerm"), "remove"],
                env=env, check=True,
            )
            calls = log.read_text(encoding="utf-8")
            self.assertIn("supervisorctl stop sunshinecloud-automatic1111", calls)
            self.assertIn("supervisorctl reread", calls)
            self.assertIn("supervisorctl update sunshinecloud-automatic1111", calls)
            self.assertNotIn("supervisorctl update\n", calls)
            self.assertNotIn("supervisorctl update ", calls.replace("supervisorctl update sunshinecloud-automatic1111", ""))
            self.assertIn(
                "rm -f /etc/supervisor/conf.d/sunshinecloud-automatic1111.conf",
                calls,
            )
            self.assertNotIn("/var/lib/sunshinecloud", calls)
            self.assertIn("rm -f /etc/supervisor/conf.d/sunshinecloud-comfyui.conf", calls)
            self.assertNotIn("supervisorctl status sunshinecloud-comfyui", calls)
            self.assertNotIn("supervisorctl stop sunshinecloud-comfyui", calls)
            self.assertIn("rm -f /etc/supervisor/conf.d/sunshinecloud-forge.conf", calls)

    def test_remove_does_not_apply_unrelated_supervisor_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            env, log = self._sandbox(directory, reread_output="other-service: changed")
            subprocess.run(
                ["sh", str(REPOSITORY / "debian/prerm"), "remove"],
                env=env, check=True,
            )
            calls = log.read_text(encoding="utf-8")
            self.assertIn("supervisorctl reread", calls)
            self.assertNotIn("supervisorctl update", calls)

    def test_purge_removes_only_framework_owned_configuration_and_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            env, log = self._sandbox(directory)
            subprocess.run(
                ["sh", str(REPOSITORY / "debian/postrm"), "purge"],
                env=env, check=True,
            )
            calls = log.read_text(encoding="utf-8").splitlines()
            self.assertIn(
                "rm -f /etc/supervisor/conf.d/sunshinecloud-automatic1111.conf",
                calls,
            )
            self.assertIn(
                "rm -f /etc/caddy/conf.d/sunshinecloud-automatic1111.caddy",
                calls,
            )
            self.assertIn(
                "rm -f /etc/sunshinecloud/caddy/automatic1111.credentials",
                calls,
            )
            self.assertNotIn("rm -rf /var/lib/sunshinecloud/automatic1111", calls)
            self.assertFalse(any("comfyui" in call or "forge" in call for call in calls))

    def test_package_install_manifest_and_sudoers_targets_are_scoped(self):
        contents = (REPOSITORY / "debian/sunshinecloud-platform.install").read_text(
            encoding="utf-8"
        )
        self.assertIn("automatic1111.json etc/sunshinecloud/apps/", contents)
        self.assertIn("forge.json etc/sunshinecloud/apps/", contents)
        self.assertIn("debian/sunshinecloud etc/sudoers.d/", contents)
        sudoers = (REPOSITORY / "debian/sunshinecloud").read_text(encoding="utf-8")
        self.assertIn("%micromamba ", sudoers)
        self.assertIn("%micromamba-admin ", sudoers)



    def test_postinst_reconfigures_existing_application_after_install_or_upgrade(self):
        contents = (REPOSITORY / "debian/postinst").read_text(encoding="utf-8")
        self.assertIn('if [ -f /var/lib/sunshinecloud/apps/automatic1111.json ]', contents)
        self.assertIn('/var/lib/sunshinecloud/apps/automatic1111.json', contents)
        self.assertIn('sunshinecloud-admin reconfigure automatic1111', contents)
        self.assertIn('if [ -f /var/lib/sunshinecloud/apps/forge.json ]', contents)
        self.assertIn('sunshinecloud-admin reconfigure forge', contents)


    def test_postinst_creates_forge_service_identity_and_data_root(self):
        contents = (REPOSITORY / "debian/postinst").read_text(encoding="utf-8")
        self.assertIn("getent group forge >/dev/null || addgroup --system forge", contents)
        self.assertIn("adduser --system --group --home /home/forge", contents)
        self.assertIn("usermod -a -G micromamba forge", contents)
        self.assertIn("install -d -m 0750 -o forge -g forge /var/lib/sunshinecloud/forge", contents)
        self.assertIn("install -d -m 0755 -o root -g root /opt/sunshinecloud/etc/profile.d", contents)
        self.assertIn('install -m 0640 -o "$account" -g "$account" /dev/null "$home/.condarc"', contents)
        self.assertIn('env HOME="$home" MAMBA_ROOT_PREFIX=/opt/sunshinecloud', contents)
        self.assertIn('/opt/sunshinecloud/bin/micromamba shell init -s bash -r /opt/sunshinecloud', contents)
        self.assertIn('chown "$account:$account" "$home/.bashrc"', contents)
        self.assertIn('micromamba config set use_uv true', contents)
        self.assertIn('micromamba config set always_copy true', contents)

    def test_postinst_is_valid_shell(self):
        subprocess.run(["sh", "-n", str(REPOSITORY / "debian/postinst")], check=True)
        subprocess.run(["sh", "-n", str(REPOSITORY / "debian/prerm")], check=True)


    def test_tmpfiles_policy_provisions_sticky_group_shared_operation_lock(self):
        install_manifest = (REPOSITORY / "debian/sunshinecloud-platform.install").read_text(encoding="utf-8")
        tmpfiles = (REPOSITORY / "debian/sunshinecloud.conf").read_text(encoding="utf-8")
        postinst = (REPOSITORY / "debian/postinst").read_text(encoding="utf-8")
        self.assertIn("debian/sunshinecloud.conf usr/lib/tmpfiles.d/", install_manifest)
        self.assertEqual(tmpfiles, "d /run/lock/sunshinecloud 3770 root micromamba -\n")
        self.assertIn("install -d -m 3770 -o root -g micromamba /run/lock/sunshinecloud", postinst)

if __name__ == "__main__":
    unittest.main()
