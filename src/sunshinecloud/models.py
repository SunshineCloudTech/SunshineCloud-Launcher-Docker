"""Shared, verified model preloading for application installation.

This initial implementation manages the manifest-declared bootstrap checkpoint.
The broader provider/catalog/task API remains tracked by F04.
"""

from __future__ import annotations

import fcntl
import grp
import json
import os
import pwd
import shutil
import stat
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

from .errors import ConfigurationError, OperationError, PermissionDeniedError
from .manifest import Manifest, ModelSpec
from .permissions import assert_no_symlink_components
from .runtime import run, sha256

MODEL_STORE_ROOT = Path("/var/lib/sunshinecloud/models")
MODEL_REGISTRY = MODEL_STORE_ROOT / "registry.json"
MODEL_LOCK = MODEL_STORE_ROOT / ".model-manager.lock"
INSTALL_RECORD_ROOT = Path("/var/lib/sunshinecloud/apps")


def _require_root() -> None:
    if os.geteuid() != 0:
        raise PermissionDeniedError(
            "model preload changes shared model storage; run the install command as an administrator"
        )


def _safe_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise OperationError(f"refusing unsafe model metadata file: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OperationError(f"cannot read model metadata file {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise OperationError(f"model metadata file must contain a JSON object: {path}")
    return value


def _write_json_atomic(path: Path, value: dict[str, Any], *, mode: int, uid: int = 0, gid: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    assert_no_symlink_components(path.parent)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chown(temporary, uid, gid)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)


def _model_lock():
    assert_no_symlink_components(MODEL_STORE_ROOT)
    MODEL_STORE_ROOT.mkdir(parents=True, exist_ok=True)
    os.chown(MODEL_STORE_ROOT, 0, 0)
    os.chmod(MODEL_STORE_ROOT, 0o755)
    if MODEL_LOCK.is_symlink():
        raise OperationError(f"refusing symlink model lock: {MODEL_LOCK}")
    descriptor = os.open(MODEL_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    os.fchown(descriptor, 0, 0)
    os.fchmod(descriptor, 0o600)
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    return descriptor


def _shared_model_path(spec: ModelSpec) -> Path:
    return MODEL_STORE_ROOT / spec.storage_subdirectory / spec.filename


def _file_metadata(path: Path) -> dict[str, int]:
    metadata = path.stat()
    return {
        "size_bytes": metadata.st_size,
        "mtime_ns": metadata.st_mtime_ns,
        "inode": metadata.st_ino,
        "device": metadata.st_dev,
        "mode": stat.S_IMODE(metadata.st_mode),
        "uid": metadata.st_uid,
        "gid": metadata.st_gid,
    }


def _ensure_shared_model(spec: ModelSpec) -> Path:
    store_directory = MODEL_STORE_ROOT / spec.storage_subdirectory
    assert_no_symlink_components(store_directory)
    store_directory.mkdir(parents=True, exist_ok=True)
    os.chown(store_directory, 0, 0)
    os.chmod(store_directory, 0o755)
    store_path = store_directory / spec.filename

    if store_path.is_symlink():
        raise OperationError(f"refusing symlink in shared model store: {store_path}")
    if store_path.exists():
        if not store_path.is_file() or sha256(store_path) != spec.sha256:
            raise OperationError(
                f"existing shared model does not match the manifest SHA-256: {store_path}"
            )
        os.chown(store_path, 0, 0)
        os.chmod(store_path, 0o644)
        return store_path

    staging = Path(tempfile.mkdtemp(prefix=f".{spec.id}.staging-", dir=store_directory))
    try:
        staged_file = staging / spec.filename
        run(
            [
                "aria2c",
                "--checksum=sha-256=" + spec.sha256,
                "--max-tries=5",
                "--retry-wait=5",
                "--timeout=60",
                "--connect-timeout=30",
                "--split=8",
                "--min-split-size=1M",
                "--allow-overwrite=true",
                "--auto-file-renaming=false",
                "--dir",
                str(staging),
                "--out",
                spec.filename,
                spec.download_url,
            ],
            timeout=7200,
        )
        if not staged_file.is_file():
            raise OperationError(f"model downloader did not create the expected file: {staged_file}")
        actual = sha256(staged_file)
        if actual != spec.sha256:
            raise OperationError(
                f"model SHA-256 mismatch for {spec.id}: expected {spec.sha256}, got {actual}"
            )
        os.chown(staged_file, 0, 0)
        os.chmod(staged_file, 0o644)
        os.replace(staged_file, store_path)
        directory_fd = os.open(store_directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        return store_path
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _target_path(manifest: Manifest, spec: ModelSpec) -> tuple[Path, Path]:
    data_root = Path(manifest.data_path)
    assert_no_symlink_components(data_root)
    try:
        account = pwd.getpwnam(manifest.user)
        group = grp.getgrnam(manifest.user)
    except KeyError as exc:
        raise OperationError(f"application service identity is missing: {manifest.user}") from exc

    # Every directory component under the app data root must remain writable
    # by the service account; creating only the leaf would leave "models/"
    # root-owned and break normal application model management.
    data_root.mkdir(parents=True, exist_ok=True)
    os.chown(data_root, account.pw_uid, group.gr_gid)
    os.chmod(data_root, 0o750)
    current = data_root
    for component in PurePosixPath(spec.target_directory).parts:
        current = current / component
        assert_no_symlink_components(current)
        current.mkdir(exist_ok=True)
        os.chown(current, account.pw_uid, group.gr_gid)
        os.chmod(current, 0o750)
    return current, current / spec.filename


def _ensure_target_link(target_path: Path, store_path: Path, spec: ModelSpec) -> None:
    if target_path.is_symlink():
        try:
            resolved = target_path.resolve(strict=True)
        except OSError as exc:
            raise OperationError(f"preloaded model link is broken: {target_path}") from exc
        if resolved != store_path.resolve(strict=True) or sha256(resolved) != spec.sha256:
            raise OperationError(f"preloaded model path points outside the approved shared model: {target_path}")
        return
    if target_path.exists():
        if not target_path.is_file() or sha256(target_path) != spec.sha256:
            raise OperationError(
                f"existing application model does not match the selected preset; refusing overwrite: {target_path}"
            )
        # Replace only a byte-for-byte verified copy with a link to the
        # root-owned shared object; never overwrite an unknown/user model.
        target_path.unlink()
    target_path.symlink_to(store_path)


def _update_registry(manifest: Manifest, spec: ModelSpec, store_path: Path) -> None:
    if MODEL_REGISTRY.is_symlink():
        raise OperationError(f"refusing symlink model registry: {MODEL_REGISTRY}")
    if MODEL_REGISTRY.exists():
        registry = _safe_json(MODEL_REGISTRY)
    else:
        registry = {"schema_version": 1, "models": {}}
    if registry.get("schema_version") != 1 or not isinstance(registry.get("models"), dict):
        raise OperationError(f"unsupported shared model registry format: {MODEL_REGISTRY}")
    models = registry["models"]
    current = models.get(spec.id, {})
    if not isinstance(current, dict):
        raise OperationError(f"invalid shared model registry entry for {spec.id}")
    if current and current.get("sha256") != spec.sha256:
        raise OperationError(f"shared model registry has a conflicting hash for {spec.id}")
    references_value = current.get("references", [])
    if not isinstance(references_value, list) or any(not isinstance(item, str) for item in references_value):
        raise OperationError(f"invalid model references for {spec.id}")
    references = set(references_value)
    references.add(manifest.id)
    models[spec.id] = {
        "filename": spec.filename,
        "sha256": spec.sha256,
        "source_url": spec.download_url,
        "model_page_url": spec.model_page_url,
        "license_id": spec.license_id,
        "license_url": spec.license_url,
        "model_type": spec.model_type,
        "format": spec.file_format,
        "storage_path": str(store_path),
        "file_metadata": _file_metadata(store_path),
        "references": sorted(references),
    }
    _write_json_atomic(MODEL_REGISTRY, registry, mode=0o644)


def _update_install_record(manifest: Manifest, spec: ModelSpec, target_path: Path, store_path: Path) -> None:
    record_path = INSTALL_RECORD_ROOT / f"{manifest.id}.json"
    if record_path.is_symlink():
        raise OperationError(f"refusing symlink installation record: {record_path}")
    if not record_path.exists():
        return
    record = _safe_json(record_path)
    record["model_state"] = "ready"
    record["preloaded_model"] = {
        "id": spec.id,
        "filename": spec.filename,
        "sha256": spec.sha256,
        "source_url": spec.download_url,
        "model_page_url": spec.model_page_url,
        "license_id": spec.license_id,
        "license_url": spec.license_url,
        "storage_path": str(store_path),
        "target_path": str(target_path),
        "state": "ready",
        "file_metadata": _file_metadata(store_path),
    }
    try:
        metadata = record_path.stat()
        mode = metadata.st_mode & 0o777
        uid, gid = metadata.st_uid, metadata.st_gid
    except OSError:
        mode, uid, gid = 0o640, 0, 0
    _write_json_atomic(record_path, record, mode=mode or 0o640, uid=uid, gid=gid)


def ensure_preloaded_model(manifest: Manifest, model_id: str | None = None) -> dict[str, str]:
    """Download/verify the manifest-selected model and expose it to this application."""
    _require_root()
    selected = model_id or manifest.default_model
    spec = manifest.models.get(selected)
    if spec is None:
        raise ConfigurationError(
            f"unsupported model preset {selected!r} for {manifest.id}; choose from {', '.join(sorted(manifest.models))}"
        )

    descriptor = _model_lock()
    try:
        store_path = _ensure_shared_model(spec)
        _, target_path = _target_path(manifest, spec)
        _ensure_target_link(target_path, store_path, spec)
        _update_registry(manifest, spec, store_path)
        _update_install_record(manifest, spec, target_path, store_path)
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)

    return {
        "id": spec.id,
        "filename": spec.filename,
        "sha256": spec.sha256,
        "source_url": spec.download_url,
        "model_page_url": spec.model_page_url,
        "license_id": spec.license_id,
        "license_url": spec.license_url,
        "storage_path": str(store_path),
        "target_path": str(target_path),
        "state": "ready",
    }


def verify_preloaded_model(manifest: Manifest, model_id: str | None = None) -> dict[str, str | int]:
    """Fast read-only preflight; install-time SHA verification is backed by immutable store metadata."""
    record_path = INSTALL_RECORD_ROOT / f"{manifest.id}.json"
    if record_path.is_symlink() or not record_path.is_file():
        raise OperationError(
            f"preloaded model record is missing or unsafe for {manifest.id}; rerun the administrator install command"
        )
    record = _safe_json(record_path)
    preload = record.get("preloaded_model")
    if record.get("model_state") != "ready" or not isinstance(preload, dict) or preload.get("state") != "ready":
        raise OperationError(
            f"preloaded model metadata is missing for {manifest.id}; rerun the administrator install command"
        )

    selected = model_id or preload.get("id") or manifest.default_model
    spec = manifest.models.get(selected)
    if spec is None:
        raise ConfigurationError(
            f"unsupported model preset {selected!r} for {manifest.id}; choose from {', '.join(sorted(manifest.models))}"
        )
    if preload.get("id") != spec.id or preload.get("sha256") != spec.sha256:
        raise OperationError(
            f"installed model metadata does not match preset {spec.id}; rerun the administrator install command"
        )

    store_path = _shared_model_path(spec)
    _, target_path = _target_path_readonly(manifest, spec)
    if store_path.is_symlink() or not store_path.is_file():
        raise OperationError(f"preloaded model {selected} is missing or unsafe; rerun install")
    actual_metadata = _file_metadata(store_path)
    expected_metadata = preload.get("file_metadata")
    if not isinstance(expected_metadata, dict):
        raise OperationError(f"preloaded model integrity metadata is missing for {selected}; rerun install")
    for key in ("size_bytes", "mtime_ns", "inode", "device", "mode", "uid", "gid"):
        if actual_metadata.get(key) != expected_metadata.get(key):
            raise OperationError(
                f"preloaded model file metadata changed ({key}); rerun the administrator install command"
            )
    if actual_metadata["uid"] != 0 or actual_metadata["gid"] != 0 or actual_metadata["mode"] != 0o644:
        raise OperationError(f"shared model file permissions are unsafe: {store_path}")

    if not target_path.is_symlink():
        raise OperationError(f"application model path is not the managed shared-model link: {target_path}")
    try:
        resolved = target_path.resolve(strict=True)
    except OSError as exc:
        raise OperationError(f"preloaded model link is broken: {target_path}") from exc
    if resolved != store_path.resolve(strict=True):
        raise OperationError(f"preloaded model link points outside the shared model store: {target_path}")
    target_metadata = _file_metadata(target_path)
    if (
        target_metadata["inode"] != actual_metadata["inode"]
        or target_metadata["device"] != actual_metadata["device"]
    ):
        raise OperationError(f"application model link does not reference the verified shared file: {target_path}")

    return {
        "id": spec.id,
        "filename": spec.filename,
        "sha256": spec.sha256,
        "storage_path": str(store_path),
        "target_path": str(target_path),
        "state": "ready",
        **actual_metadata,
    }

def _target_path_readonly(manifest: Manifest, spec: ModelSpec) -> tuple[Path, Path]:
    data_root = Path(manifest.data_path)
    assert_no_symlink_components(data_root)
    target_directory = data_root / spec.target_directory
    assert_no_symlink_components(target_directory)
    return target_directory, target_directory / spec.filename


def release_model_reference(manifest: Manifest) -> None:
    """Remove an app reference after explicit data purge; never delete shared model bytes."""
    _require_root()
    descriptor = _model_lock()
    try:
        if MODEL_REGISTRY.is_symlink():
            raise OperationError(f"refusing symlink model registry: {MODEL_REGISTRY}")
        if not MODEL_REGISTRY.exists():
            return
        registry = _safe_json(MODEL_REGISTRY)
        models = registry.get("models")
        if registry.get("schema_version") != 1 or not isinstance(models, dict):
            raise OperationError(f"unsupported shared model registry format: {MODEL_REGISTRY}")
        for model in models.values():
            if not isinstance(model, dict):
                raise OperationError("invalid shared model registry entry")
            references = model.get("references", [])
            if not isinstance(references, list) or any(not isinstance(item, str) for item in references):
                raise OperationError("invalid shared model reference list")
            model["references"] = sorted(
                app for app in references if app != manifest.id
            )
        _write_json_atomic(MODEL_REGISTRY, registry, mode=0o644)
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
