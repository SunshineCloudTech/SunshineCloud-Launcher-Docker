import filecmp
import grp
import os
import pwd
import shutil
import stat
from pathlib import Path

from .errors import SunshineCloudError


USE_GROUPS = ("micromamba", "micromamba-admin")
ADMIN_GROUP = "micromamba-admin"
PERSISTENT_ENTRIES = (
    ("models", True),
    ("outputs", True),
    ("embeddings", True),
    ("extensions", True),
    ("config", True),
    ("config_states", True),
    ("config.json", False),
    ("ui-config.json", False),
    ("styles.csv", False),
)


def _in_group(name: str) -> bool:
    try:
        group = grp.getgrnam(name)
    except KeyError:
        return False
    return group.gr_gid in set(os.getgroups()) | {os.getegid()}


def require_application_access() -> None:
    if os.geteuid() == 0 or any(_in_group(group) for group in USE_GROUPS):
        return
    raise SunshineCloudError(
        "application access requires membership in the micromamba or micromamba-admin group"
    )


def require_administrator() -> None:
    if os.geteuid() == 0:
        return
    raise SunshineCloudError(
        "this operation requires root; micromamba-admin members may use "
        "sudo sunshinecloud-admin <operation>"
    )


def secure_tree(
    path: Path,
    group_name: str = "micromamba",
    *,
    group_writable: bool = False,
) -> None:
    path = Path(path)
    if not path.exists() or path.is_symlink():
        raise SunshineCloudError(f"managed tree is missing or is a symbolic link: {path}")
    try:
        group_id = grp.getgrnam(group_name).gr_gid
    except KeyError as exc:
        raise SunshineCloudError(f"required system group does not exist: {group_name}") from exc

    directory_mode = 0o2770 if group_writable else 0o750
    for current, directories, files in os.walk(path, topdown=True, followlinks=False):
        current_path = Path(current)
        os.chown(current_path, 0, group_id)
        os.chmod(current_path, directory_mode)
        for directory in tuple(directories):
            entry = current_path / directory
            if entry.is_symlink():
                directories.remove(directory)
                os.chown(entry, 0, group_id, follow_symlinks=False)
            else:
                os.chown(entry, 0, group_id)
                os.chmod(entry, directory_mode)
        for filename in files:
            entry = current_path / filename
            if entry.is_symlink():
                os.chown(entry, 0, group_id, follow_symlinks=False)
                continue
            mode = entry.stat(follow_symlinks=False).st_mode
            os.chown(entry, 0, group_id)
            if group_writable:
                os.chmod(entry, 0o770 if mode & 0o111 else 0o660)
            else:
                os.chmod(entry, 0o750 if mode & 0o111 else 0o640)


def assert_no_symlink_components(path: Path) -> None:
    current = Path(path.anchor)
    for component in path.parts[1:]:
        current = current / component
        if current.is_symlink():
            raise SunshineCloudError(f"refusing path containing a symbolic link: {current}")


def _validate_persistent_tree_symlinks(
    root: Path, data_root: Path, *, future_root: Path | None = None
) -> None:
    data_root = data_root.resolve(strict=False)
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in tuple(directories) + tuple(files):
            path = current_path / name
            if not path.is_symlink():
                continue
            relative = path.relative_to(root)
            relocated = (future_root or root) / relative
            target = Path(os.readlink(path))
            resolved = (
                target.resolve(strict=False)
                if target.is_absolute()
                else (relocated.parent / target).resolve(strict=False)
            )
            try:
                resolved.relative_to(data_root)
            except ValueError as exc:
                raise SunshineCloudError(
                    f"persistent data symlink escapes its data root: {path} -> {target}"
                ) from exc
            if path.is_dir():
                directories.remove(name)


def _plan_persistent_merge(
    source: Path,
    destination: Path,
    application: Path,
    tracked_paths: frozenset[str],
    moves: list[tuple[Path, Path]],
    duplicates: list[tuple[Path, Path]],
    source_directories: list[tuple[Path, os.stat_result]],
) -> None:
    source_present = source.exists() or source.is_symlink()
    destination_present = destination.exists() or destination.is_symlink()
    if not source_present:
        return
    if not destination_present:
        moves.append((source, destination))
        return
    if source.is_symlink() or destination.is_symlink():
        raise SunshineCloudError(
            f"persistent data migration conflict: {source} and {destination}; "
            "symbolic-link collisions must be resolved manually"
        )
    if source.is_dir() and destination.is_dir():
        source_directories.append((source, source.stat(follow_symlinks=False)))
        for child in sorted(source.iterdir()):
            _plan_persistent_merge(
                child,
                destination / child.name,
                application,
                tracked_paths,
                moves,
                duplicates,
                source_directories,
            )
        return
    relative = source.relative_to(application).as_posix()
    if (
        source.is_file()
        and destination.is_file()
        and relative in tracked_paths
        and filecmp.cmp(source, destination, shallow=False)
    ):
        duplicates.append((source, destination))
        return
    raise SunshineCloudError(
        f"persistent data migration conflict: {source} and {destination} both exist; "
        "merge these files manually before retrying"
    )


