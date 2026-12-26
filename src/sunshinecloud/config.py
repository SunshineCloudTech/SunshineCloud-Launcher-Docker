"""Strict, versioned Platform Core configuration."""
from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigurationError


CONFIG_PATH = Path("/etc/sunshinecloud/platform.json")
_SCHEMA_VERSION = 1
_APP_ID = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


@dataclass(frozen=True)
class ApplicationSettings:
    enabled: bool = True
    compute_backend: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "compute_backend": self.compute_backend}


@dataclass(frozen=True)
class PlatformConfig:
    schema_version: int = _SCHEMA_VERSION
    log_level: str = "INFO"
    applications: dict[str, ApplicationSettings] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "platform": {"log_level": self.log_level},
            "applications": {
                key: value.to_dict() for key, value in sorted(self.applications.items())
            },
        }


def config_from_dict(document: object) -> PlatformConfig:
    if not isinstance(document, dict):
        raise ConfigurationError("platform configuration must be a JSON object")
    if "schema_version" not in document:
        raise ConfigurationError("platform configuration missing required field: schema_version")
    version = document["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != _SCHEMA_VERSION:
        raise ConfigurationError(f"unsupported platform configuration schema_version: {version!r}")
    unknown = set(document) - {"schema_version", "platform", "applications"}
    if unknown:
        raise ConfigurationError(f"unknown platform configuration fields: {sorted(unknown)}")

    platform = document.get("platform", {})
    if not isinstance(platform, dict) or set(platform) - {"log_level"}:
        raise ConfigurationError("platform must contain only the optional log_level setting")
    log_level = platform.get("log_level", "INFO")
    if not isinstance(log_level, str) or log_level not in _LOG_LEVELS:
        raise ConfigurationError(f"platform.log_level must be one of {sorted(_LOG_LEVELS)}")

    raw_apps = document.get("applications", {})
    if not isinstance(raw_apps, dict):
        raise ConfigurationError("applications must be an object")
    applications: dict[str, ApplicationSettings] = {}
    for app_id, raw in raw_apps.items():
        if not isinstance(app_id, str) or not _APP_ID.fullmatch(app_id):
            raise ConfigurationError(f"invalid application identifier in configuration: {app_id!r}")
        if not isinstance(raw, dict) or set(raw) - {"enabled", "compute_backend"}:
            raise ConfigurationError(f"applications.{app_id} contains unsupported settings")
        enabled = raw.get("enabled", True)
        backend = raw.get("compute_backend")
        if not isinstance(enabled, bool):
            raise ConfigurationError(f"applications.{app_id}.enabled must be boolean")
        if backend is not None and (
            not isinstance(backend, str)
            or not re.fullmatch(r"[a-z][a-z0-9.-]{0,31}", backend)
        ):
            raise ConfigurationError(
                f"applications.{app_id}.compute_backend must be a valid backend identifier or null"
            )
        applications[app_id] = ApplicationSettings(enabled, backend)
    return PlatformConfig(_SCHEMA_VERSION, log_level, applications)


def load_config(path: Path = CONFIG_PATH) -> PlatformConfig:
    path = Path(path)
    if path.is_symlink():
        raise ConfigurationError(f"refusing symbolic-link platform configuration: {path}")
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return PlatformConfig()
    except OSError as exc:
        raise ConfigurationError(f"could not read platform configuration {path}: {exc}") from exc
    try:
        document = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ConfigurationError(f"invalid JSON in platform configuration {path}: {exc}") from exc
    return config_from_dict(document)


def write_config(config: PlatformConfig, path: Path = CONFIG_PATH) -> Path:
    if not isinstance(config, PlatformConfig):
        raise TypeError("config must be a PlatformConfig instance")
    # Re-validate the serialized form so manually constructed instances cannot
    # bypass schema/type constraints.
    normalized = config_from_dict(config.to_dict())
    path = Path(path)
    parent = path.parent
    if path.is_symlink():
        raise ConfigurationError(f"refusing to replace symbolic-link platform configuration: {path}")
    current = Path(parent.anchor)
    for component in parent.parts[1:]:
        current = current / component
        if current.is_symlink():
            raise ConfigurationError(f"refusing configuration path with symbolic-link component: {current}")
    try:
        parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(normalized.to_dict(), stream, indent=2, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o640)
            os.replace(temporary, path)
            directory_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            temporary.unlink(missing_ok=True)
    except OSError as exc:
        raise ConfigurationError(f"could not atomically write platform configuration {path}: {exc}") from exc
    return path
