import errno
import filecmp
import grp
import os
import pwd
import shutil
import stat
from pathlib import Path

from .errors import PermissionDeniedError, SunshineCloudError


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
    raise PermissionDeniedError(
        "application access requires membership in the micromamba or micromamba-admin group"
    )


def require_administrator() -> None:
    if os.geteuid() == 0:
        return
    raise PermissionDeniedError(
        "this operation requires root; micromamba-admin members may use "
        "sudo sunshinecloud-admin <operation>"
    )


def _remove_posix_acls(path: Path) -> None:
    """Remove inherited access/default ACLs from a managed runtime entry.

    Managed environments must have deterministic owner/group/mode semantics.
    Inherited ACL entries (for example, a CI runner's named-user ACL) survive
    chown/chmod and can otherwise make runtime access differ from the mode bits.
    """
    for attribute in ("system.posix_acl_access", "system.posix_acl_default"):
        try:
            os.removexattr(path, attribute, follow_symlinks=False)
        except OSError as exc:
            if exc.errno not in {
                errno.ENODATA,
                errno.ENOTSUP,
                errno.EOPNOTSUPP,
                errno.EINVAL,
            }:
                raise


def secure_tree(
    path: Path, group_name: str = "micromamba", *, owner_name: str | None = None
) -> None:
    path = Path(path)
    if not path.exists() or path.is_symlink():
        raise SunshineCloudError(f"managed tree is missing or is a symbolic link: {path}")
    try:
        group_id = grp.getgrnam(group_name).gr_gid
    except KeyError as exc:
        raise SunshineCloudError(f"required system group does not exist: {group_name}") from exc

    try:
        owner_id = 0 if owner_name is None else pwd.getpwnam(owner_name).pw_uid
    except KeyError as exc:
        raise SunshineCloudError(f"required system user does not exist: {owner_name}") from exc

    service_group = owner_name is not None and group_name == owner_name
    directory_mode = 0o2770 if service_group else 0o750
    for current, directories, files in os.walk(path, topdown=True, followlinks=False):
        current_path = Path(current)
        os.chown(current_path, owner_id, group_id)
        _remove_posix_acls(current_path)
        os.chmod(current_path, directory_mode)
        for directory in tuple(directories):
            entry = current_path / directory
            if entry.is_symlink():
                directories.remove(directory)
                os.chown(entry, owner_id, group_id, follow_symlinks=False)
            else:
                os.chown(entry, owner_id, group_id)
                _remove_posix_acls(entry)
                os.chmod(entry, directory_mode)
        for filename in files:
            entry = current_path / filename
            if entry.is_symlink():
                os.chown(entry, owner_id, group_id, follow_symlinks=False)
                continue
            mode = entry.stat(follow_symlinks=False).st_mode
            os.chown(entry, owner_id, group_id)
            _remove_posix_acls(entry)
            os.chmod(entry, (0o770 if mode & 0o111 else 0o660) if service_group else (0o750 if mode & 0o111 else 0o640))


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


def _validate_tree_symlinks(root: Path, allowed_roots: tuple[Path, ...]) -> None:
    root = Path(root)
    allowed = tuple(path.resolve(strict=False) for path in allowed_roots)
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in tuple(directories) + tuple(files):
            link = current_path / name
            if not link.is_symlink():
                continue
            raw_target = Path(os.readlink(link))
            try:
                resolved = (
                    raw_target.resolve(strict=False)
                    if raw_target.is_absolute()
                    else (link.parent / raw_target).resolve(strict=False)
                )
                if not any(resolved == base or base in resolved.parents for base in allowed):
                    raise SunshineCloudError(
                        f"managed tree symlink escapes its allowed roots: {link} -> {raw_target}"
                    )
            except (OSError, RuntimeError) as exc:
                raise SunshineCloudError(
                    f"could not safely resolve managed tree symlink: {link}"
                ) from exc
            if link.is_dir():
                directories.remove(name)


def secure_runtime_metadata(environment: Path) -> None:
    """Keep application ownership metadata writable only by root."""
    if os.geteuid() != 0:
        raise SunshineCloudError("runtime metadata ownership requires root")
    environment = Path(environment)
    assert_no_symlink_components(environment)
    metadata = environment / "sunshinecloud-runtime.json"
    if metadata.is_symlink() or not metadata.is_file():
        raise SunshineCloudError(f"runtime metadata is missing or unsafe: {metadata}")
    os.chown(metadata, 0, 0)
    _remove_posix_acls(metadata)
    os.chmod(metadata, 0o640)


