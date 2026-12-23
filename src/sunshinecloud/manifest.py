import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .errors import UnsupportedApplicationError


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    version: str
    repository: str
    commit: str
    application_path: str
    environment_path: str
    data_path: str
    python: str
    compute_backends: tuple[str, ...]
    supervisor_program: str
    host: str
    port: int
    proxy_path: str
    user: str
    launch_args: tuple[str, ...]

    @classmethod
    def from_dict(cls, value: dict) -> "Manifest":
        required = ("id", "name", "version")
        missing = [key for key in required if not value.get(key)]
        if missing:
            raise ValueError("manifest missing required fields: " + ", ".join(missing))
        source = value["source"]
        paths = value["paths"]
        runtime = value["runtime"]
        service = value["service"]
        proxy = value["proxy"]
        return cls(
            id=value["id"],
            name=value["name"],
            version=str(value["version"]),
            repository=source["repository"],
            commit=source["commit"],
            application_path=paths["application"],
            environment_path=paths["environment"],
            data_path=paths["data"],
            python=str(runtime["python"]),
            compute_backends=tuple(runtime["compute_backends"]),
            supervisor_program=service["supervisor_program"],
            host=service["host"],
            port=int(service["port"]),
            proxy_path=proxy["path_prefix"],
            user=service["user"],
            launch_args=tuple(value.get("launch_args", [])),
        )


def manifest_dirs(extra_dirs: Iterable[Path] | None = None) -> tuple[Path, ...]:
    package_dir = Path(__file__).resolve().parent / "manifests"
    dirs = [package_dir, Path("/etc/sunshinecloud/apps")]
    if extra_dirs:
        dirs.extend(extra_dirs)
    return tuple(dict.fromkeys(dirs))


def load_manifest(application_id: str, extra_dirs: Iterable[Path] | None = None) -> Manifest:
    for directory in manifest_dirs(extra_dirs):
        path = directory / f"{application_id}.json"
        if path.is_file():
            try:
                return Manifest.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"invalid manifest {path}: {exc}") from exc
    raise UnsupportedApplicationError(f"unknown or unregistered application: {application_id}")


def list_manifests(extra_dirs: Iterable[Path] | None = None) -> list[Manifest]:
    result: dict[str, Manifest] = {}
    for directory in manifest_dirs(extra_dirs):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.json")):
            try:
                manifest = Manifest.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                continue
            result.setdefault(manifest.id, manifest)
    return [result[key] for key in sorted(result)]
