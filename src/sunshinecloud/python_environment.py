"""Reusable, isolated Python virtual-environment primitives.

These helpers are intended for new Python application adapters. The existing
AUTOMATIC1111 environment remains managed by its compatibility path.
"""
import json
import os
import shutil
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Iterator

from .errors import SunshineCloudError
from .permissions import assert_no_symlink_components
from .runtime import UV, run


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


@dataclass
class PythonEnvironmentTransaction:
    environment: PythonEnvironment
    backup: Path | None

    def rollback(self) -> None:
        path = self.environment.path
        if path.exists():
            shutil.rmtree(path)
        if self.backup is not None and self.backup.exists():
            os.replace(self.backup, path)
        self.backup = None

    def finalize(self) -> None:
        if self.backup is not None:
            shutil.rmtree(self.backup)
            self.backup = None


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


def discover_python(candidates: Iterable[str | Path]) -> PythonInterpreter:
    """Return the first usable interpreter from an adapter-defined preference list."""
    candidates = tuple(candidates)
    failures = []
    for candidate in candidates:
        try:
            return inspect_python(candidate)
        except SunshineCloudError as exc:
            failures.append(str(exc))
    choices = ", ".join(str(item) for item in candidates)
    detail = "; ".join(failures)
    raise SunshineCloudError(
        f"no usable Python interpreter found among [{choices}]"
        + (f": {detail}" if detail else "")
    )


def _ensure_uv() -> None:
    if Path(UV).is_symlink() or not Path(UV).is_file() or not os.access(UV, os.X_OK):
        raise SunshineCloudError(f"required uv executable is missing or not executable: {UV}")


def _version_matches(actual: str, expected: str | None) -> bool:
    if expected is None:
        return True
    return actual == expected or actual.startswith(f"{expected}.")


def validate_python_environment(
    environment: str | Path,
    expected_version: str | None = None,
) -> PythonEnvironment:
    path = Path(environment).absolute()
    assert_no_symlink_components(path)
    if path.is_symlink() or not path.is_dir():
        raise SunshineCloudError(f"Python environment is missing or unsafe: {path}")
    python = path / "bin" / "python"
    if not python.is_file():
        raise SunshineCloudError(f"Python interpreter missing from environment: {python}")
    interpreter = inspect_python(python)
    if not _version_matches(interpreter.version, expected_version):
        raise SunshineCloudError(
            f"Python {interpreter.version} does not match required version {expected_version}"
        )
    freeze = run([UV, "pip", "freeze", "--python", str(python)])
    packages = tuple(line.strip() for line in freeze.stdout.splitlines() if line.strip())
    dependency_input = None
    metadata_path = path / _METADATA
    if metadata_path.exists() or metadata_path.is_symlink():
        if metadata_path.is_symlink() or not metadata_path.is_file():
            raise SunshineCloudError(f"Python runtime metadata is not a regular file: {metadata_path}")
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SunshineCloudError(f"Python runtime metadata is invalid: {metadata_path}") from exc
        if (
            not isinstance(metadata, dict)
            or metadata.get("schema_version") != 1
            or metadata.get("python_version") != interpreter.version
            or not isinstance(metadata.get("packages"), list)
            or any(not isinstance(item, str) for item in metadata.get("packages", []))
        ):
            raise SunshineCloudError(f"Python runtime metadata does not match environment: {metadata_path}")
        dependency_input = metadata.get("dependency_input")
        if dependency_input is not None and not isinstance(dependency_input, str):
            raise SunshineCloudError(f"Python runtime dependency input is invalid: {metadata_path}")
    return PythonEnvironment(path, python, interpreter.version, packages, dependency_input)


