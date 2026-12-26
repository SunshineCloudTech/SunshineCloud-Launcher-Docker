"""Micromamba-owned Python environment primitives for application adapters.

The existing AUTOMATIC1111 environment remains managed by its compatibility path.
"""
import json
import os
import re
import shutil
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from .errors import SunshineCloudError
from .permissions import assert_no_symlink_components
from .runtime import (
    MICROMAMBA,
    UV,
    create_environment as create_managed_environment,
    ensure_core_tools,
    run,
    _install_uv_specs,
)


_METADATA = "sunshinecloud-runtime.json"
_VERSION_SCRIPT = (
    "import json,sys; "
    "print(json.dumps({'executable':sys.executable,"
    "'version':'.'.join(map(str,sys.version_info[:3]))}))"
)


@dataclass(frozen=True)
class PythonInterpreter:
    executable: Path
    version: str


@dataclass(frozen=True)
class PythonEnvironment:
    path: Path
    python: Path
    python_version: str
    packages: tuple[str, ...]
    dependency_input: str | None = None
    conda_packages: tuple[dict, ...] = ()


@dataclass
class PythonEnvironmentTransaction:
    environment: PythonEnvironment



def inspect_python(executable: str | Path) -> PythonInterpreter:
    """Inspect one explicitly selected Python executable."""
    candidate = Path(executable)
    if not candidate.is_absolute():
        located = shutil.which(str(executable))
        if located is None:
            raise SunshineCloudError(f"Python interpreter was not found: {executable}")
        candidate = Path(located)
    if not candidate.is_file():
        raise SunshineCloudError(f"Python interpreter is not a file: {candidate}")
    result = run([str(candidate), "-c", _VERSION_SCRIPT])
    try:
        details = json.loads(result.stdout)
        version = details["version"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise SunshineCloudError(
            f"could not determine Python version from {candidate}"
        ) from exc
    if not isinstance(version, str) or not version:
        raise SunshineCloudError(f"Python interpreter returned an invalid version: {candidate}")
    return PythonInterpreter(candidate.absolute(), version)


def _ensure_uv() -> None:
    if Path(UV).is_symlink() or not Path(UV).is_file() or not os.access(UV, os.X_OK):
        raise SunshineCloudError(f"required uv executable is missing or not executable: {UV}")


def _version_matches(actual: str, expected: str | None) -> bool:
    if expected is None:
        return True
    return actual == expected or actual.startswith(f"{expected}.")


def validate_python_environment_ownership(
    environment: str | Path,
    *,
    application_id: str,
    require_root_owned_metadata: bool = False,
) -> dict:
    """Validate the trusted Micromamba/uv ownership record without package inventory probes."""
    path = Path(environment).absolute()
    metadata = _read_owned_metadata(path, application_id)
    if require_root_owned_metadata:
        metadata_path = path / _METADATA
        if metadata_path.is_symlink() or not metadata_path.is_file():
            raise SunshineCloudError(f"managed runtime metadata is missing or unsafe: {metadata_path}")
        metadata_stat = metadata_path.stat()
        if (
            metadata_stat.st_uid != 0
            or metadata_stat.st_gid != 0
            or (metadata_stat.st_mode & 0o022)
            or (metadata_stat.st_mode & 0o777) != 0o640
        ):
            raise SunshineCloudError(
                f"runtime metadata must be root-owned and mode 0640: {metadata_path}"
            )
    return metadata


def validate_python_environment(
    environment: str | Path,
    expected_version: str | None = None,
    *,
    application_id: str,
    require_root_owned_metadata: bool = False,
) -> PythonEnvironment:
    path = Path(environment).absolute()
    metadata = validate_python_environment_ownership(
        path,
        application_id=application_id,
        require_root_owned_metadata=require_root_owned_metadata,
    )
    python = path / "bin" / "python"
    if not python.is_file():
        raise SunshineCloudError(f"Python interpreter missing from environment: {python}")
    interpreter = inspect_python(python)
    if not _version_matches(interpreter.version, expected_version):
        raise SunshineCloudError(
            f"Python {interpreter.version} does not match required version {expected_version}"
        )
    if metadata["python_version"] != interpreter.version:
        raise SunshineCloudError(
            f"runtime metadata Python version {metadata['python_version']} does not match {interpreter.version}"
        )
    ensure_core_tools()
    freeze = run([UV, "pip", "freeze", "--python", str(python)])
    packages = tuple(line.strip() for line in freeze.stdout.splitlines() if line.strip())
    if tuple(metadata["packages"]) != packages:
        raise SunshineCloudError("runtime metadata uv package inventory does not match the environment")
    conda_result = run([MICROMAMBA, "list", "--json", "--name", path.name])
    try:
        inventory = json.loads(conda_result.stdout)
    except json.JSONDecodeError as exc:
        raise SunshineCloudError(
            f"micromamba returned invalid package inventory for {path}: {exc}"
        ) from exc
    if not isinstance(inventory, dict):
        raise SunshineCloudError(f"micromamba returned an invalid package inventory object for {path}")
    conda_packages = inventory.get("packages")
    if (
        not isinstance(conda_packages, list)
        or any(
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("version"), str)
            for item in conda_packages
        )
    ):
        raise SunshineCloudError(f"micromamba returned an invalid package list for {path}")
    if json.dumps(metadata["conda_packages"], sort_keys=True) != json.dumps(
        conda_packages, sort_keys=True
    ):
        raise SunshineCloudError("runtime metadata Micromamba package inventory does not match the environment")
    return PythonEnvironment(
        path, python, interpreter.version, packages, metadata.get("dependency_input"),
        tuple(metadata["conda_packages"]),
    )