def prepare_user_data(
    application: Path,
    data: Path,
    username: str,
    *,
    tracked_paths: frozenset[str] = frozenset(),
) -> None:
    application = Path(application)
    data = Path(data)
    assert_no_symlink_components(application)
    assert_no_symlink_components(data)
    if application.is_symlink() or data.is_symlink():
        raise SunshineCloudError("application and persistent data roots cannot be symbolic links")
    try:
        account = pwd.getpwnam(username)
    except KeyError as exc:
        raise SunshineCloudError(f"application user does not exist: {username}") from exc
    entries: list[tuple[Path, Path, bool]] = []
    moves: list[tuple[Path, Path]] = []
    duplicates: list[tuple[Path, Path]] = []
    source_directories: list[tuple[Path, os.stat_result]] = []
    created_data_directories: list[Path] = []
    for name, is_directory in PERSISTENT_ENTRIES:
        source = application / name
        destination = data / name
        if destination.is_symlink():
            raise SunshineCloudError(f"refusing persistent data symlink: {destination}")
        if source.is_symlink():
            if (destination.is_symlink()
                    or source.resolve(strict=False) != destination.resolve(strict=False)):
                raise SunshineCloudError(f"refusing unexpected application data symlink: {source}")
            if destination.exists() and destination.is_dir():
                _validate_persistent_tree_symlinks(destination, data)
            elif is_directory and not destination.exists():
                created_data_directories.append(destination)
            continue
        if source.is_dir():
            _validate_persistent_tree_symlinks(
                source, data, future_root=destination
            )
        elif destination.is_dir():
            _validate_persistent_tree_symlinks(destination, data)
        if source.exists() and destination.exists():
            _plan_persistent_merge(
                source,
                destination,
                application,
                tracked_paths,
                moves,
                duplicates,
                source_directories,
            )
        elif source.exists() or source.is_symlink():
            moves.append((source, destination))
        elif is_directory and not destination.exists():
            created_data_directories.append(destination)
        entries.append((source, destination, is_directory))

    data_existed = data.exists()
    data_metadata = data.stat() if data_existed else None
    try:
        data.mkdir(parents=True, exist_ok=True)
        os.chown(data, account.pw_uid, account.pw_gid)
        os.chmod(data, 0o750)
    except OSError as exc:
        rollback_error = None
        if not data_existed:
            try:
                data.rmdir()
            except OSError as error:
                rollback_error = error
        elif data_metadata is not None:
            try:
                os.chown(data, data_metadata.st_uid, data_metadata.st_gid)
                os.chmod(data, stat.S_IMODE(data_metadata.st_mode))
            except OSError as error:
                rollback_error = error
        suffix = f"; could not restore prior data root metadata: {rollback_error}" if rollback_error else ""
        raise SunshineCloudError(
            f"could not prepare persistent data root {data}: {exc}{suffix}"
        ) from exc

    migrated: list[tuple[Path, Path, os.stat_result]] = []
    removed_duplicates: list[tuple[Path, Path, os.stat_result]] = []
    removed_source_directories: list[tuple[Path, os.stat_result]] = []
    created_links: list[Path] = []
    try:
        for source, destination in moves:
            source_metadata = source.lstat()
            if source.is_dir() and not source.is_symlink():
                destination.parent.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
            migrated.append((source, destination, source_metadata))
        for source, destination in duplicates:
            source_metadata = source.stat()
            source.unlink()
            removed_duplicates.append((source, destination, source_metadata))
        source_directory_metadata = dict(source_directories)
        for source_directory in sorted(
            source_directory_metadata, key=lambda path: len(path.parts), reverse=True
        ):
            source_directory.rmdir()
            removed_source_directories.append(
                (source_directory, source_directory_metadata[source_directory])
            )
        for destination in created_data_directories:
            destination.mkdir(parents=True, exist_ok=True)
        for source, destination, is_directory in entries:
            if not source.is_symlink():
                source.symlink_to(destination, target_is_directory=is_directory)
                created_links.append(source)
            if destination.exists():
                os.chown(destination, account.pw_uid, account.pw_gid, follow_symlinks=False)
                if destination.is_dir() and not destination.is_symlink():
                    os.chmod(destination, 0o750)
                else:
                    os.chmod(destination, 0o640)
    except Exception as exc:
        rollback_errors = []
        for link in reversed(created_links):
            try:
                link.unlink(missing_ok=True)
            except OSError as rollback_error:
                rollback_errors.append(f"remove link {link}: {rollback_error}")
        for source_directory, source_metadata in sorted(
            removed_source_directories, key=lambda item: len(item[0].parts)
        ):
            try:
                source_directory.mkdir(parents=True, exist_ok=True)
                os.chown(source_directory, source_metadata.st_uid, source_metadata.st_gid)
                os.chmod(source_directory, stat.S_IMODE(source_metadata.st_mode))
            except OSError as rollback_error:
                rollback_errors.append(f"restore directory {source_directory}: {rollback_error}")
        for source, destination, source_metadata in reversed(removed_duplicates):
            try:
                source.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, source)
                os.chown(source, source_metadata.st_uid, source_metadata.st_gid)
                os.chmod(source, stat.S_IMODE(source_metadata.st_mode))
                os.utime(
                    source,
                    ns=(source_metadata.st_atime_ns, source_metadata.st_mtime_ns),
                )
            except OSError as rollback_error:
                rollback_errors.append(f"restore duplicate {source} from {destination}: {rollback_error}")
        for source, destination, source_metadata in reversed(migrated):
            try:
                if destination.exists() and not source.exists():
                    shutil.move(str(destination), str(source))
                    os.chown(source, source_metadata.st_uid, source_metadata.st_gid)
                    os.chmod(source, stat.S_IMODE(source_metadata.st_mode))
                    os.utime(
                        source,
                        ns=(source_metadata.st_atime_ns, source_metadata.st_mtime_ns),
                    )
            except OSError as rollback_error:
                rollback_errors.append(f"restore {source} from {destination}: {rollback_error}")
        for directory in reversed(created_data_directories):
            try:
                directory.rmdir()
            except OSError:
                pass
        if data_metadata is not None and data.exists():
            try:
                os.chown(data, data_metadata.st_uid, data_metadata.st_gid)
                os.chmod(data, stat.S_IMODE(data_metadata.st_mode))
            except OSError as rollback_error:
                rollback_errors.append(f"restore data root {data}: {rollback_error}")
        elif not data_existed:
            try:
                data.rmdir()
            except OSError:
                pass
        suffix = f"; migration rollback failed: {'; '.join(rollback_errors)}" if rollback_errors else ""
        raise SunshineCloudError(f"persistent data migration failed: {exc}{suffix}") from exc


