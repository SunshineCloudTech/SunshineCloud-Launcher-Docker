"""Re-entrant, cross-process application-scoped lifecycle locks."""
from __future__ import annotations

import fcntl
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


LOCK_DIR = Path("/run/lock")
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
    if not isinstance(application_id, str) or not application_id:
        raise ValueError("application_id must be a non-empty string")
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

        LOCK_DIR.mkdir(parents=True, exist_ok=True)
        lock_path = LOCK_DIR / f"sunshinecloud-{application_id}.lock"
        with lock_path.open("a", encoding="utf-8") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            depths[application_id] = 1
            try:
                yield
            finally:
                depths.pop(application_id, None)
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