def install_requirements(
    environment: str | Path,
    requirements: str | Path,
    *,
    constraints: str | Path | None = None,
    cwd: str | Path | None = None,
    timeout: float | None = None,
    dependency_input: str | None = None,
) -> None:
    """Install requirements using uv explicitly bound to this environment."""
    path = Path(environment).absolute()
    assert_no_symlink_components(path)
    python = path / "bin" / "python"
    if path.is_symlink() or not python.is_file():
        raise SunshineCloudError(f"Python environment is missing or unsafe: {path}")
    requirement_file = Path(requirements)
    if not requirement_file.is_file():
        raise SunshineCloudError(f"requirements file does not exist: {requirement_file}")
    command = [UV, "pip", "install", "--python", str(python)]
    if constraints is not None:
        constraint_file = Path(constraints)
        if not constraint_file.is_file():
            raise SunshineCloudError(f"constraints file does not exist: {constraint_file}")
        command.extend(["--constraint", str(constraint_file)])
    command.extend(["--requirements", str(requirement_file)])
    run(command, cwd=Path(cwd) if cwd is not None else requirement_file.parent, timeout=timeout)
    packages = tuple(
        line.strip()
        for line in run([UV, "pip", "freeze", "--python", str(python)]).stdout.splitlines()
        if line.strip()
    )
    metadata_path = path / _METADATA
    previous: dict = {}
    if metadata_path.exists():
        try:
            previous = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SunshineCloudError(f"Python runtime metadata is invalid: {metadata_path}") from exc
        if not isinstance(previous, dict):
            raise SunshineCloudError(f"Python runtime metadata must be an object: {metadata_path}")
    metadata = {
        "schema_version": 1,
        "python_version": inspect_python(python).version,
        "dependency_input": dependency_input if dependency_input is not None else previous.get("dependency_input"),
        "packages": list(packages),
    }
    temporary = path / f".{_METADATA}.{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, metadata_path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def create_python_environment(
    environment: str | Path,
    python_interpreter: str | Path,
    *,
    expected_version: str | None = None,
    configure: Callable[[Path], None] | None = None,
    validate: Callable[[Path], None] | None = None,
    dependency_input: str | None = None,
) -> Iterator[PythonEnvironmentTransaction]:
    """Create a staged uv venv and atomically replace the target on success."""
    target = Path(environment).absolute()
    assert_no_symlink_components(target.parent)
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise SunshineCloudError(f"refusing to replace unsafe Python environment path: {target}")
    selected = inspect_python(python_interpreter)
    if not _version_matches(selected.version, expected_version):
        raise SunshineCloudError(
            f"selected Python {selected.version} does not match required version {expected_version}"
        )
    _ensure_uv()

    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.parent / f".{target.name}.staging-{uuid.uuid4().hex}"
    backup: Path | None = None
    transaction: PythonEnvironmentTransaction | None = None
    try:
        run([UV, "venv", "--python", str(selected.executable), str(staging)])
        staged_python = staging / "bin" / "python"
        if not staged_python.is_file():
            raise SunshineCloudError(f"uv did not create a Python interpreter at {staged_python}")
        staged = inspect_python(staged_python)
        if not _version_matches(staged.version, expected_version or selected.version.rsplit(".", 1)[0]):
            raise SunshineCloudError(
                f"created Python {staged.version} does not match selected interpreter {selected.version}"
            )
        if configure is not None:
            configure(staging)
        if validate is not None:
            validate(staging)
        packages = tuple(
            line.strip()
            for line in run([UV, "pip", "freeze", "--python", str(staged_python)]).stdout.splitlines()
            if line.strip()
        )
        metadata = {
            "schema_version": 1,
            "python_version": staged.version,
            "dependency_input": dependency_input,
            "packages": list(packages),
        }
        (staging / _METADATA).write_text(
            json.dumps(metadata, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        if target.exists():
            backup = target.parent / f".{target.name}.backup-{uuid.uuid4().hex}"
            os.replace(target, backup)
        try:
            os.replace(staging, target)
        except OSError:
            if backup is not None and backup.exists():
                os.replace(backup, target)
                backup = None
            raise
        environment_record = PythonEnvironment(
            target, target / "bin" / "python", staged.version, packages, dependency_input
        )
        transaction = PythonEnvironmentTransaction(environment_record, backup)
        yield transaction
    except BaseException:
        if transaction is not None:
            transaction.rollback()
        raise
    else:
        if transaction is not None:
            transaction.finalize()
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
