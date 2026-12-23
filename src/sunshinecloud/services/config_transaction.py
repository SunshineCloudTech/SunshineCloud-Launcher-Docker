import os
import tempfile
from pathlib import Path
from typing import Callable

from ..errors import SunshineCloudError


FileSnapshot = dict[Path, tuple[bytes, int] | None]


def capture_files(paths: list[Path]) -> FileSnapshot:
    snapshot: FileSnapshot = {}
    for item in paths:
        path = Path(item)
        if path.is_symlink():
            raise SunshineCloudError(f"refusing to snapshot configuration symlink: {path}")
        snapshot[path] = (path.read_bytes(), path.stat().st_mode & 0o777) if path.exists() else None
    return snapshot


def apply_files(
    changes: dict[Path, bytes | None],
    validate: Callable[[], None],
    activate: Callable[[], None],
    modes: dict[Path, int] | None = None,
) -> None:
    original = capture_files(list(changes))
    try:
        for path, contents in changes.items():
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            if contents is None:
                path.unlink(missing_ok=True)
                continue
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(contents)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(temporary, (modes or {}).get(path, 0o644))
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        validate()
        activate()
    except Exception as exc:
        rollback_errors = []
        for path, previous in original.items():
            try:
                if previous is None:
                    Path(path).unlink(missing_ok=True)
                else:
                    descriptor, temporary_name = tempfile.mkstemp(
                        prefix=f".{Path(path).name}.", suffix=".rollback", dir=Path(path).parent
                    )
                    temporary = Path(temporary_name)
                    try:
                        with os.fdopen(descriptor, "wb") as stream:
                            stream.write(previous[0])
                            stream.flush()
                            os.fsync(stream.fileno())
                        os.chmod(temporary, previous[1])
                        os.replace(temporary, path)
                    finally:
                        temporary.unlink(missing_ok=True)
            except OSError as rollback_error:
                rollback_errors.append(f"{path}: {rollback_error}")
        if original:
            try:
                validate()
                activate()
            except Exception as rollback_error:
                rollback_errors.append(f"service rollback: {rollback_error}")
        suffix = ""
        if rollback_errors:
            suffix = "; rollback errors: " + "; ".join(rollback_errors)
        raise SunshineCloudError(f"service configuration update failed: {exc}{suffix}") from exc


def restore_files(
    snapshot: FileSnapshot,
    validate: Callable[[], None],
    activate: Callable[[], None],
) -> None:
    changes = {
        path: previous[0] if previous is not None else None
        for path, previous in snapshot.items()
    }
    modes = {
        path: previous[1]
        for path, previous in snapshot.items()
        if previous is not None
    }
    apply_files(changes, validate, activate, modes)
