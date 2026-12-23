import json
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from sunshinecloud.adapters.automatic1111 import Automatic1111Adapter
from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.manifest import load_manifest


class AdapterLifecycleTest(unittest.TestCase):
    def _manifest(self, root):
        manifest = load_manifest("automatic1111")
        return replace(
            manifest,
            application_path=str(root / "apps" / "automatic1111"),
            environment_path=str(root / "runtimes" / "automatic1111"),
            data_path=str(root / "data" / "automatic1111"),
        )

    def test_uninstall_preserves_models_outputs_and_user_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            app = Path(manifest.application_path)
            environment = Path(manifest.environment_path)
            data = Path(manifest.data_path)
            app.mkdir(parents=True)
            environment.mkdir(parents=True)
            (data / "models").mkdir(parents=True)
            (data / "models" / "user-model.bin").write_text("preserve", encoding="utf-8")
            (data / "outputs").mkdir()
            (data / "outputs" / "image.png").write_text("preserve", encoding="utf-8")
            (data / "config").mkdir()
            (data / "config" / "ui.json").write_text("preserve", encoding="utf-8")

            adapter = Automatic1111Adapter(manifest)
            state_dir = root / "state"
            state_dir.mkdir()
            (state_dir / "automatic1111.json").write_text(
                json.dumps({"application": "automatic1111"}), encoding="utf-8"
            )
            with patch("sunshinecloud.adapters.automatic1111.STATE_DIR", state_dir), \
                    patch("sunshinecloud.adapters.automatic1111.require_administrator"), \
                    patch("sunshinecloud.adapters.automatic1111.supervisor.remove_config"), \
                    patch("sunshinecloud.adapters.automatic1111.caddy.remove_config"), \
                    patch.object(adapter, "status", return_value="STOPPED"):
                adapter.uninstall()

            self.assertFalse(app.exists())
            self.assertFalse(environment.exists())
            self.assertFalse((state_dir / "automatic1111.json").exists())
            self.assertEqual(
                (data / "models" / "user-model.bin").read_text(), "preserve"
            )
            self.assertEqual((data / "outputs" / "image.png").read_text(), "preserve")
            self.assertEqual((data / "config" / "ui.json").read_text(), "preserve")

    def test_failed_install_does_not_replace_previous_success_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self._manifest(root)
            app = Path(manifest.application_path)
            app.mkdir(parents=True)
            state_dir = root / "state"
            state_dir.mkdir()
            state_path = state_dir / "automatic1111.json"
            previous = json.dumps({"commit": "old", "backend": "cpu"})
            state_path.write_text(previous, encoding="utf-8")
            adapter = Automatic1111Adapter(manifest)

            @contextmanager
            def source_context(_manifest):
                yield app

            @contextmanager
            def failing_environment(*_args, **_kwargs):
                raise SunshineCloudError("simulated environment setup failure")
                yield None

            with patch("sunshinecloud.adapters.automatic1111.STATE_DIR", state_dir), \
                    patch.object(adapter, "validate"), \
                    patch("sunshinecloud.adapters.automatic1111.ensure_core_tools"), \
                    patch("sunshinecloud.adapters.automatic1111._installation_lock", source_context), \
                    patch("sunshinecloud.adapters.automatic1111._application_source", source_context), \
                    patch("sunshinecloud.adapters.automatic1111._install_pinned_repositories"), \
                    patch("sunshinecloud.adapters.automatic1111.prepare_user_data"), \
                    patch("sunshinecloud.adapters.automatic1111.create_environment", failing_environment):
                with self.assertRaisesRegex(SunshineCloudError, "simulated"):
                    adapter.install("cpu", force=True)

            self.assertEqual(json.loads(state_path.read_text()), json.loads(previous))


if __name__ == "__main__":
    unittest.main()
