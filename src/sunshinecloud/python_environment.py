"""Micromamba named-environment and native uv-backed dependency primitives."""
import json
import os
import re
import shutil
import shlex
import tempfile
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
    _environment_name,
    _pytorch_uv_environment,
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


def _read_requirement_entries(
    requirement_file: Path,
    *,
    visited: set[Path] | None = None,
    constraints: list[Path] | None = None,
    uv_settings: dict | None = None,
) -> list[str]:
    """Expand requirement includes and translate supported pip options to uv settings."""
    visited = set() if visited is None else visited
    constraints = [] if constraints is None else constraints
    uv_settings = {} if uv_settings is None else uv_settings
    resolved = requirement_file.resolve()
    if resolved in visited:
        raise SunshineCloudError(f"circular requirements include detected: {requirement_file}")
    if not requirement_file.is_file():
        raise SunshineCloudError(f"requirements file does not exist: {requirement_file}")
    visited.add(resolved)
    entries: list[str] = []
    try:
        for line_number, raw_line in enumerate(
            requirement_file.read_text(encoding="utf-8").splitlines(), start=1
        ):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            directive = None
            value = None
            for option in ("--requirement", "-r", "--constraint", "-c"):
                if line == option or line.startswith(option + " ") or line.startswith(option + "="):
                    directive = option
                    value = line[len(option):].lstrip(" =")
                    break
            if directive is not None:
                try:
                    tokens = shlex.split(value or "")
                except ValueError as exc:
                    raise SunshineCloudError(
                        f"invalid requirements directive at {requirement_file}:{line_number}"
                    ) from exc
                if len(tokens) != 1:
                    raise SunshineCloudError(
                        f"requirements directive at {requirement_file}:{line_number} must name one file"
                    )
                included = Path(tokens[0])
                if not included.is_absolute():
                    included = requirement_file.parent / included
                if directive in ("-r", "--requirement"):
                    entries.extend(
                        _read_requirement_entries(
                            included,
                            visited=visited,
                            constraints=constraints,
                            uv_settings=uv_settings,
                        )
                    )
                else:
                    constraints.append(included.absolute())
                continue
            if line == "--no-index":
                uv_settings["no-index"] = True
                continue
            if line in ("--no-deps", "--no-build-isolation"):
                uv_settings[line[2:]] = True
                continue
            option_names = {
                "--find-links": "find-links",
                "-f": "find-links",
                "--index-url": "index-url",
                "--extra-index-url": "extra-index-url",
            }
            tokens = shlex.split(line)
            option = tokens[0].split("=", 1)[0] if tokens else ""
            if option in option_names:
                if "=" in tokens[0]:
                    value_tokens = [tokens[0].split("=", 1)[1], *tokens[1:]]
                else:
                    value_tokens = tokens[1:]
                if len(value_tokens) != 1 or not value_tokens[0]:
                    raise SunshineCloudError(
                        f"invalid uv option at {requirement_file}:{line_number}: {line!r}"
                    )
                value = value_tokens[0]
                setting = option_names[option]
                if setting == "find-links" and "://" not in value:
                    find_links = Path(value)
                    if not find_links.is_absolute():
                        find_links = requirement_file.parent / find_links
                    value = str(find_links.absolute())
                if setting == "index-url":
                    uv_settings[setting] = value
                else:
                    uv_settings.setdefault(setting, []).append(value)
                continue
            if line.startswith("-"):
                raise SunshineCloudError(
                    f"unsupported pip CLI option in {requirement_file}:{line_number}: {line!r}; "
                    "supported options are -r, -c, --no-index, --find-links, --index-url, "
                    "--extra-index-url, --no-deps and --no-build-isolation"
                )
            entries.append(line)
    finally:
        visited.remove(resolved)
    return entries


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
    # Reject arbitrary prefixes before checking optional inventory tooling. All
    # managed application environments must be named Micromamba envs/<app>.
    _environment_name(path)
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
    working_directory = Path(cwd).absolute() if cwd is not None else requirement_file.parent
    if not working_directory.is_dir():
        raise SunshineCloudError(f"Python dependency working directory does not exist: {working_directory}")
    nested_constraints: list[Path] = []
    uv_settings: dict = {}
    specs = _read_requirement_entries(
        requirement_file, constraints=nested_constraints, uv_settings=uv_settings
    )
    uv_policy = _pytorch_uv_environment(path)
    constraint_files: list[Path] = list(nested_constraints)
    persisted_constraints = uv_policy.get("UV_CONSTRAINT")
    if persisted_constraints:
        persisted_path = Path(persisted_constraints)
        if persisted_path.is_symlink() or not persisted_path.is_file():
            raise SunshineCloudError(f"persisted uv constraints file is missing or unsafe: {persisted_path}")
        constraint_files.append(persisted_path)
    if constraints is not None:
        constraint_file = Path(constraints).absolute()
        if constraint_file.is_symlink() or not constraint_file.is_file():
            raise SunshineCloudError(f"constraints file does not exist or is unsafe: {constraint_file}")
        constraint_files.append(constraint_file)

    uv_environment: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="sunshinecloud-uv-constraints-") as temporary:
        if constraint_files:
            combined_constraints = Path(temporary) / "constraints.txt"
            combined_content = []
            seen = set()
            for constraint_path in constraint_files:
                if constraint_path.is_symlink() or not constraint_path.is_file():
                    raise SunshineCloudError(f"constraints file does not exist or is unsafe: {constraint_path}")
                resolved = constraint_path.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                combined_content.append(constraint_path.read_text(encoding="utf-8").rstrip())
            combined_constraints.write_text(
                "\n".join(part for part in combined_content if part) + "\n",
                encoding="utf-8",
            )
            uv_environment["UV_CONSTRAINT"] = str(combined_constraints)
        if uv_settings:
            uv_config = Path(temporary) / "uv.toml"
            config_lines = ["[pip]"]
            for key, value in sorted(uv_settings.items()):
                config_lines.append(f"{key} = {json.dumps(value)}")
            uv_config.write_text("\n".join(config_lines) + "\n", encoding="utf-8")
            uv_environment["UV_CONFIG_FILE"] = str(uv_config)
        _install_uv_specs(
            path,
            specs,
            cwd=working_directory,
            timeout=timeout,
            uv_environment=uv_environment or None,
        )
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

    def configure_named_environment(managed_environment: Path) -> None:
        assert_no_symlink_components(managed_environment)
        if not (managed_environment / "conda-meta").is_dir():
            raise SunshineCloudError(
                f"Micromamba did not create a managed environment prefix: {managed_environment}"
            )
        interpreter = inspect_python(managed_environment / "bin" / "python")
        if not _version_matches(interpreter.version, requested_version):
            raise SunshineCloudError(
                f"Micromamba created Python {interpreter.version}; expected {requested_version}"
            )
        _write_metadata(
            managed_environment,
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
            configure(managed_environment)

    def validate_environment(managed_environment: Path) -> None:
        if validate is not None:
            validate(managed_environment)

    with create_managed_environment(
        target,
        requested_version,
        configure=configure_named_environment,
        validate=validate_environment,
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
    if path != recorded_path:
        raise SunshineCloudError(
            f"runtime metadata path {recorded_path} does not match {path}"
        )
    return metadata
