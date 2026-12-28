import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sunshinecloud.manifest import (
    Manifest,
    _resolve_automatic1111_application_path,
    load_manifest,
    list_manifests,
)


MANIFEST_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "sunshinecloud"
    / "manifests"
    / "automatic1111.json"
)


class ManifestTest(unittest.TestCase):
    def _make_a1111_git_checkout(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", str(path)], check=True, capture_output=True, text=True)
        subprocess.run(["git", "-C", str(path), "config", "user.name", "SunshineCloud Test"], check=True)
        subprocess.run(["git", "-C", str(path), "config", "user.email", "test@example.invalid"], check=True)
        (path / "README.md").write_text("legacy A1111 checkout fixture\\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(path), "add", "README.md"], check=True)
        subprocess.run(
            ["git", "-C", str(path), "commit", "-m", "test legacy checkout"],
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            [
                "git", "-C", str(path), "remote", "add", "origin",
                "https://github.com/AUTOMATIC1111/stable-diffusion-webui.git",
            ],
            check=True,
        )

    def setUp(self):
        self.document = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


    def test_manifest_accepts_exact_additional_python_pins_and_rejects_torch_overrides(self):
        forge_path = (
            Path(__file__).resolve().parents[1]
            / "src" / "sunshinecloud" / "manifests" / "forge.json"
        )
        document = json.loads(forge_path.read_text(encoding="utf-8"))
        manifest = Manifest.from_dict(document)
        self.assertEqual(manifest.python_requirements, ("joblib==1.4.2",))

        for invalid in ("joblib>=1.4", "torch==2.3.1", "joblib==1.4.2\\n--index-url=https://example.com"):
            with self.subTest(requirement=invalid):
                changed = copy.deepcopy(document)
                changed["runtime"]["dependencies"]["python_requirements"] = [invalid]
                with self.assertRaisesRegex(ValueError, "exact non-PyTorch package pins"):
                    Manifest.from_dict(changed)

    def test_manifest_schema_version_is_required(self):
        document = copy.deepcopy(self.document)
        document.pop("schema_version")
        with self.assertRaisesRegex(ValueError, "manifest missing required field: schema_version"):
            Manifest.from_dict(document)

    def test_manifest_schema_version_is_explicit_and_validated(self):
        document = copy.deepcopy(self.document)
        document["schema_version"] = 1
        self.assertEqual(Manifest.from_dict(document).schema_version, 1)

        for unsupported in (0, 2, "1", True, None):
            with self.subTest(schema_version=unsupported):
                invalid = copy.deepcopy(document)
                invalid["schema_version"] = unsupported
                with self.assertRaisesRegex(ValueError, "unsupported manifest schema_version"):
                    Manifest.from_dict(invalid)

    def test_manifest_requires_supported_runtime_managers(self):
        manifest = Manifest.from_dict(self.document)
        self.assertEqual(manifest.environment_manager, "micromamba")
        self.assertEqual(manifest.package_manager, "uv")

        for field, invalid in (
            ("environment_manager", "uv"),
            ("package_manager", "pip"),
        ):
            with self.subTest(field=field):
                document = copy.deepcopy(self.document)
                document["runtime"][field] = invalid
                with self.assertRaisesRegex(ValueError, "runtime\\."):
                    Manifest.from_dict(document)

        for field in ("environment_manager", "package_manager"):
            with self.subTest(missing=field):
                document = copy.deepcopy(self.document)
                document["runtime"].pop(field)
                with self.assertRaisesRegex(ValueError, "runtime\\."):
                    Manifest.from_dict(document)

    def test_automatic1111_manifest_is_registered_with_fixed_commit(self):
        manifest = Manifest.from_dict(self.document)
        self.assertEqual(manifest.version, "1.10.1")
        self.assertEqual(
            manifest.commit,
            "82a973c04367123ae98bd9abdf80d9eda9b910e2",
        )
        self.assertEqual(
            manifest.environment_path,
            "/opt/sunshinecloud/envs/automatic1111",
        )
        self.assertEqual(manifest.application_path, "/app/stable-diffusion-webui")
        self.assertNotIn("--skip-prepare-environment", manifest.launch_command)
        self.assertNotIn("--skip-install", manifest.launch_command)
        self.assertNotIn("--skip-version-check", manifest.launch_command)
        self.assertIn("--skip-torch-cuda-test", manifest.launch_command)
        self.assertIn("--no-download-sd-model", manifest.launch_command)
        self.assertIn("--api", manifest.launch_command)
        self.assertIn("--enable-insecure-extension-access", manifest.launch_command)
        launch_environment = dict(manifest.launch_environment)
        self.assertEqual(launch_environment["SSL_CERT_FILE"], "/etc/ssl/certs/ca-certificates.crt")
        self.assertEqual(launch_environment["SSL_CERT_DIR"], "/etc/ssl/certs")
        self.assertEqual(manifest.pytorch["cpu"].torchaudio, "2.11.0")
        sd_repository = next(
            item for item in manifest.repositories
            if item["name"] == "stable-diffusion-stability-ai"
        )
        self.assertEqual(
            sd_repository["url"],
            "https://github.com/w-e-w/stablediffusion.git",
        )
        self.assertEqual(
            sd_repository["commit"],
            "cf1d67a6fd5ea1aa600c4df58e5b47da45f6bdbf",
        )
        launch_environment = dict(manifest.launch_environment)
        self.assertEqual(launch_environment["STABLE_DIFFUSION_REPO"], sd_repository["url"])
        self.assertEqual(
            launch_environment["STABLE_DIFFUSION_COMMIT_HASH"],
            sd_repository["commit"],
        )
        self.assertNotIn("Stability-AI/stablediffusion.git", json.dumps(self.document))
        self.assertEqual(
            [package["url"] for package in manifest.python_packages],
            [
                "https://files.pythonhosted.org/packages/20/12/38679034af332785aac8774540895e234f4d07f7545804097de4b666afd8/packaging-25.0-py3-none-any.whl#sha256=29572ef2b1f17581046b3a2227d5c611fb25ec70ca1ba8554b24b0e69331a484",
                "https://github.com/openai/CLIP/archive/d05afc436d78f1c48dc0dbf8e5980a9d471f35f6.zip",
            ],
        )
        self.assertTrue(all(package["no_dependencies"] for package in manifest.python_packages))

    def test_automatic1111_uses_fresh_path_and_preserves_valid_legacy_checkout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fresh = root / "app" / "stable-diffusion-webui"
            legacy = root / "apps" / "automatic1111"
            self.assertEqual(
                _resolve_automatic1111_application_path(
                    str(fresh), expected_repository="https://github.com/AUTOMATIC1111/stable-diffusion-webui.git", fresh_path=fresh, legacy_path=legacy
                ),
                str(fresh),
            )

            self._make_a1111_git_checkout(legacy)
            self.assertEqual(
                _resolve_automatic1111_application_path(
                    str(fresh), expected_repository="https://github.com/AUTOMATIC1111/stable-diffusion-webui.git",
                    fresh_path=fresh, legacy_path=legacy
                ),
                str(legacy),
            )

    def test_automatic1111_legacy_checkout_rejects_unexpected_origin(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fresh = root / "app" / "stable-diffusion-webui"
            legacy = root / "apps" / "automatic1111"
            self._make_a1111_git_checkout(legacy)
            subprocess.run(
                [
                    "git", "-C", str(legacy), "remote", "set-url", "origin",
                    "https://github.com/example/unrelated.git",
                ],
                check=True,
            )
            with self.assertRaisesRegex(ValueError, "not a valid checkout"):
                _resolve_automatic1111_application_path(
                    str(fresh),
                    expected_repository="https://github.com/AUTOMATIC1111/stable-diffusion-webui.git",
                    fresh_path=fresh,
                    legacy_path=legacy,
                )

    def test_automatic1111_path_resolver_rejects_conflicts_and_unsafe_legacy_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fresh = root / "app" / "stable-diffusion-webui"
            legacy = root / "apps" / "automatic1111"
            fresh.mkdir(parents=True)
            legacy.mkdir(parents=True)
            (legacy / ".git").mkdir()
            with self.assertRaisesRegex(ValueError, "both .* exist"):
                _resolve_automatic1111_application_path(
                    str(fresh), expected_repository="https://github.com/AUTOMATIC1111/stable-diffusion-webui.git",
                    fresh_path=fresh, legacy_path=legacy
                )

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fresh = root / "app" / "stable-diffusion-webui"
            legacy = root / "apps" / "automatic1111"
            legacy.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "not a safe managed Git checkout"):
                _resolve_automatic1111_application_path(
                    str(fresh), expected_repository="https://github.com/AUTOMATIC1111/stable-diffusion-webui.git",
                    fresh_path=fresh, legacy_path=legacy
                )

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fresh = root / "app" / "stable-diffusion-webui"
            legacy = root / "apps" / "automatic1111"
            legacy.parent.mkdir(parents=True)
            legacy.symlink_to(root / "outside", target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "not a safe managed Git checkout"):
                _resolve_automatic1111_application_path(
                    str(fresh), fresh_path=fresh, legacy_path=legacy
                )

    def test_all_application_manifests_pin_complete_family_for_all_required_backends(self):
        expected_backends = ("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0")
        for app_id in ("automatic1111", "forge", "comfyui"):
            with self.subTest(application=app_id):
                manifest_path = (
                    Path(__file__).resolve().parents[1]
                    / "src"
                    / "sunshinecloud"
                    / "manifests"
                    / f"{app_id}.json"
                )
                manifest = Manifest.from_dict(
                    json.loads(manifest_path.read_text(encoding="utf-8"))
                )
                self.assertEqual(manifest.compute_backends, expected_backends)
                self.assertEqual(manifest.multi_gpu_policy, "all-visible-gpus")
                expected_abi = "cp313" if app_id == "comfyui" else "cp310"
                self.assertEqual(manifest.default_model, "meinamix-v11")
                preload = manifest.models[manifest.default_model]
                # Deployment CI may replace the production model with a tiny
                # fixture; the manifest contract is a validated SHA-256, not a
                # hard-coded digest.
                self.assertRegex(preload.sha256, r"^[0-9a-f]{64}$")
                self.assertEqual(preload.license_id, "other")
                self.assertEqual(preload.model_type, "checkpoint")
                self.assertEqual(preload.file_format, "safetensors")
                self.assertEqual(
                    preload.target_directory,
                    "models/checkpoints" if app_id == "comfyui" else "models/Stable-diffusion",
                )
                for backend in expected_backends:
                    spec = manifest.pytorch[backend]
                    self.assertEqual(spec.torch, "2.11.0")
                    self.assertEqual(spec.torchvision, "0.26.0")
                    self.assertEqual(spec.torchaudio, "2.11.0")
                    self.assertEqual(spec.python_abi, expected_abi)
                    expected_hardware = {
                        "cpu": (None, None, None),
                        "cuda-12.6": ("525.60.13", "560.35.05", "5.0"),
                        "cuda-12.8": ("525.60.13", "570.124.06", "7.5"),
                        "cuda-13.0": ("580", "580.65.06", "7.5"),
                    }[backend]
                    self.assertEqual(
                        (spec.minimum_driver, spec.recommended_driver, spec.minimum_compute_capability),
                        expected_hardware,
                    )
                    self.assertEqual(spec.cuda, {
                        "cpu": None,
                        "cuda-12.6": "12.6",
                        "cuda-12.8": "12.8",
                        "cuda-13.0": "13.0",
                    }[backend])
                    self.assertEqual(
                        spec.index_url,
                        {
                            "cpu": "https://download.pytorch.org/whl/cpu",
                            "cuda-12.6": "https://download.pytorch.org/whl/cu126",
                            "cuda-12.8": "https://download.pytorch.org/whl/cu128",
                            "cuda-13.0": "https://download.pytorch.org/whl/cu130",
                        }[backend],
                    )

    def test_manifest_rejects_unsafe_preload_model_metadata(self):
        invalid_mutations = (
            (lambda document: document["models"]["preload"]["meinamix-v11"].update(
                target_directory="../outside"
            ), "safe relative POSIX directory"),
            (lambda document: document["models"]["preload"]["meinamix-v11"].update(
                sha256="not-a-sha256"
            ), "64-character lowercase SHA-256"),
            (lambda document: document["models"]["preload"]["meinamix-v11"].update(
                download_url="http://example.com/model.safetensors"
            ), "HTTPS URL"),
            (lambda document: document["models"].update(default="unknown-model"), "models.default"),
        )
        for mutate, message in invalid_mutations:
            with self.subTest(message=message):
                document = copy.deepcopy(self.document)
                mutate(document)
                with self.assertRaisesRegex(ValueError, message):
                    Manifest.from_dict(document)

    def test_python_package_url_allows_only_sha256_fragment(self):
        document = copy.deepcopy(self.document)
        package = document["runtime"]["dependencies"]["python_packages"][0]
        package["url"] = (
            "https://files.pythonhosted.org/packages/packaging-25.0.whl"
            "#sha256=29572ef2b1f17581046b3a2227d5c611fb25ec70ca1ba8554b24b0e69331a484"
        )
        Manifest.from_dict(document)

        package["url"] = "https://files.pythonhosted.org/packages/packaging-25.0.whl#egg=packaging"
        with self.assertRaisesRegex(ValueError, "must be an HTTPS URL"):
            Manifest.from_dict(document)

    def test_a1111_and_forge_pin_torch_2_11_compatible_clip_source(self):
        for app_id in ("automatic1111", "forge"):
            with self.subTest(app=app_id):
                path = (
                    Path(__file__).resolve().parents[1]
                    / "src"
                    / "sunshinecloud"
                    / "manifests"
                    / f"{app_id}.json"
                )
                document = json.loads(path.read_text(encoding="utf-8"))
                urls = [
                    package["url"]
                    for package in document["runtime"]["dependencies"]["python_packages"]
                ]
                self.assertIn(
                    "https://files.pythonhosted.org/packages/20/12/38679034af332785aac8774540895e234f4d07f7545804097de4b666afd8/packaging-25.0-py3-none-any.whl#sha256=29572ef2b1f17581046b3a2227d5c611fb25ec70ca1ba8554b24b0e69331a484",
                    urls,
                )
                self.assertIn(
                    "https://github.com/openai/CLIP/archive/"
                    "d05afc436d78f1c48dc0dbf8e5980a9d471f35f6.zip",
                    urls,
                )
                self.assertFalse(any("d50d76daa670286dd6cacf3bcd80b5e4823fc8e1" in url for url in urls))

    def test_manifest_rejects_invalid_python_abi_and_cuda_hardware_metadata(self):
        invalid_mutations = (
            (
                lambda document: document["runtime"]["pytorch"]["cuda-13.0"].update(python_abi="cp313"),
                "python_abi must match runtime.python",
            ),
            (
                lambda document: document["runtime"]["pytorch"]["cuda-12.8"].update(minimum_driver="not-a-version"),
                "minimum_driver must be a numeric version",
            ),
            (
                lambda document: document["runtime"]["pytorch"]["cuda-12.6"].update(
                    minimum_driver="600.0", recommended_driver="560.35.05"
                ),
                "minimum driver exceeds recommended driver",
            ),
            (
                lambda document: document["runtime"]["pytorch"]["cuda-13.0"].update(
                    minimum_compute_capability="7"
                ),
                "minimum_compute_capability must be major.minor",
            ),
            (
                lambda document: document["runtime"]["hardware"].update(
                    multi_gpu_policy="any-visible-gpu"
                ),
                "multi_gpu_policy must be all-visible-gpus",
            ),
        )
        for mutate, message in invalid_mutations:
            with self.subTest(message=message):
                document = copy.deepcopy(self.document)
                mutate(document)
                with self.assertRaisesRegex(ValueError, message):
                    Manifest.from_dict(document)

    def test_manifest_rejects_missing_or_null_torchaudio(self):
        for invalid_value in (None, "", "latest"):
            with self.subTest(torchaudio=invalid_value):
                document = copy.deepcopy(self.document)
                document["runtime"]["pytorch"]["cpu"]["torchaudio"] = invalid_value
                with self.assertRaisesRegex(ValueError, "torchaudio must be a pinned version"):
                    Manifest.from_dict(document)

        document = copy.deepcopy(self.document)
        document["runtime"]["pytorch"]["cpu"].pop("torchaudio")
        with self.assertRaisesRegex(ValueError, "torchaudio is required"):
            Manifest.from_dict(document)

    def test_manifest_declares_pascal_cuda_backend_and_native_libraries(self):
        manifest = Manifest.from_dict(self.document)
        self.assertIn("cuda-12.6", manifest.compute_backends)
        self.assertEqual(manifest.pytorch["cuda-12.6"].cuda, "12.6")
        self.assertEqual(
            manifest.pytorch["cuda-12.6"].index_url,
            "https://download.pytorch.org/whl/cu126",
        )
        self.assertIn(("libgl1",), manifest.system_packages)
        self.assertIn(("libglib2.0-0", "libglib2.0-0t64"), manifest.system_packages)

    def test_comfyui_manifest_pins_python_torch_and_data_layout(self):
        manifest = load_manifest("comfyui")
        self.assertEqual(manifest.version, "0.50.0")
        self.assertEqual(manifest.commit, "42fcf290e59d10fc02f0ffeda9a2be8232402b88")
        self.assertEqual(manifest.python, "3.13")
        self.assertEqual(manifest.environment_manager, "micromamba")
        self.assertEqual(manifest.package_manager, "uv")
        self.assertEqual(manifest.application_path, "/app/stable-diffusion-comfyui")
        self.assertEqual(manifest.environment_path, "/opt/sunshinecloud/envs/comfyui")
        self.assertEqual(manifest.data_path, "/var/lib/sunshinecloud/comfyui")
        self.assertEqual(manifest.compute_backends, ("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0"))
        self.assertEqual(manifest.healthcheck_path, "/api/system_stats")
        self.assertEqual(manifest.pytorch["cuda-13.0"].index_url, "https://download.pytorch.org/whl/cu130")
        self.assertIn("--base-directory", manifest.launch_command)
        self.assertIn("{data}", manifest.launch_command)
        self.assertEqual(manifest.user, "comfyui")

    def test_manifest_rejects_unsupported_cuda_12_1_and_13_2_backends(self):
        for backend in ("cuda-12.1", "cuda-13.2"):
            with self.subTest(backend=backend):
                document = copy.deepcopy(self.document)
                document["runtime"]["compute_backends"].append(backend)
                with self.assertRaisesRegex(
                    ValueError,
                    "runtime.compute_backends must be exactly CPU, CUDA 12.6, CUDA 12.8, and CUDA 13.0",
                ):
                    Manifest.from_dict(document)

    def test_package_manifest_loader_preserves_hash_pinned_package_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("sunshinecloud.manifest.SYSTEM_MANIFEST_DIR", Path(directory)):
                manifest = load_manifest("automatic1111")
        self.assertEqual(manifest.python_packages[0]["url"], "https://files.pythonhosted.org/packages/20/12/38679034af332785aac8774540895e234f4d07f7545804097de4b666afd8/packaging-25.0-py3-none-any.whl#sha256=29572ef2b1f17581046b3a2227d5c611fb25ec70ca1ba8554b24b0e69331a484")
        self.assertEqual(manifest.python_packages[1]["url"], "https://github.com/openai/CLIP/archive/d05afc436d78f1c48dc0dbf8e5980a9d471f35f6.zip")

    def test_loader_preserves_a_valid_existing_environment_from_install_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package_dir = root / "package"
            package_dir.mkdir()
            record_dir = root / "records"
            record_dir.mkdir()
            legacy_environment = root / "legacy-runtime"
            (legacy_environment / "conda-meta").mkdir(parents=True)
            metadata_path = legacy_environment / "sunshinecloud-runtime.json"
            metadata_path.write_text(json.dumps({
                "schema_version": 1,
                "application_id": "automatic1111",
                "environment_manager": "micromamba",
                "package_manager": "uv",
                "environment_path": str(legacy_environment),
                "python_version": "3.10.14",
                "dependency_input": None,
                "packages": [],
                "conda_packages": [{"name": "python", "version": "3.10.14"}],
            }), encoding="utf-8")
            (package_dir / "automatic1111.json").write_text(
                json.dumps(self.document), encoding="utf-8"
            )
            (record_dir / "automatic1111.json").write_text(json.dumps({
                "application": "automatic1111",
                "application_path": "/app/stable-diffusion-webui",
                "data_path": "/var/lib/sunshinecloud/automatic1111",
                "environment_path": str(legacy_environment),
            }), encoding="utf-8")
            original_stat = Path.stat

            def stat_with_root_owned_metadata(path, *args, **kwargs):
                result = original_stat(path, *args, **kwargs)
                if path == metadata_path:
                    from types import SimpleNamespace
                    return SimpleNamespace(
                        st_uid=0,
                        st_mode=(result.st_mode & ~0o777) | 0o640,
                    )
                return result

            with (
                patch("sunshinecloud.manifest.PACKAGE_MANIFEST_DIR", package_dir),
                patch("sunshinecloud.manifest.SYSTEM_MANIFEST_DIR", root / "missing-system"),
                patch("sunshinecloud.manifest.INSTALL_RECORD_DIR", record_dir),
                patch.object(Path, "stat", autospec=True, side_effect=stat_with_root_owned_metadata),
            ):
                manifest = load_manifest("automatic1111")
            self.assertEqual(manifest.environment_path, str(legacy_environment))

    def test_manifest_list_is_deterministic(self):
        manifests = list_manifests()
        self.assertEqual([item.id for item in manifests], ["automatic1111", "comfyui", "forge"])

    def test_manifest_rejects_root_service_user(self):
        document = copy.deepcopy(self.document)
        document["service"]["user"] = "root"
        with self.assertRaisesRegex(ValueError, "non-root"):
            Manifest.from_dict(document)

    def test_manifest_allows_all_interface_service_binding(self):
        document = copy.deepcopy(self.document)
        document["service"]["host"] = "0.0.0.0"
        manifest = Manifest.from_dict(document)
        self.assertEqual(manifest.host, "0.0.0.0")
        self.assertIn("--listen", manifest.launch_command)

    def test_manifest_rejects_arbitrary_service_bind_address(self):
        document = copy.deepcopy(self.document)
        document["service"]["host"] = "192.168.1.10"
        with self.assertRaisesRegex(ValueError, "0.0.0.0"):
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

    def test_new_application_paths_follow_v1_directory_policy(self):
        for app_id, source_path in (
            ("forge", "/app/stable-diffusion-webui-forge"),
            ("comfyui", "/app/stable-diffusion-comfyui"),
        ):
            with self.subTest(application=app_id):
                document = copy.deepcopy(self.document)
                document["id"] = app_id
                document["paths"]["application"] = source_path
                document["paths"]["environment"] = f"/opt/sunshinecloud/envs/{app_id}"
                document["paths"]["data"] = f"/var/lib/sunshinecloud/{app_id}"
                manifest = Manifest.from_dict(document)
                self.assertEqual(manifest.application_path, source_path)
                self.assertEqual(
                    manifest.environment_path,
                    f"/opt/sunshinecloud/envs/{app_id}",
                )

    def test_manifest_rejects_unsafe_data_path(self):
        document = copy.deepcopy(self.document)
        document["paths"]["data"] = "/var/lib/sunshinecloud/automatic1111/../other"
        with self.assertRaisesRegex(ValueError, "normalized absolute"):
            Manifest.from_dict(document)

    def test_manifest_rejects_invalid_dependency_git_url_and_commit(self):
        document = copy.deepcopy(self.document)
        document["runtime"]["dependencies"]["repositories"][0]["url"] = (
            "https://user:password@example.com/repo.git"
        )
        with self.assertRaisesRegex(ValueError, "HTTPS URL"):
            Manifest.from_dict(document)

        document = copy.deepcopy(self.document)
        document["runtime"]["dependencies"]["repositories"][0]["commit"] = "main"
        with self.assertRaisesRegex(ValueError, "40-character lowercase git SHA"):
            Manifest.from_dict(document)

    def test_manifest_rejects_duplicate_dependency_repository_names(self):
        document = copy.deepcopy(self.document)
        duplicate = copy.deepcopy(document["runtime"]["dependencies"]["repositories"][0])
        document["runtime"]["dependencies"]["repositories"].append(duplicate)
        with self.assertRaisesRegex(ValueError, "duplicate dependency repository name"):
            Manifest.from_dict(document)

    def test_manifest_requires_exact_build_dependency_constraints(self):
        document = copy.deepcopy(self.document)
        document["runtime"]["dependencies"]["python_packages"][0][
            "build_constraints"
        ] = ["setuptools>=80"]
        with self.assertRaisesRegex(ValueError, "exact package==version pins"):
            Manifest.from_dict(document)

    def test_external_manifest_overrides_package_manifest_for_load_and_list(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packaged = root / "package"
            external = root / "etc"
            packaged.mkdir()
            external.mkdir()
            (packaged / "automatic1111.json").write_text(
                json.dumps(self.document), encoding="utf-8"
            )
            override = copy.deepcopy(self.document)
            override["name"] = "External A1111"
            (external / "automatic1111.json").write_text(
                json.dumps(override), encoding="utf-8"
            )
            with patch("sunshinecloud.manifest.PACKAGE_MANIFEST_DIR", packaged), \
                    patch("sunshinecloud.manifest.SYSTEM_MANIFEST_DIR", external):
                self.assertEqual(load_manifest("automatic1111").name, "External A1111")
                self.assertEqual(list_manifests()[0].name, "External A1111")

    def test_invalid_external_manifest_fails_instead_of_falling_back(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packaged = root / "package"
            external = root / "etc"
            packaged.mkdir()
            external.mkdir()
            (packaged / "automatic1111.json").write_text(
                json.dumps(self.document), encoding="utf-8"
            )
            (external / "automatic1111.json").write_text("{invalid", encoding="utf-8")
            with patch("sunshinecloud.manifest.PACKAGE_MANIFEST_DIR", packaged), \
                    patch("sunshinecloud.manifest.SYSTEM_MANIFEST_DIR", external):
                with self.assertRaisesRegex(ValueError, "invalid manifest"):
                    load_manifest("automatic1111")
                with self.assertRaisesRegex(ValueError, "invalid manifest"):
                    list_manifests()

    def test_manifest_listing_discovers_distinct_external_application(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packaged = root / "package"
            external = root / "etc"
            packaged.mkdir()
            external.mkdir()
            (packaged / "automatic1111.json").write_text(
                json.dumps(self.document), encoding="utf-8"
            )
            other = copy.deepcopy(self.document)
            other["id"] = "forge"
            other["paths"]["application"] = "/app/stable-diffusion-webui-forge"
            other["paths"]["environment"] = "/opt/sunshinecloud/envs/forge"
            other["paths"]["data"] = "/var/lib/sunshinecloud/forge"
            other["name"] = "Stable Diffusion WebUI Forge"
            (external / "forge.json").write_text(json.dumps(other), encoding="utf-8")
            with patch("sunshinecloud.manifest.PACKAGE_MANIFEST_DIR", packaged), \
                    patch("sunshinecloud.manifest.SYSTEM_MANIFEST_DIR", external):
                self.assertEqual(
                    [item.id for item in list_manifests()],
                    ["automatic1111", "forge"],
                )


if __name__ == "__main__":
    unittest.main()
