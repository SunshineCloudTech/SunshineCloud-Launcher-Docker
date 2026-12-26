"""Re-entrant, cross-process application-scoped lifecycle locks."""
from __future__ import annotations

import fcntl
import grp
import os
import re
import stat
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


LOCK_DIR = Path("/run/lock/sunshinecloud")
_APPLICATION_ID = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
_registry_guard = threading.Lock()
_locks: dict[str, threading.RLock] = {}
_local = threading.local()


def _thread_lock(application_id: str) -> threading.RLock:
    with _registry_guard:
        return _locks.setdefault(application_id, threading.RLock())


@contextmanager
def application_lock(application_id: str) -> Iterator[None]:
    """Serialize one application's operations across threads and processes.

    The lock directory is provisioned by the Debian package as root:micromamba
    with sticky+setgid group access. Keeping locks in /run avoids coupling lock
    lifetime to application data (which may be explicitly purged on uninstall).
    """
    if not isinstance(application_id, str) or not _APPLICATION_ID.fullmatch(application_id):
        raise ValueError("application_id must be a valid lowercase application identifier")
    lock = _thread_lock(application_id)
    with lock:
        depths = getattr(_local, "depths", None)
        if depths is None:
            depths = {}
            _local.depths = depths
        depth = depths.get(application_id, 0)
        if depth:
            depths[application_id] = depth + 1
            try:
                yield
            finally:
                depths[application_id] -= 1
            return

        if LOCK_DIR.is_symlink() or not LOCK_DIR.is_dir():
            raise RuntimeError(f"unsafe or missing application lock directory: {LOCK_DIR}")
        directory_stat = LOCK_DIR.stat(follow_symlinks=False)
        group_id = grp.getgrnam("micromamba").gr_gid
        directory_mode = stat.S_IMODE(directory_stat.st_mode)
        if (
            directory_stat.st_uid != 0
            or directory_stat.st_gid != group_id
            or (directory_mode & 0o3770) != 0o3770
            or directory_mode & 0o0007
        ):
            raise RuntimeError(f"application lock directory has unsafe ownership or mode: {LOCK_DIR}")

        lock_path = LOCK_DIR / f"{application_id}.lock"
        flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        created = False
        try:
            descriptor = os.open(lock_path, flags | os.O_CREAT | os.O_EXCL, 0o660)
            created = True
        except FileExistsError:
            descriptor = os.open(lock_path, flags)
        try:
            metadata = os.fstat(descriptor)
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_nlink != 1
                or metadata.st_gid != group_id
            ):
                raise RuntimeError(f"application lock file is unsafe: {lock_path}")
            if created:
                os.fchmod(descriptor, 0o660)
            elif not metadata.st_mode & stat.S_IWGRP:
                raise RuntimeError(f"application lock file is not group-writable: {lock_path}")
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            depths[application_id] = 1
            try:
                yield
            finally:
                depths.pop(application_id, None)
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)
