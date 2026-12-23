import copy
import json
import unittest
from pathlib import Path

from sunshinecloud.manifest import Manifest, load_manifest, list_manifests


MANIFEST_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "sunshinecloud"
    / "manifests"
    / "automatic1111.json"
)


class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.document = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    def test_automatic1111_manifest_is_registered_with_fixed_commit(self):
        manifest = load_manifest("automatic1111")
        self.assertEqual(manifest.version, "1.10.1")
        self.assertEqual(
            manifest.commit,
            "82a973c04367123ae98bd9abdf80d9eda9b910e2",
        )
        self.assertEqual(
            manifest.environment_path,
            "/opt/sunshinecloud/runtimes/environments/automatic1111",
        )
        self.assertEqual(manifest.application_path, "/apps/automatic1111")
        self.assertIn("--skip-prepare-environment", manifest.launch_command)
        self.assertEqual(manifest.pytorch["cpu"].torchaudio, None)

    def test_manifest_list_is_deterministic(self):
        manifests = list_manifests()
        self.assertEqual([item.id for item in manifests], ["automatic1111"])

    def test_manifest_rejects_root_service_user(self):
        document = copy.deepcopy(self.document)
        document["service"]["user"] = "root"
        with self.assertRaisesRegex(ValueError, "non-root"):
            Manifest.from_dict(document)

    def test_manifest_rejects_non_loopback_service(self):
        document = copy.deepcopy(self.document)
        document["service"]["host"] = "0.0.0.0"
        with self.assertRaisesRegex(ValueError, "127.0.0.1"):
            Manifest.from_dict(document)

    def test_manifest_rejects_undeclared_launch_placeholder(self):
        document = copy.deepcopy(self.document)
        document["launch"]["command"].append("{shell}")
        with self.assertRaisesRegex(ValueError, "unknown launch command placeholder"):
            Manifest.from_dict(document)

    def test_manifest_requires_exact_backend_wheel_configuration(self):
        document = copy.deepcopy(self.document)
        del document["runtime"]["pytorch"]["cuda-12.8"]
        with self.assertRaisesRegex(ValueError, "exactly the declared"):
            Manifest.from_dict(document)

    def test_manifest_rejects_unsafe_data_path(self):
        document = copy.deepcopy(self.document)
        document["paths"]["data"] = "/var/lib/sunshinecloud/automatic1111/../other"
        with self.assertRaisesRegex(ValueError, "normalized absolute"):
            Manifest.from_dict(document)


if __name__ == "__main__":
    unittest.main()
