import unittest

from sunshinecloud.manifest import load_manifest, list_manifests


class ManifestTest(unittest.TestCase):
    def test_automatic1111_manifest_is_registered_with_fixed_commit(self):
        manifest = load_manifest("automatic1111")
        self.assertEqual(manifest.version, "1.10.1")
        self.assertEqual(
            manifest.commit,
            "82a973c04367123ae98bd9abdf80d9eda9b910e2",
        )
        self.assertEqual(manifest.environment_path,
                         "/opt/sunshinecloud/runtimes/environments/automatic1111")
        self.assertEqual(manifest.application_path, "/apps/automatic1111")

    def test_manifest_list_is_deterministic(self):
        manifests = list_manifests()
        self.assertEqual([item.id for item in manifests], ["automatic1111"])


if __name__ == "__main__":
    unittest.main()
