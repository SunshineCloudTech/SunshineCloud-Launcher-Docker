import json
import os
import re
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Iterable
from urllib.parse import urlsplit

from .errors import UnsupportedApplicationError


_APP_ID = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
SUPPORTED_COMPUTE_BACKENDS = ("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0")
_VERSION = re.compile(r"^\d+\.\d+(?:\.\d+)?$")
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
_ALLOWED_PLACEHOLDERS = {"application", "environment", "data"}
PACKAGE_MANIFEST_DIR = Path(__file__).resolve().parent / "manifests"
SYSTEM_MANIFEST_DIR = Path("/etc/sunshinecloud/apps")
INSTALL_RECORD_DIR = Path("/var/lib/sunshinecloud/apps")


def _normalize_git_repository_url(value: str) -> str:
    remote = value.strip()
    if remote.startswith("git@github.com:"):
        remote = "https://github.com/" + remote.split(":", 1)[1]
    elif remote.startswith("ssh://git@github.com/"):
        remote = "https://github.com/" + remote.removeprefix("ssh://git@github.com/")
    parsed = urlsplit(remote)
    if parsed.scheme != "https" or parsed.netloc.lower() != "github.com":
        raise ValueError("legacy A1111 Git remote must be the official HTTPS/SSH GitHub repository")
    path = parsed.path.strip("/").removesuffix(".git").lower()
    return f"github.com/{path}"


