import hashlib
import json
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sunshinecloud import models
from sunshinecloud.errors import OperationError, PermissionDeniedError
from sunshinecloud.manifest import ModelSpec


class ModelManagerTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.store_root = root / "shared-models"
        self.record_root = root / "records"
        self.data_root = root / "data" / "automatic1111"
        self.record_root.mkdir()
        self.data_root.mkdir(parents=True)
        self.content = b"verified bootstrap checkpoint bytes"
        self.digest = hashlib.sha256(self.content).hexdigest()
        self.spec = ModelSpec(
            id="meinamix-v11",
            filename="meinamix_meinaV11.safetensors",
            download_url="https://huggingface.co/example/model/resolve/main/model.safetensors",
            sha256=self.digest,
            model_page_url="https://civitai.com/models/7240?modelVersionId=119057",
            license_id="other",
            license_url="https://civitai.com/models/7240?modelVersionId=119057",
            model_type="checkpoint",
            file_format="safetensors",
            storage_subdirectory="checkpoints",
            target_directory="models/Stable-diffusion",
        )
        self.manifest = SimpleNamespace(
            id="automatic1111",
            user="sdwebui",
            data_path=str(self.data_root),
            default_model="meinamix-v11",
            models={"meinamix-v11": self.spec},
        )
        (self.record_root / "automatic1111.json").write_text(
            json.dumps({"state": "installed", "backend": "cpu"}),
            encoding="utf-8",
        )
        real_file_metadata = models._file_metadata

        def simulated_root_file_metadata(path):
            metadata = real_file_metadata(path)
            metadata["uid"] = 0
            metadata["gid"] = 0
            return metadata

        patches = (
            patch.object(models, "_file_metadata", side_effect=simulated_root_file_metadata),
            patch.object(models, "MODEL_STORE_ROOT", self.store_root),
            patch.object(models, "MODEL_REGISTRY", self.store_root / "registry.json"),
            patch.object(models, "MODEL_LOCK", self.store_root / ".model-manager.lock"),
            patch.object(models, "INSTALL_RECORD_ROOT", self.record_root),
            patch("sunshinecloud.models.os.geteuid", return_value=0),
            patch("sunshinecloud.models.pwd.getpwnam", return_value=SimpleNamespace(pw_uid=1001)),
            patch("sunshinecloud.models.grp.getgrnam", return_value=SimpleNamespace(gr_gid=1001)),
            patch("sunshinecloud.models.os.chown"),
            patch("sunshinecloud.models.os.fchown"),
        )
        self.patchers = [item for item in patches]
        for item in self.patchers:
            item.start()
            self.addCleanup(item.stop)

    def _fake_download(self, payload=None):
        data = self.content if payload is None else payload

        def run(command, *, timeout=None):
            staging = Path(command[command.index("--dir") + 1])
            filename = command[command.index("--out") + 1]
            (staging / filename).write_bytes(data)
            return SimpleNamespace(stdout="", stderr="")

        return run

    def test_install_preloads_verified_model_atomically_and_records_reference(self):
        with patch("sunshinecloud.models.run", side_effect=self._fake_download()) as download:
            result = models.ensure_preloaded_model(self.manifest)

        store_path = self.store_root / "checkpoints" / self.spec.filename
        target_path = self.data_root / self.spec.target_directory / self.spec.filename
        self.assertEqual(result["state"], "ready")
        self.assertEqual(store_path.read_bytes(), self.content)
        for directory in (
            self.data_root,
            self.data_root / "models",
            self.data_root / "models" / "Stable-diffusion",
        ):
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o750)
        self.assertTrue(target_path.is_symlink())
        self.assertEqual(target_path.resolve(), store_path.resolve())
        download.assert_called_once()
        registry = json.loads((self.store_root / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(
            registry["models"]["meinamix-v11"]["references"],
            ["automatic1111"],
        )
        record = json.loads(
            (self.record_root / "automatic1111.json").read_text(encoding="utf-8")
        )
        self.assertEqual(record["model_state"], "ready")
        self.assertEqual(record["preloaded_model"]["sha256"], self.digest)
        self.assertEqual(record["preloaded_model"]["license_id"], "other")
        self.assertEqual(record["preloaded_model"]["file_metadata"]["mode"], 0o644)
        self.assertEqual(record["preloaded_model"]["file_metadata"]["uid"], 0)
        self.assertEqual(record["preloaded_model"]["file_metadata"]["gid"], 0)

    def test_repeated_install_reuses_verified_shared_model(self):
        with patch("sunshinecloud.models.run", side_effect=self._fake_download()) as download:
            first = models.ensure_preloaded_model(self.manifest)
            second = models.ensure_preloaded_model(self.manifest)
        self.assertEqual(first["storage_path"], second["storage_path"])
        download.assert_called_once()

    def test_checksum_mismatch_removes_staging_and_never_promotes_file(self):
        with patch("sunshinecloud.models.run", side_effect=self._fake_download(b"tampered")):
            with self.assertRaisesRegex(OperationError, "SHA-256 mismatch"):
                models.ensure_preloaded_model(self.manifest)
        store_path = self.store_root / "checkpoints" / self.spec.filename
        self.assertFalse(store_path.exists())
        self.assertFalse(list((self.store_root / "checkpoints").glob(".meinamix-v11.staging-*")))

    def test_existing_wrong_target_is_never_overwritten(self):
        target_dir = self.data_root / self.spec.target_directory
        target_dir.mkdir(parents=True)
        target = target_dir / self.spec.filename
        target.write_bytes(b"user file must not be overwritten")
        with patch("sunshinecloud.models.run", side_effect=self._fake_download()):
            with self.assertRaisesRegex(OperationError, "refusing overwrite"):
                models.ensure_preloaded_model(self.manifest)
        self.assertEqual(target.read_bytes(), b"user file must not be overwritten")

    def test_target_symlink_escape_is_rejected(self):
        target_dir = self.data_root / self.spec.target_directory
        target_dir.mkdir(parents=True)
        outside = Path(self.temporary.name) / "outside.safetensors"
        outside.write_bytes(self.content)
        (target_dir / self.spec.filename).symlink_to(outside)
        with patch("sunshinecloud.models.run", side_effect=self._fake_download()):
            with self.assertRaisesRegex(OperationError, "points outside"):
                models.ensure_preloaded_model(self.manifest)

    def test_shared_model_is_reused_and_referenced_by_multiple_adapters(self):
        comfy_data = Path(self.temporary.name) / "data" / "comfyui"
        comfy_data.mkdir(parents=True)
        comfy_spec = ModelSpec(
            **{
                **self.spec.__dict__,
                "target_directory": "models/checkpoints",
            }
        )
        comfy = SimpleNamespace(
            id="comfyui",
            user="comfyui",
            data_path=str(comfy_data),
            default_model="meinamix-v11",
            models={"meinamix-v11": comfy_spec},
        )
        with patch("sunshinecloud.models.run", side_effect=self._fake_download()) as download:
            models.ensure_preloaded_model(self.manifest)
            models.ensure_preloaded_model(comfy)
        download.assert_called_once()
        registry = json.loads((self.store_root / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(
            registry["models"]["meinamix-v11"]["references"],
            ["automatic1111", "comfyui"],
        )
        self.assertTrue(
            (comfy_data / "models" / "checkpoints" / self.spec.filename).is_symlink()
        )

    def test_shared_model_reference_is_removed_only_after_purge(self):
        with patch("sunshinecloud.models.run", side_effect=self._fake_download()):
            models.ensure_preloaded_model(self.manifest)
        models.release_model_reference(self.manifest)
        registry = json.loads((self.store_root / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(registry["models"]["meinamix-v11"]["references"], [])
        self.assertTrue((self.store_root / "checkpoints" / self.spec.filename).is_file())

    def test_non_root_cannot_mutate_shared_model_store(self):
        with patch("sunshinecloud.models.os.geteuid", return_value=1000):
            with self.assertRaises(PermissionDeniedError):
                models.ensure_preloaded_model(self.manifest)

    def test_start_preflight_uses_recorded_model_and_detects_missing_file(self):
        with patch("sunshinecloud.models.run", side_effect=self._fake_download()):
            models.ensure_preloaded_model(self.manifest)
        with patch("sunshinecloud.models.sha256", side_effect=AssertionError("start preflight must not hash a 2GB model")):
            result = models.verify_preloaded_model(self.manifest)
        self.assertEqual(result["id"], "meinamix-v11")
        (self.data_root / self.spec.target_directory / self.spec.filename).unlink()
        with self.assertRaisesRegex(OperationError, "not the managed shared-model link"):
            models.verify_preloaded_model(self.manifest)

    def test_start_preflight_detects_shared_file_metadata_changes_without_full_hash(self):
        with patch("sunshinecloud.models.run", side_effect=self._fake_download()):
            models.ensure_preloaded_model(self.manifest)
        store_path = self.store_root / "checkpoints" / self.spec.filename
        metadata = store_path.stat()
        import os
        os.utime(store_path, ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 1_000_000))
        with patch("sunshinecloud.models.sha256", side_effect=AssertionError("start preflight must not hash")):
            with self.assertRaisesRegex(OperationError, "file metadata changed"):
                models.verify_preloaded_model(self.manifest)


if __name__ == "__main__":
    unittest.main()