def verify_application_permissions(
    application: Path,
    environment: Path,
    data: Path,
    *,
    environment_group: str | None = None,
) -> None:
    try:
        writable_group_id = (
            grp.getgrnam(environment_group).gr_gid if environment_group else None
        )
        service_uid = (
            pwd.getpwnam(environment_group).pw_uid if environment_group else None
        )
    except KeyError as exc:
        raise SunshineCloudError(
            f"required environment account/group does not exist: {environment_group}"
        ) from exc

    for managed in (Path(application), Path(environment)):
        is_writable_environment = managed == Path(environment) and writable_group_id is not None
        if managed.is_symlink():
            raise SunshineCloudError(f"managed production path cannot be a symlink: {managed}")
        for current, directories, files in os.walk(managed, followlinks=False):
            current_path = Path(current)
            current_stat = current_path.stat()
            if current_stat.st_uid != 0 and not (
                is_writable_environment and current_stat.st_uid == service_uid
            ):
                raise SunshineCloudError(f"production directory is not root-owned: {current_path}")
            if is_writable_environment:
                if current_stat.st_uid not in (0, service_uid):
                    raise SunshineCloudError(
                        f"runtime directory has an unexpected owner: {current_path}"
                    )
                if current_stat.st_gid != writable_group_id:
                    raise SunshineCloudError(
                        f"runtime directory has an unexpected group: {current_path}"
                    )
                writable_by_service = (
                    current_stat.st_mode & 0o200
                    if current_stat.st_uid == service_uid
                    else current_stat.st_mode & 0o020
                )
                if not writable_by_service or current_stat.st_mode & 0o002:
                    raise SunshineCloudError(
                        f"runtime directory must be writable by the service account and not world-writable: {current_path}"
                    )
            elif current_stat.st_mode & 0o022:
                raise SunshineCloudError(f"production directory is group/world writable: {current_path}")
            for name in directories + files:
                entry = current_path / name
                if entry.is_symlink():
                    continue
                entry_stat = entry.stat()
                if entry_stat.st_uid != 0 and not (
                    is_writable_environment and entry_stat.st_uid == service_uid
                ):
                    raise SunshineCloudError(f"production file is not root-owned: {entry}")
                if is_writable_environment:
                    if entry_stat.st_uid not in (0, service_uid):
                        raise SunshineCloudError(
                            f"runtime file has an unexpected owner: {entry}"
                        )
                    if entry_stat.st_gid != writable_group_id:
                        raise SunshineCloudError(
                            f"runtime file has an unexpected group: {entry}"
                        )
                    writable_by_service = (
                        entry_stat.st_mode & 0o200
                        if entry_stat.st_uid == service_uid
                        else entry_stat.st_mode & 0o020
                    )
                    if not writable_by_service or entry_stat.st_mode & 0o002:
                        raise SunshineCloudError(
                            f"runtime file must be writable by the service account and not world-writable: {entry}"
                        )
                elif entry_stat.st_mode & 0o022:
                    raise SunshineCloudError(f"production file is group/world writable: {entry}")
    if not Path(data).is_dir():
        raise SunshineCloudError(f"persistent data directory is missing: {data}")