def _resolve_automatic1111_application_path(
    application_path: str,
    *,
    expected_repository: str = "https://github.com/AUTOMATIC1111/stable-diffusion-webui.git",
    fresh_path: Path = Path("/app/stable-diffusion-webui"),
    legacy_path: Path = Path("/apps/automatic1111"),
) -> str:
    """Use the new A1111 path for fresh installs and preserve a valid legacy checkout in place."""
    declared = Path(application_path)
    if declared not in (fresh_path, legacy_path):
        raise ValueError(
            "AUTOMATIC1111 application path must be /app/stable-diffusion-webui "
            "or the existing legacy /apps/automatic1111 path"
        )

    fresh_exists = fresh_path.exists() or fresh_path.is_symlink()
    legacy_exists = legacy_path.exists() or legacy_path.is_symlink()
    if fresh_exists and legacy_exists:
        raise ValueError(
            "both /app/stable-diffusion-webui and /apps/automatic1111 exist; "
            "refusing to guess which source tree to use"
        )

    if declared == legacy_path and not legacy_exists:
        raise ValueError(
            "legacy manifest points to /apps/automatic1111, but that path is missing; "
            "an explicit path migration is required"
        )

    if legacy_exists:
        git_metadata = legacy_path / ".git"
        if (
            legacy_path.is_symlink()
            or not legacy_path.is_dir()
            or git_metadata.is_symlink()
            or not git_metadata.is_dir()
        ):
            raise ValueError(
                "legacy /apps/automatic1111 exists but is not a safe managed Git checkout; "
                "refusing to replace or move it"
            )
        try:
            root = subprocess.run(
                ["git", "-C", str(legacy_path), "rev-parse", "--show-toplevel"],
                check=False, capture_output=True, text=True, timeout=10,
            )
            head = subprocess.run(
                ["git", "-C", str(legacy_path), "rev-parse", "HEAD"],
                check=False, capture_output=True, text=True, timeout=10,
            )
            remote = subprocess.run(
                ["git", "-C", str(legacy_path), "remote", "get-url", "origin"],
                check=False, capture_output=True, text=True, timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(
                "cannot validate legacy /apps/automatic1111 Git checkout; "
                "refusing to replace or move it"
            ) from exc
        expected_root = str(legacy_path.resolve())
        if (
            root.returncode != 0
            or Path(root.stdout.strip()).resolve() != Path(expected_root)
            or head.returncode != 0
            or not _SHA.fullmatch(head.stdout.strip())
            or remote.returncode != 0
            or _normalize_git_repository_url(remote.stdout) != _normalize_git_repository_url(expected_repository)
        ):
            raise ValueError(
                "legacy /apps/automatic1111 is not a valid checkout of the manifest's official "
                "AUTOMATIC1111 repository; refusing to replace or move it"
            )
        return str(legacy_path)

    return str(fresh_path)


@dataclass(frozen=True)
class TorchSpec:
    torch: str
    torchvision: str
    torchaudio: str
    index_url: str
    cuda: str | None
    python_abi: str
    minimum_driver: str | None
    recommended_driver: str | None
    minimum_compute_capability: str | None
    verification: str
    note: str


@dataclass(frozen=True)
class ModelSpec:
    id: str
    filename: str
    download_url: str
    sha256: str
    model_page_url: str
    license_id: str
    license_url: str
    model_type: str
    file_format: str
    storage_subdirectory: str
    target_directory: str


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
    environment_manager: str
    package_manager: str
    compute_backends: tuple[str, ...]
    pytorch: dict[str, TorchSpec]
    multi_gpu_policy: str
    system_packages: tuple[tuple[str, ...], ...]
    requirements: tuple[str, ...]
    python_packages: tuple[dict, ...]
    python_requirements: tuple[str, ...]
    default_model: str
    models: dict[str, ModelSpec]
    repositories: tuple[dict, ...]
    supervisor_program: str
    host: str
    port: int
    user: str
    launch_command: tuple[str, ...]
    launch_environment: tuple[tuple[str, str], ...]
    healthcheck_type: str
    healthcheck_path: str
    healthcheck_statuses: tuple[int, ...]
    schema_version: int

    @classmethod
    def from_dict(cls, value: dict) -> "Manifest":
        if not isinstance(value, dict):
            raise ValueError("manifest must be a JSON object")
        for key in ("schema_version", "id", "name", "version", "source", "paths", "runtime",
                    "models", "service", "launch", "healthcheck"):
            if key not in value:
                raise ValueError(f"manifest missing required field: {key}")

        schema_version = value["schema_version"]
        if (not isinstance(schema_version, int) or isinstance(schema_version, bool)
                or schema_version != 1):
            raise ValueError(f"unsupported manifest schema_version: {schema_version!r}")

        app_id = value["id"]
        if not isinstance(app_id, str) or not _APP_ID.fullmatch(app_id):
            raise ValueError("manifest id must be a lowercase application identifier")
        if not isinstance(value["name"], str) or not value["name"].strip():
            raise ValueError("manifest name must be a non-empty string")
        if not isinstance(value["version"], (str, int, float)):
            raise ValueError("manifest version must be a string or number")

        source = _mapping(value["source"], "source")
        repository = _https_url(source.get("repository"), "source.repository")
        commit = source.get("commit")
        if not isinstance(commit, str) or not _SHA.fullmatch(commit):
            raise ValueError("source.commit must be a 40-character lowercase git SHA")

        paths = _mapping(value["paths"], "paths")
        application_path = _absolute_path(paths.get("application"), "paths.application")
        environment_path = _absolute_path(paths.get("environment"), "paths.environment")
        data_path = _absolute_path(paths.get("data"), "paths.data")
        expected_application_paths = {
            "automatic1111": "/app/stable-diffusion-webui",
            "forge": "/app/stable-diffusion-webui-forge",
            "comfyui": "/app/stable-diffusion-comfyui",
        }
        expected_application_path = expected_application_paths.get(
            app_id, f"/apps/{app_id}"
        )
        if app_id == "automatic1111":
            application_path = _resolve_automatic1111_application_path(
                application_path,
                expected_repository=repository,
            )
        elif application_path != expected_application_path:
            raise ValueError(
                f"application path for {app_id} must be {expected_application_path}"
            )
        expected_environment_path = f"/opt/sunshinecloud/envs/{app_id}"
        if environment_path != expected_environment_path:
            raise ValueError(
                f"environment path for {app_id} must be {expected_environment_path}"
            )
        if data_path != f"/var/lib/sunshinecloud/{app_id}":
            raise ValueError(f"data path must be /var/lib/sunshinecloud/{app_id}")

        runtime = _mapping(value["runtime"], "runtime")
        python = runtime.get("python")
        if not isinstance(python, str) or not re.fullmatch(r"3\.\d+", python):
            raise ValueError("runtime.python must specify a Python minor version, such as 3.10")
        environment_manager = runtime.get("environment_manager")
        package_manager = runtime.get("package_manager")
        if environment_manager != "micromamba":
            raise ValueError("runtime.environment_manager must be micromamba")
        if package_manager != "uv":
            raise ValueError("runtime.package_manager must be uv")
        backends = runtime.get("compute_backends")
        pytorch_raw = _mapping(runtime.get("pytorch"), "runtime.pytorch")
        if (not isinstance(backends, list) or not backends
                or any(not isinstance(item, str) for item in backends)
                or len(set(backends)) != len(backends)):
            raise ValueError("runtime.compute_backends must be a non-empty list of unique backend IDs")
        if set(backends) != set(SUPPORTED_COMPUTE_BACKENDS):
            raise ValueError(
                "runtime.compute_backends must be exactly CPU, CUDA 12.6, CUDA 12.8, and CUDA 13.0"
            )
        if set(backends) != set(pytorch_raw):
            raise ValueError("runtime.pytorch must define exactly the declared compute backends")
        pytorch = {backend: _torch_spec(backend, spec, python) for backend, spec in pytorch_raw.items()}
        hardware = _mapping(runtime.get("hardware"), "runtime.hardware")
        multi_gpu_policy = hardware.get("multi_gpu_policy")
        if multi_gpu_policy != "all-visible-gpus":
            raise ValueError("runtime.hardware.multi_gpu_policy must be all-visible-gpus")

        dependencies = _mapping(runtime.get("dependencies", {}), "runtime.dependencies")
        requirements = dependencies.get("requirements", [])
        if (not isinstance(requirements, list) or
                any(not isinstance(item, str) or not item or "/" in item or ".." in item for item in requirements)):
            raise ValueError("runtime.dependencies.requirements must be a list of root-level filenames")
        system_packages = dependencies.get("system_packages", [])
        if (
            not isinstance(system_packages, list)
            or any(
                not isinstance(group, list)
                or not group
                or any(
                    not isinstance(package, str)
                    or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", package)
                    for package in group
                )
                for group in system_packages
            )
        ):
            raise ValueError(
                "runtime.dependencies.system_packages must be a list of non-empty package alternative lists"
            )
        python_packages = dependencies.get("python_packages", [])
        python_requirements = dependencies.get("python_requirements", [])
        if (
            not isinstance(python_requirements, list)
            or any(
                not isinstance(item, str)
                or not re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9.+!_-]*",
                    item,
                )
                or item.split("==", 1)[0].lower().replace("_", "-")
                in {"torch", "torchvision", "torchaudio"}
                for item in python_requirements
            )
        ):
            raise ValueError(
                "runtime.dependencies.python_requirements must contain exact non-PyTorch package pins"
            )
        model_config = _mapping(value["models"], "models")
        default_model = model_config.get("default")
        models_raw = _mapping(model_config.get("preload"), "models.preload")
        if not models_raw:
            raise ValueError("models.preload must contain at least one model")
        models = {
            model_id: _model_spec(model_id, spec)
            for model_id, spec in models_raw.items()
        }
        if not isinstance(default_model, str) or default_model not in models:
            raise ValueError("models.default must name a declared preload model")

        repositories = dependencies.get("repositories", [])
        if not isinstance(python_packages, list) or any(not isinstance(item, dict) for item in python_packages):
            raise ValueError("runtime.dependencies.python_packages must be a list of package objects")
        for package in python_packages:
            _https_url(package.get("url"), "runtime.dependencies.python_packages[].url", allow_sha256_fragment=True)
            if not isinstance(package.get("no_dependencies", False), bool):
                raise ValueError("python package no_dependencies must be boolean")
            build_constraints = package.get("build_constraints", [])
            if (
                not isinstance(build_constraints, list)
                or any(
                    not isinstance(constraint, str)
                    or not re.fullmatch(
                        r"[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9.+!_-]*",
                        constraint,
                    )
                    for constraint in build_constraints
                )
            ):
                raise ValueError(
                    "python package build_constraints must contain exact package==version pins"
                )
        if not isinstance(repositories, list) or any(not isinstance(item, dict) for item in repositories):
            raise ValueError("runtime.dependencies.repositories must be a list of repository objects")
        repository_names: set[str] = set()
        for item in repositories:
            _https_url(item.get("url"), "runtime.dependencies.repositories[].url")
            if not isinstance(item.get("name"), str) or not re.fullmatch(r"[a-zA-Z0-9._-]+", item["name"]):
                raise ValueError("repository name must be a safe directory name")
            if item["name"] in repository_names:
                raise ValueError(f"duplicate dependency repository name: {item['name']}")
            repository_names.add(item["name"])
            if not isinstance(item.get("commit"), str) or not _SHA.fullmatch(item["commit"]):
                raise ValueError("repository commit must be a 40-character lowercase git SHA")

        service = _mapping(value["service"], "service")
        program = service.get("supervisor_program")
        if not isinstance(program, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", program):
            raise ValueError("service.supervisor_program contains invalid characters")
        user = service.get("user")
        if not isinstance(user, str) or user == "root" or not re.fullmatch(r"[a-z_][a-z0-9_-]*[$]?", user):
            raise ValueError("service.user must be a non-root system user")
        host = service.get("host")
        if host not in {"127.0.0.1", "0.0.0.0"}:
            raise ValueError("service.host must be 127.0.0.1 or 0.0.0.0")
        port = service.get("port")
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise ValueError("service.port must be an integer in 1..65535")


        launch = _mapping(value["launch"], "launch")
        launch_command = launch.get("command")
        if (not isinstance(launch_command, list) or not launch_command
                or any(not isinstance(arg, str) or not arg for arg in launch_command)):
            raise ValueError("launch.command must be a non-empty argument list")
        for argument in launch_command:
            placeholders = _PLACEHOLDER.findall(argument)
            if any(item not in _ALLOWED_PLACEHOLDERS for item in placeholders):
                raise ValueError(f"unknown launch command placeholder in {argument!r}")
        launch_environment = _mapping(launch.get("environment", {}), "launch.environment")
        for name, setting in launch_environment.items():
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                raise ValueError(f"invalid launch environment variable name: {name!r}")
            if not isinstance(setting, str):
                raise ValueError(f"launch.environment.{name} must be a string")
            placeholders = _PLACEHOLDER.findall(setting)
            if any(item not in _ALLOWED_PLACEHOLDERS for item in placeholders):
                raise ValueError(f"unknown launch environment placeholder in {name}")

        healthcheck = _mapping(value["healthcheck"], "healthcheck")
        health_type = healthcheck.get("type")
        health_path = healthcheck.get("path")
        statuses = healthcheck.get("expected_status")
        if health_type != "http":
            raise ValueError("healthcheck.type must be http")
        if not isinstance(health_path, str) or not health_path.startswith("/"):
            raise ValueError("healthcheck.path must be an absolute URL path")
        if (not isinstance(statuses, list) or not statuses
                or any(not isinstance(code, int) or isinstance(code, bool) or not 200 <= code < 300
                       for code in statuses)):
            raise ValueError("healthcheck.expected_status must contain successful HTTP status codes")

        return cls(
            id=app_id,
            name=value["name"],
            version=str(value["version"]),
            repository=repository,
            commit=commit,
            application_path=application_path,
            environment_path=environment_path,
            data_path=data_path,
            python=python,
            environment_manager=environment_manager,
            package_manager=package_manager,
            compute_backends=tuple(backends),
            pytorch=pytorch,
            multi_gpu_policy=multi_gpu_policy,
            system_packages=tuple(tuple(group) for group in system_packages),
            requirements=tuple(requirements),
            python_packages=tuple(python_packages),
            python_requirements=tuple(python_requirements),
            default_model=default_model,
            models=models,
            repositories=tuple(repositories),
            supervisor_program=program,
            host=host,
            port=port,
            user=user,
            launch_command=tuple(launch_command),
            launch_environment=tuple(launch_environment.items()),
            healthcheck_type=health_type,
            healthcheck_path=health_path,
            healthcheck_statuses=tuple(statuses),
            schema_version=schema_version,
        )


def _mapping(value: object, field: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def _absolute_path(value: object, field: str) -> str:
    if not isinstance(value, str) or not PurePosixPath(value).is_absolute() or ".." in PurePosixPath(value).parts:
        raise ValueError(f"{field} must be a normalized absolute path")
    return value


def _https_url(
    value: object,
    field: str,
    *,
    allow_sha256_fragment: bool = False,
) -> str:
    if (not isinstance(value, str) or any(char.isspace() for char in value)):
        raise ValueError(f"{field} must be an HTTPS URL")
    try:
        parsed = urlsplit(value)
        valid_fragment = (
            not parsed.fragment
            or (
                allow_sha256_fragment
                and re.fullmatch(r"sha256=[0-9a-f]{64}", parsed.fragment) is not None
            )
        )
        valid = (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and valid_fragment
            and bool(parsed.path.strip("/"))
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{field} must be an HTTPS URL")
    return value


def _relative_directory(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValueError(f"{field} must be a safe relative POSIX directory")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError(f"{field} must be a safe relative POSIX directory")
    return value


def _model_spec(model_id: str, value: object) -> ModelSpec:
    if not isinstance(model_id, str) or not _APP_ID.fullmatch(model_id):
        raise ValueError("model ID must be a lowercase identifier")
    spec = _mapping(value, f"models.preload.{model_id}")
    required = (
        "filename", "download_url", "sha256", "model_page_url",
        "license_id", "license_url", "model_type", "format", "storage_subdirectory", "target_directory",
    )
    for key in required:
        if key not in spec:
            raise ValueError(f"models.preload.{model_id}.{key} is required")
    filename = spec["filename"]
    if (
        not isinstance(filename, str)
        or not filename
        or filename in (".", "..")
        or "/" in filename
        or "\\" in filename
    ):
        raise ValueError(f"models.preload.{model_id}.filename must be a safe filename")
    download_url = _https_url(
        spec["download_url"], f"models.preload.{model_id}.download_url"
    )
    model_page_url = _https_url(
        spec["model_page_url"], f"models.preload.{model_id}.model_page_url"
    )
    digest = spec["sha256"]
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise ValueError(f"models.preload.{model_id}.sha256 must be a 64-character lowercase SHA-256")
    license_id = spec["license_id"]
    if not isinstance(license_id, str) or not license_id.strip():
        raise ValueError(f"models.preload.{model_id}.license_id must be a non-empty string")
    license_url = _https_url(
        spec["license_url"], f"models.preload.{model_id}.license_url"
    )
    if spec["model_type"] != "checkpoint":
        raise ValueError(f"models.preload.{model_id}.model_type must be checkpoint")
    if spec["format"] != "safetensors":
        raise ValueError(f"models.preload.{model_id}.format must be safetensors")
    return ModelSpec(
        id=model_id,
        filename=filename,
        download_url=download_url,
        sha256=digest,
        model_page_url=model_page_url,
        license_id=license_id,
        license_url=license_url,
        model_type=spec["model_type"],
        file_format=spec["format"],
        storage_subdirectory=_relative_directory(
            spec["storage_subdirectory"],
            f"models.preload.{model_id}.storage_subdirectory",
        ),
        target_directory=_relative_directory(
            spec["target_directory"],
            f"models.preload.{model_id}.target_directory",
        ),
    )


def _version_parts(value: str, field: str) -> tuple[int, int, int]:
    if not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+){0,2}", value):
        raise ValueError(f"{field} must be a numeric version")
    parts = [int(part) for part in value.split(".")]
    return tuple((parts + [0, 0, 0])[:3])


def _torch_spec(backend: str, value: object, python_version: str) -> TorchSpec:
    spec = _mapping(value, f"runtime.pytorch.{backend}")
    required = (
        "torch", "torchvision", "torchaudio", "index_url", "verification",
        "note", "python_abi", "minimum_driver", "recommended_driver",
        "minimum_compute_capability",
    )
    for key in required:
        if key not in spec:
            raise ValueError(f"runtime.pytorch.{backend}.{key} is required")
    for key in ("torch", "torchvision", "torchaudio"):
        if not isinstance(spec[key], str) or not _VERSION.fullmatch(spec[key]):
            raise ValueError(f"runtime.pytorch.{backend}.{key} must be a pinned version")

    expected_abi = f"cp{python_version.replace('.', '')}"
    python_abi = spec["python_abi"]
    if python_abi != expected_abi:
        raise ValueError(
            f"runtime.pytorch.{backend}.python_abi must match runtime.python ({expected_abi})"
        )

    index_url = _https_url(spec["index_url"], f"runtime.pytorch.{backend}.index_url")
    expected_index = {
        "cpu": "https://download.pytorch.org/whl/cpu",
        "cuda-12.6": "https://download.pytorch.org/whl/cu126",
        "cuda-12.8": "https://download.pytorch.org/whl/cu128",
        "cuda-13.0": "https://download.pytorch.org/whl/cu130",
    }.get(backend)
    if expected_index is None or index_url != expected_index:
        raise ValueError(f"runtime.pytorch.{backend} has an unsupported official wheel index")

    expected_cuda = {"cuda-12.6": "12.6", "cuda-12.8": "12.8", "cuda-13.0": "13.0"}.get(backend)
    if spec.get("cuda") != expected_cuda:
        raise ValueError(f"runtime.pytorch.{backend}.cuda does not match the backend")

    minimum_driver = spec["minimum_driver"]
    recommended_driver = spec["recommended_driver"]
    minimum_compute_capability = spec["minimum_compute_capability"]
    if backend == "cpu":
        if any(item is not None for item in (minimum_driver, recommended_driver, minimum_compute_capability)):
            raise ValueError("CPU backend driver and compute-capability metadata must be null")
    else:
        minimum_parts = _version_parts(minimum_driver, f"runtime.pytorch.{backend}.minimum_driver")
        recommended_parts = _version_parts(recommended_driver, f"runtime.pytorch.{backend}.recommended_driver")
        if minimum_parts > recommended_parts:
            raise ValueError(f"runtime.pytorch.{backend} minimum driver exceeds recommended driver")
        if not isinstance(minimum_compute_capability, str) or not re.fullmatch(r"\d+\.\d+", minimum_compute_capability):
            raise ValueError(
                f"runtime.pytorch.{backend}.minimum_compute_capability must be major.minor"
            )

    if spec["verification"] not in ("verified", "unverified"):
        raise ValueError("PyTorch verification must be 'verified' or 'unverified'")
    if not isinstance(spec["note"], str) or not spec["note"]:
        raise ValueError(f"runtime.pytorch.{backend}.note must explain its verification status")
    return TorchSpec(
        torch=spec["torch"],
        torchvision=spec["torchvision"],
        torchaudio=spec["torchaudio"],
        index_url=index_url,
        cuda=expected_cuda,
        python_abi=python_abi,
        minimum_driver=minimum_driver,
        recommended_driver=recommended_driver,
        minimum_compute_capability=minimum_compute_capability,
        verification=spec["verification"],
        note=spec["note"],
    )

def manifest_dirs(extra_dirs: Iterable[Path] | None = None) -> tuple[Path, ...]:
    dirs = [SYSTEM_MANIFEST_DIR]
    if extra_dirs:
        dirs.extend(extra_dirs)
    dirs.append(PACKAGE_MANIFEST_DIR)
    return tuple(dict.fromkeys(dirs))


def _preserve_recorded_environment_path(manifest: Manifest) -> Manifest:
    """Keep a validated pre-upgrade Micromamba prefix when a manifest moves it."""
    record_path = INSTALL_RECORD_DIR / f"{manifest.id}.json"
    if record_path.is_symlink() or not record_path.is_file():
        return manifest
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read installed application record {record_path}: {exc}") from exc
    if not isinstance(record, dict) or record.get("application") != manifest.id:
        return manifest
    if record.get("application_path") != manifest.application_path or record.get("data_path") != manifest.data_path:
        return manifest
    recorded = record.get("environment_path")
    if not isinstance(recorded, str):
        return manifest
    environment = Path(recorded)
    if not environment.is_absolute() or environment != Path(os.path.normpath(recorded)) or environment == Path(manifest.environment_path):
        return manifest
    if environment.is_symlink() or not environment.is_dir() or environment.resolve() != environment:
        return manifest
    if (environment / "conda-meta").is_symlink() or not (environment / "conda-meta").is_dir():
        return manifest
    metadata_path = environment / "sunshinecloud-runtime.json"
    if metadata_path.is_symlink() or not metadata_path.is_file():
        return manifest
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot validate installed runtime metadata {metadata_path}: {exc}") from exc
    metadata_stat = metadata_path.stat(follow_symlinks=False)
    if (
        not isinstance(metadata, dict)
        or metadata.get("schema_version") != 1
        or metadata.get("application_id") != manifest.id
        or metadata.get("environment_manager") != "micromamba"
        or metadata.get("package_manager") != "uv"
        or metadata.get("environment_path") != recorded
        or metadata_stat.st_uid != 0
        or (metadata_stat.st_mode & 0o777) != 0o640
    ):
        return manifest
    return replace(manifest, environment_path=recorded)


def load_manifest(application_id: str, extra_dirs: Iterable[Path] | None = None) -> Manifest:
    if not isinstance(application_id, str) or not _APP_ID.fullmatch(application_id):
        raise UnsupportedApplicationError(f"invalid application identifier: {application_id!r}")
    for directory in manifest_dirs(extra_dirs):
        path = directory / f"{application_id}.json"
        if path.exists() or path.is_symlink():
            try:
                manifest = Manifest.from_dict(json.loads(path.read_text(encoding="utf-8")))
                if manifest.id != application_id:
                    raise ValueError(
                        f"manifest id {manifest.id!r} does not match filename {path.name}"
                    )
                return _preserve_recorded_environment_path(manifest)
            except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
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
                if manifest.id != path.stem:
                    raise ValueError(
                        f"manifest id {manifest.id!r} does not match filename {path.name}"
                    )
            except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"invalid manifest {path}: {exc}") from exc
            result.setdefault(manifest.id, manifest)
    return [result[key] for key in sorted(result)]
