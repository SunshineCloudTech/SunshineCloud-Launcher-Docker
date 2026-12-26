"""Re-entrant, cross-process application-scoped lifecycle locks."""
from __future__ import annotations

import fcntl
import os
import re
import stat
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


LOCK_DIR = Path("/run/lock")
APPLICATION_DATA_ROOT = Path("/var/lib/sunshinecloud")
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

    Nested acquisition by the same thread is safe. This matters while the
    Platform Core orchestrates an operation whose adapter still protects an
    internal critical section with the same application lock.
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

        if application_id == "core":
            lock_directory = LOCK_DIR
            lock_directory.mkdir(parents=True, exist_ok=True)
        else:
            # Application commands run as their service user, not root. Keep
            # their lock inside the already provisioned, app-owned data root.
            lock_directory = APPLICATION_DATA_ROOT / application_id
        if lock_directory.is_symlink() or not lock_directory.is_dir():
            raise RuntimeError(f"unsafe or missing application lock directory: {lock_directory}")
        lock_path = lock_directory / ".sunshinecloud-operation.lock"
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(lock_path, flags, 0o600)
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode):
                raise RuntimeError(f"application lock is not a regular file: {lock_path}")
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            depths[application_id] = 1
            try:
                yield
            finally:
                depths.pop(application_id, None)
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)
