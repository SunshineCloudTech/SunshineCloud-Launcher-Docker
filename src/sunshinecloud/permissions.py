import grp
import os
import pwd
import shutil
from pathlib import Path

from .errors import SunshineCloudError


USE_GROUPS = ("micromamba", "micromamba-admin")
ADMIN_GROUP = "micromamba-admin"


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


def secure_tree(path: Path, group_name: str = "micromamba") -> None:
    path = Path(path)
    if not path.exists() or path.is_symlink():
        raise SunshineCloudError(f"managed tree is missing or is a symbolic link: {path}")
    try:
        group_id = grp.getgrnam(group_name).gr_gid
    except KeyError as exc:
        raise SunshineCloudError(f"required system group does not exist: {group_name}") from exc

    for current, directories, files in os.walk(path, topdown=True, followlinks=False):
        current_path = Path(current)
        os.chown(current_path, 0, group_id)
        os.chmod(current_path, 0o750)
        for directory in tuple(directories):
            entry = current_path / directory
            if entry.is_symlink():
                directories.remove(directory)
                os.chown(entry, 0, group_id, follow_symlinks=False)
            else:
                os.chown(entry, 0, group_id)
                os.chmod(entry, 0o750)
        for filename in files:
            entry = current_path / filename
            if entry.is_symlink():
                os.chown(entry, 0, group_id, follow_symlinks=False)
                continue
            mode = entry.stat(follow_symlinks=False).st_mode
            os.chown(entry, 0, group_id)
            os.chmod(entry, 0o750 if mode & 0o111 else 0o640)


def _merge_existing_path(source: Path, destination: Path) -> None:
    if source.is_dir() and not source.is_symlink() and destination.is_dir() and not destination.is_symlink():
        source_children = list(source.iterdir())
        destination_names = {child.name for child in destination.iterdir()}
        collisions = [child.name for child in source_children if child.name in destination_names]
        if collisions:
            raise SunshineCloudError(
                f"both application and persistent data contain {source.name}/{collisions[0]}; "
                "merge these files manually before reinstalling"
            )
        for child in source_children:
            shutil.move(str(child), str(destination / child.name))
        source.rmdir()
        return
    raise SunshineCloudError(
        f"application data path already exists in both locations: {source} and {destination}"
    )


def prepare_user_data(application: Path, data: Path, username: str) -> None:
    application = Path(application)
    data = Path(data)
    try:
        account = pwd.getpwnam(username)
    except KeyError as exc:
        raise SunshineCloudError(f"application user does not exist: {username}") from exc
    data.mkdir(parents=True, exist_ok=True)
    os.chown(data, account.pw_uid, account.pw_gid)
    os.chmod(data, 0o750)

    persistent_paths = {
        "models": True,
        "outputs": True,
        "embeddings": True,
        "extensions": True,
        "config": True,
        "config.json": False,
        "ui-config.json": False,
        "styles.csv": False,
    }
    for name, is_directory in persistent_paths.items():
        source = application / name
        destination = data / name
        if destination.is_symlink():
            raise SunshineCloudError(f"refusing persistent data symlink: {destination}")
        if source.is_symlink():
            if source.resolve(strict=False) != destination.resolve(strict=False):
                raise SunshineCloudError(f"refusing unexpected application data symlink: {source}")
        elif source.exists() and destination.exists():
            _merge_existing_path(source, destination)
        elif source.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
        elif is_directory:
            destination.mkdir(parents=True, exist_ok=True)

        if not source.is_symlink():
            source.symlink_to(destination, target_is_directory=is_directory)
        if destination.exists():
            os.chown(destination, account.pw_uid, account.pw_gid, follow_symlinks=False)
            if destination.is_dir() and not destination.is_symlink():
                os.chmod(destination, 0o750)
            else:
                os.chmod(destination, 0o640)


def verify_application_permissions(application: Path, environment: Path, data: Path) -> None:
    for managed in (Path(application), Path(environment)):
        if managed.is_symlink():
            raise SunshineCloudError(f"managed production path cannot be a symlink: {managed}")
        for current, directories, files in os.walk(managed, followlinks=False):
            current_path = Path(current)
            current_stat = current_path.stat()
            if current_stat.st_uid != 0:
                raise SunshineCloudError(f"production directory is not root-owned: {current_path}")
            if current_stat.st_mode & 0o022:
                raise SunshineCloudError(f"production directory is group/world writable: {current_path}")
            for name in directories + files:
                entry = current_path / name
                if entry.is_symlink():
                    continue
                entry_stat = entry.stat()
                if entry_stat.st_uid != 0:
                    raise SunshineCloudError(f"production file is not root-owned: {entry}")
                if entry_stat.st_mode & 0o022:
                    raise SunshineCloudError(f"production file is group/world writable: {entry}")
    if not Path(data).is_dir():
        raise SunshineCloudError(f"persistent data directory is missing: {data}")
