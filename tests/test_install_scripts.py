import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


class OfficialInstallerScriptsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.common = (SCRIPTS / "lib/install-common.sh").read_text(encoding="utf-8")
        cls.ubuntu = (SCRIPTS / "install-ubuntu.sh").read_text(encoding="utf-8")
        cls.debian = (SCRIPTS / "install-debian.sh").read_text(encoding="utf-8")
        cls.control = (ROOT / "debian/control").read_text(encoding="utf-8")
        cls.postinst = (ROOT / "debian/postinst").read_text(encoding="utf-8")

    def test_platform_wrappers_are_separate_and_pin_supported_releases(self):
        self.assertIn('sunshinecloud_install ubuntu "24.04 26.04"', self.ubuntu)
        self.assertIn('sunshinecloud_install debian "12 13"', self.debian)
        self.assertIn("set -Eeuo pipefail", self.ubuntu)
        self.assertIn("set -Eeuo pipefail", self.debian)

    def test_installer_requires_supported_checkout_and_amd64(self):
        self.assertIn('if [[ "$(dpkg --print-architecture)" != "amd64" ]]', self.common)
        self.assertIn('[[ ! -w "$parent_dir" ]]', self.common)
        self.assertIn('debian/control', self.common)
        self.assertIn('debian/runtime-tools.lock.json', self.common)
        self.assertIn('tools/vendor_runtime_tools.py', self.common)
        self.assertIn('dpkg-checkbuilddeps', self.common)
        self.assertIn('    git\n', self.common)
        self.assertIn('--platform-only', self.common)
        self.assertIn('--core-only', self.common)

    def test_standard_debian_build_hook_is_used(self):
        self.assertIn('dpkg-buildpackage -us -uc -b', self.common)
        self.assertIn('installed_package_version="$(dpkg-query -W -f=\'${Version}\' sunshinecloud-platform)"', self.common)
        self.assertIn('does not match the package built from this checkout', self.common)
        self.assertIn('dpkg-deb --extract "$deb_file" "$payload_dir"', self.common)
        self.assertIn('binary_sha256', self.common)
        self.assertIn('sunshinecloud-admin init-runtime', self.common)

    def test_service_accounts_use_isolated_micromamba_package_caches(self):
        self.assertIn('cache_dir="/var/cache/sunshinecloud/$account/pkgs"', self.postinst)
        self.assertIn('micromamba config append pkgs_dirs "$cache_dir"', self.postinst)
        self.assertIn('install -d -m 0750 -o "$account" -g "$account" "$cache_dir"', self.postinst)
        self.assertIn('micromamba config list | grep -Fq "$cache_dir"', self.postinst)

    def test_installer_upgrades_in_place_without_removing_or_purging(self):
        self.assertIn('install -y "$deb_file"', self.common)
        self.assertNotRegex(self.common, re.compile(r'(?i)apt(-get)?\s+(remove|purge)'))
        self.assertNotRegex(self.common, re.compile(r'(?i)dpkg\s+(-r|--remove|-P|--purge)'))
        self.assertIn('cmp --silent /usr/lib/sunshinecloud/runtime-tools/micromamba', self.common)
        self.assertIn('cmp --silent /usr/lib/sunshinecloud/runtime-tools/uv', self.common)

    def test_application_install_is_explicit_and_uses_admin_cli(self):
        self.assertIn('--with-automatic1111', self.common)
        self.assertIn('--application APP', self.common)
        self.assertIn('--backend BACKEND', self.common)
        self.assertIn('sudo sunshinecloud-admin install "$application" --backend "$backend"', self.common)
        self.assertIn("Manifest.from_dict", self.common)
        self.assertIn('No package purge was performed', self.common)

    def test_platform_declares_base_runtime_dependencies_without_caddy(self):
        package = self.control.split("Package: sunshinecloud-platform", 1)[1]
        self.assertIn("Breaks: sunshinecloud-core", package)
        self.assertIn("Replaces: sunshinecloud-core", package)
        for dependency in ("curl", "wget", "python3"):
            self.assertRegex(package, rf"(?m)^\s+{dependency},?$")
        self.assertNotRegex(package, re.compile(r"(?i)\bcaddy\b"))
        self.assertNotRegex(self.common, re.compile(r"(?i)\bcaddy\b"))

    def test_no_nvidia_driver_mutation_or_tls_bypass(self):
        self.assertNotRegex(
            self.common,
            re.compile(r'(?im)^\s*(?:sudo\s+)?(?:apt-get|apt|dpkg)\s+(?:install|remove|purge|upgrade).*\bnvidia'),
        )
        self.assertNotIn('--insecure', self.common)
        self.assertNotRegex(self.common, re.compile(r'(?i)curl\s+[^\n]*\s-k(?:\s|$)'))

    def test_runtime_manifest_is_checked_before_install(self):
        self.assertLess(
            self.common.index('Verifying package-bundled micromamba and uv'),
            self.common.index('Installing/upgrading the local Debian package'),
        )
        self.assertIn('manifest.get("architecture") != "amd64"', self.common)
        self.assertIn('hashlib.sha256(binary.read_bytes()).hexdigest()', self.common)


if __name__ == "__main__":
    unittest.main()