def install_requirements(
    environment: str | Path,
    requirements: str | Path,
    *,
    application_id: str,
    constraints: str | Path | None = None,
    cwd: str | Path | None = None,
    timeout: float | None = None,
    dependency_input: str | None = None,
) -> None:
    """Install requirements through Micromamba's native uv-backed pip section."""
    path = Path(environment).absolute()
    metadata = _read_owned_metadata(path, application_id)
    _ensure_uv()
    python = path / "bin" / "python"
    if not python.is_file():
        raise SunshineCloudError(f"Python interpreter missing from environment: {python}")
    interpreter = inspect_python(python)
    if interpreter.version != metadata["python_version"]:
        raise SunshineCloudError(
            f"managed Python {interpreter.version} does not match runtime metadata {metadata['python_version']}"
        )
    requirement_file = Path(requirements).absolute()
    if not requirement_file.is_file():
        raise SunshineCloudError(f"requirements file does not exist: {requirement_file}")
    specs: list[str] = []
    if constraints is not None:
        constraint_file = Path(constraints).absolute()
        if not constraint_file.is_file():
            raise SunshineCloudError(f"constraints file does not exist: {constraint_file}")
        specs.extend(["--constraint", str(constraint_file)])
    specs.extend(["-r", str(requirement_file)])
    working_directory = Path(cwd).absolute() if cwd is not None else requirement_file.parent
    _install_uv_specs(path, specs, cwd=working_directory, timeout=timeout)
    packages = tuple(
        line.strip()
        for line in run([UV, "pip", "freeze", "--python", str(python)]).stdout.splitlines()
        if line.strip()
    )
    metadata["python_version"] = interpreter.version
    metadata["dependency_input"] = (
        dependency_input if dependency_input is not None else metadata.get("dependency_input")
    )
    metadata["packages"] = list(packages)
    _write_metadata(path, metadata)


