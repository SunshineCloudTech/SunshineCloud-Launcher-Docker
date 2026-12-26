import unittest
from unittest.mock import patch

from sunshinecloud.adapters import create_adapter
from sunshinecloud.adapters.base import ApplicationAdapter, AdapterCapabilities
from sunshinecloud.errors import NotInstalledError, SunshineCloudError
from sunshinecloud.manifest import load_manifest


class Automatic1111AdapterContractTests(unittest.TestCase):
    def setUp(self):
        self.manifest = load_manifest("automatic1111")
        self.adapter = create_adapter(self.manifest)

    def test_a1111_is_a_concrete_common_adapter_with_declared_capabilities(self):
        self.assertIsInstance(self.adapter, ApplicationAdapter)
        capabilities = self.adapter.capabilities
        self.assertIsInstance(capabilities, AdapterCapabilities)
        self.assertEqual(capabilities.compute_backends, self.manifest.compute_backends)
        self.assertEqual(capabilities.default_compute_backend, "cpu")
        self.assertTrue(capabilities.installation_report)
        self.assertTrue(capabilities.service_reconfiguration)
        for method in (
            "validate", "install", "start", "stop", "restart", "status",
            "logs", "healthcheck", "upgrade", "uninstall", "verify_operation",
        ):
            with self.subTest(method=method):
                self.assertTrue(callable(getattr(self.adapter, method)))

    def test_common_lifecycle_postconditions_are_verified(self):
        cases = {
            "install": "installed",
            "upgrade": "installed",
            "launch": "installed",
            "start": "running",
            "restart": "running",
            "stop": "stopped",
            "uninstall": "not-installed",
            "reconfigure": "installed",
        }
        for operation, state in cases.items():
            with self.subTest(operation=operation):
                with patch.object(
                    self.adapter, "installation_report",
                    return_value={"state": state, "issues": []},
                ):
                    self.adapter.verify_operation(operation)

    def test_incomplete_a1111_state_fails_common_postcondition(self):
        with patch.object(
            self.adapter, "installation_report",
            return_value={"state": "incomplete", "issues": ["environment missing"]},
        ):
            with self.assertRaisesRegex(SunshineCloudError, "postcondition failed"):
                self.adapter.verify_operation("install")

    def test_unknown_optional_operation_does_not_assume_a1111_specific_state(self):
        with patch.object(
            self.adapter, "installation_report",
            return_value={"state": "future-state", "issues": []},
        ):
            self.adapter.verify_operation("future-operation")


    def test_common_operation_preconditions_validate_install_and_installed_state(self):
        with patch.object(self.adapter, "validate") as validate:
            self.adapter.validate_operation("install", "cpu")
            validate.assert_called_once_with("cpu")

        with patch.object(
            self.adapter, "installation_report",
            return_value={"state": "not-installed", "issues": []},
        ):
            with self.assertRaisesRegex(NotInstalledError, "cannot perform start"):
                self.adapter.validate_operation("start")

if __name__ == "__main__":
    unittest.main()
