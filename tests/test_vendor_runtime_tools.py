import hashlib
import importlib.util
import io
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "vendor_runtime_tools.py"
SPEC = importlib.util.spec_from_file_location("sunshinecloud_vendor_runtime_tools", SCRIPT)
vendor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(vendor)


class VendorRuntimeToolsTest(unittest.TestCase):
    def _executable(self, path: Path, output: str) -> Path:
        path.write_text(f"#!/bin/sh\nprintf '%s\\n' {output!r}\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_debian_rules_vendor_runtime_assets_during_standard_build(self):
        rules = (ROOT / "debian" / "rules").read_text(encoding="utf-8")
        self.assertIn("override_dh_auto_build:", rules)
        self.assertIn("python3 tools/vendor_runtime_tools.py", rules)
        self.assertIn("dh_auto_build", rules)
        commands = [line.strip() for line in rules.splitlines() if line.startswith("\t")]
        self.assertLess(
            commands.index("python3 tools/vendor_runtime_tools.py"),
            commands.index("dh_auto_build"),
        )
        self.assertIn("dh_strip -Xmicromamba -Xruntime-tools/uv", rules)

    def test_lock_pins_amd64_release_assets_and_sha256(self):
        lock = vendor.read_lock()
        self.assertEqual(lock["architecture"], "amd64")
        self.assertEqual(lock["tools"]["micromamba"]["version"], "2.10.0")
        self.assertEqual(lock["tools"]["uv"]["version"], "0.14.0")
        for name in ("micromamba", "uv"):
            item = lock["tools"][name]
            self.assertNotIn("latest", item["url"])
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(item["url"].startswith("https://"))

    def test_verify_accepts_correct_digest_and_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = Path(directory) / "artifact"
            payload.write_bytes(b"pinned asset")
            expected = hashlib.sha256(b"pinned asset").hexdigest()
            self.assertEqual(vendor.verify(payload, expected, "fixture"), expected)
            with self.assertRaisesRegex(SystemExit, "SHA-256 mismatch"):
                vendor.verify(payload, hashlib.sha256(b"other").hexdigest(), "fixture")

    def test_stage_micromamba_verifies_and_executes_exact_pinned_version(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self._executable(root / "source", "2.10.0")
            output = root / "output"
            output.mkdir()
            item = {
                "release": "2.10.0-1",
                "version": "2.10.0",
                "url": "https://example.invalid/micromamba",
                "sha256": vendor.sha256(source),
                "sha256_source": "https://example.invalid/micromamba.sha256",
            }

            def fake_download(_url, destination):
                shutil.copyfile(source, destination)

            with patch.object(vendor, "download", side_effect=fake_download):
                record = vendor.stage_micromamba(item, output)

            self.assertEqual((output / "micromamba").read_bytes(), source.read_bytes())
            self.assertEqual(record["version"], "2.10.0")
            self.assertEqual(record["binary_sha256"], vendor.sha256(output / "micromamba"))

    def test_stage_uv_extracts_only_expected_regular_member_and_accepts_build_suffix(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._executable(
                root / "uv",
                "uv 0.14.0 (x86_64-unknown-linux-gnu)",
            )
            archive_path = root / "uv.tar.gz"
            member_name = "uv-x86_64-unknown-linux-gnu/uv"
            with tarfile.open(archive_path, "w:gz") as archive:
                info = tarfile.TarInfo(member_name)
                data = executable.read_bytes()
                info.size = len(data)
                info.mode = 0o755
                archive.addfile(info, io.BytesIO(data))
            item = {
                "release": "0.14.0",
                "version": "0.14.0",
                "url": "https://example.invalid/uv.tar.gz",
                "sha256": vendor.sha256(archive_path),
                "sha256_source": "https://example.invalid/uv.tar.gz.sha256",
                "archive_member": member_name,
            }
            output = root / "output"
            output.mkdir()

            def fake_download(_url, destination):
                shutil.copyfile(archive_path, destination)

            with patch.object(vendor, "download", side_effect=fake_download):
                record = vendor.stage_uv(item, output)

            self.assertEqual((output / "uv").read_bytes(), data)
            self.assertEqual(record["version"], "0.14.0")
            self.assertEqual(record["archive_sha256"], item["sha256"])
            self.assertTrue((output / "uv").stat().st_mode & 0o111)

    def test_atomic_build_staging_keeps_previous_payload_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / ".vendor-runtime-tools"
            output.mkdir()
            sentinel = output / "preserve"
            sentinel.write_text("old payload", encoding="utf-8")
            lock_path = root / "runtime-tools.lock.json"
            lock_path.write_text("{}", encoding="utf-8")

            def stage_mamba(_item, destination):
                (destination / "micromamba").write_text("new mamba", encoding="utf-8")
                return {"version": "2.10.0"}

            def fail_uv(_item, _destination):
                raise SystemExit("injected uv download failure")

            with patch.object(vendor, "ROOT", root), \
                    patch.object(vendor, "LOCK_PATH", lock_path), \
                    patch.object(vendor, "OUTPUT_DIR", output), \
                    patch.object(vendor, "read_lock", return_value={
                        "schema_version": 1,
                        "architecture": "amd64",
                        "tools": {"micromamba": {}, "uv": {}},
                    }), \
                    patch.object(vendor.platform, "system", return_value="Linux"), \
                    patch.object(vendor.platform, "machine", return_value="x86_64"), \
                    patch.object(vendor, "stage_micromamba", side_effect=stage_mamba), \
                    patch.object(vendor, "stage_uv", side_effect=fail_uv):
                with self.assertRaisesRegex(SystemExit, "injected uv download failure"):
                    vendor.main()

            self.assertEqual(sentinel.read_text(encoding="utf-8"), "old payload")
            self.assertFalse((output / "micromamba").exists())
            self.assertEqual(list(root.glob(".vendor-runtime-tools-staging-*")), [])
            self.assertEqual(list(root.glob(".vendor-runtime-tools-backup-*")), [])


if __name__ == "__main__":
    unittest.main()