@contextmanager
def create_python_environment(
    environment: str | Path,
    python_version: str,
    *,
    application_id: str,
    expected_version: str | None = None,
    configure: Callable[[Path], None] | None = None,
    validate: Callable[[Path], None] | None = None,
    dependency_input: str | None = None,
) -> Iterator[PythonEnvironmentTransaction]:
    """Create a named Micromamba environment and use its native uv pip integration.

    python_version is a manifest-level version (for example 3.10).
    Micromamba creates and owns the prefix; this helper never invokes uv venv.
    """
    target = Path(environment).absolute()
    assert_no_symlink_components(target.parent)
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise SunshineCloudError(f"refusing to replace unsafe Python environment path: {target}")
    if not isinstance(application_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{1,63}", application_id):
        raise SunshineCloudError("application_id must be a valid lowercase application identifier")
    if target.exists():
        _read_owned_metadata(target, application_id)
    requested_version = expected_version or python_version
    if not isinstance(requested_version, str) or not requested_version.startswith("3."):
        raise SunshineCloudError(f"invalid requested Python version: {requested_version!r}")

    def configure_staging(staging: Path) -> None:
        assert_no_symlink_components(staging)
        if not (staging / "conda-meta").is_dir():
            raise SunshineCloudError(
                f"Micromamba did not create a managed environment prefix: {staging}"
            )
        interpreter = inspect_python(staging / "bin" / "python")
        if not _version_matches(interpreter.version, requested_version):
            raise SunshineCloudError(
                f"Micromamba created Python {interpreter.version}; expected {requested_version}"
            )
        _write_metadata(
            staging,
            {
                "schema_version": 1,
                "application_id": application_id,
                "environment_manager": "micromamba",
                "package_manager": "uv",
                "environment_path": str(target),
                "python_version": interpreter.version,
                "dependency_input": dependency_input,
                "packages": [],
                "conda_packages": [],
            },
        )
        if configure is not None:
            configure(staging)

    def validate_staging(staging: Path) -> None:
        if validate is not None:
            validate(staging)

    with create_managed_environment(
        target,
        requested_version,
        configure=configure_staging,
        validate=validate_staging,
    ) as managed:
        metadata = {
            "schema_version": 1,
            "application_id": application_id,
            "environment_manager": "micromamba",
            "package_manager": "uv",
            "environment_path": str(target),
            "python_version": managed.python_version,
            "dependency_input": dependency_input,
            "packages": list(managed.packages),
            "conda_packages": list(managed.conda_packages),
        }
        _write_metadata(target, metadata)
        environment_record = PythonEnvironment(
            target,
            target / "bin" / "python",
            managed.python_version,
            tuple(managed.packages),
            dependency_input,
            tuple(managed.conda_packages),
        )
        yield PythonEnvironmentTransaction(environment_record)


def _write_metadata(environment: Path, metadata: dict) -> None:
    metadata_path = environment / _METADATA
    if metadata_path.is_symlink():
        raise SunshineCloudError(f"refusing to replace runtime metadata symlink: {metadata_path}")
    temporary = environment / f".{_METADATA}.{uuid.uuid4().hex}.tmp"
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(metadata, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o640)
        os.replace(temporary, metadata_path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_owned_metadata(
    environment: Path,
    application_id: str,
    *,
    allow_staging: bool = False,
    require_staging: bool = False,
) -> dict:
    path = environment.absolute()
    assert_no_symlink_components(path)
    if path.is_symlink() or not path.is_dir() or not (path / "conda-meta").is_dir():
        raise SunshineCloudError(f"not a Micromamba-managed environment: {path}")
    metadata_path = path / _METADATA
    if metadata_path.is_symlink() or not metadata_path.is_file():
        raise SunshineCloudError(f"managed runtime metadata is missing or unsafe: {metadata_path}")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SunshineCloudError(f"managed runtime metadata is invalid: {metadata_path}") from exc
    if (
        not isinstance(metadata, dict)
        or not isinstance(metadata.get("schema_version"), int)
        or isinstance(metadata.get("schema_version"), bool)
        or metadata.get("schema_version") != 1
        or metadata.get("application_id") != application_id
        or metadata.get("environment_manager") != "micromamba"
        or metadata.get("package_manager") != "uv"
        or not isinstance(metadata.get("environment_path"), str)
        or not Path(metadata["environment_path"]).is_absolute()
        or not isinstance(metadata.get("python_version"), str)
        or (metadata.get("dependency_input") is not None
            and not isinstance(metadata.get("dependency_input"), str))
        or not isinstance(metadata.get("packages"), list)
        or any(not isinstance(item, str) for item in metadata.get("packages", []))
        or not isinstance(metadata.get("conda_packages"), list)
        or any(
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("version"), str)
            for item in metadata.get("conda_packages", [])
        )
    ):
        raise SunshineCloudError(f"managed runtime metadata does not match environment: {metadata_path}")
    recorded_path = Path(metadata["environment_path"])
    if recorded_path != Path(os.path.normpath(str(recorded_path))):
        raise SunshineCloudError("runtime metadata contains a non-normalized environment path")
    if path == recorded_path and require_staging:
        raise SunshineCloudError("uv package installation is restricted to a staged environment")
    if path != recorded_path:
        staging_prefix = f".{recorded_path.name}.staging-"
        is_expected_staging = (
            allow_staging
            and path.parent == recorded_path.parent
            and path.name.startswith(staging_prefix)
        )
        if not is_expected_staging:
            raise SunshineCloudError(
                f"runtime metadata path {recorded_path} does not match {path}"
            )
    return metadata