def verify_application_permissions(
    application: Path, environment: Path, data: Path, *,
    environment_user: str | None = None,
    environment_group: str | None = None,
) -> None:
    if environment_user is None:
        environment_uid = 0
        environment_owner = "root"
    else:
        try:
            environment_uid = pwd.getpwnam(environment_user).pw_uid
        except KeyError as exc:
            raise SunshineCloudError(
                f"required application user does not exist: {environment_user}"
            ) from exc
        environment_owner = environment_user

    environment_gid = None
    if environment_user is not None:
        try:
            environment_gid = grp.getgrnam(environment_group or environment_user).gr_gid
        except KeyError as exc:
            raise SunshineCloudError(f"required application group does not exist: {environment_group or environment_user}") from exc

    _validate_tree_symlinks(Path(application), (Path(application), Path(data)))
    _validate_tree_symlinks(Path(environment), (Path(environment),))

    for managed, expected_uid, expected_gid, owner_label, service_environment in (
        (Path(application), 0, None, "root", False),
        (Path(environment), environment_uid, environment_gid, environment_owner, environment_user is not None),
    ):
        if managed.is_symlink():
            raise SunshineCloudError(f"managed production path cannot be a symlink: {managed}")
        for current, directories, files in os.walk(managed, followlinks=False):
            current_path = Path(current)
            current_stat = current_path.stat()
            if current_stat.st_uid != expected_uid:
                raise SunshineCloudError(
                    f"production directory is not root-owned: {current_path}" if owner_label == "root" else f"production directory is not owned by {owner_label}: {current_path}"
                )
            if service_environment:
                if current_stat.st_gid != expected_gid:
                    raise SunshineCloudError(f"application directory is not owned by group {environment_group or environment_user}: {current_path}")
                if current_stat.st_mode & 0o002:
                    raise SunshineCloudError(f"production directory is world writable: {current_path}")
                if (current_stat.st_mode & 0o2070) != 0o2070:
                    raise SunshineCloudError(f"application directory lacks setgid group access: {current_path}")
            elif current_stat.st_mode & 0o022:
                raise SunshineCloudError(f"production directory is group/world writable: {current_path}")
            for name in directories + files:
                entry = current_path / name
                if entry.is_symlink():
                    continue
                entry_stat = entry.stat()
                if service_environment and entry == Path(environment) / "sunshinecloud-runtime.json":
                    if (
                        entry_stat.st_uid != 0
                        or entry_stat.st_gid != 0
                        or (entry_stat.st_mode & 0o777) != 0o640
                        or (entry_stat.st_mode & 0o022)
                    ):
                        raise SunshineCloudError(
                            f"runtime metadata must be root-owned and mode 0640: {entry}"
                        )
                    continue
                if entry_stat.st_uid != expected_uid:
                    raise SunshineCloudError(
                        f"production file is not root-owned: {entry}" if owner_label == "root" else f"production file is not owned by {owner_label}: {entry}"
                    )
                if service_environment:
                    if entry_stat.st_gid != expected_gid:
                        raise SunshineCloudError(f"application file is not owned by group {environment_group or environment_user}: {entry}")
                    if entry_stat.st_mode & 0o002:
                        raise SunshineCloudError(f"production file is world writable: {entry}")
                    required_group_mode = 0o060 | (0o010 if entry_stat.st_mode & 0o100 else 0)
                    if (entry_stat.st_mode & required_group_mode) != required_group_mode:
                        raise SunshineCloudError(f"application file lacks required {environment_group or environment_user} group permissions: {entry}")
                elif entry_stat.st_mode & 0o022:
                    raise SunshineCloudError(f"production file is group/world writable: {entry}")
    if not Path(data).is_dir():
        raise SunshineCloudError(f"persistent data directory is missing: {data}")



_ADMIN_COMMANDS = frozenset({
    "download-model", "init-runtime", "install", "upgrade", "reconfigure", "uninstall",
})
_APPLICATION_COMMANDS = frozenset({
    "start", "stop", "restart", "status", "logs", "health",
})
_READ_ONLY_COMMANDS = frozenset({"list", "version", "doctor"})


def authorize_command(command: str, *, application_installed: bool | None = None) -> None:
    """Enforce the V1 CLI permission matrix at one shared policy boundary."""
    if command in _ADMIN_COMMANDS:
        require_administrator()
        return
    if command == "launch":
        if application_installed is None:
            raise SunshineCloudError("launch authorization requires installation state")
        if application_installed:
            require_application_access()
        else:
            require_administrator()
        return
    if command in _APPLICATION_COMMANDS:
        require_application_access()
        return
    if command in _READ_ONLY_COMMANDS:
        return
    raise SunshineCloudError(f"no permission policy is defined for command: {command}")
