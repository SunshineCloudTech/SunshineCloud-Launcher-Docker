"""Platform Core orchestration for durable application operations."""
from __future__ import annotations

from contextlib import contextmanager
import re
from typing import Callable, Iterator

from .locks import application_lock
from .logging import operation_log


Check = Callable[[], None]
_APPLICATION_ID = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")


class OperationManager:
    """Apply one lock/record/execute/verify lifecycle to mutating operations."""

    def __init__(self, log_context=operation_log, lock_context=application_lock):
        self._log_context = log_context
        self._lock_context = lock_context

    @contextmanager
    def run(
        self,
        application: str,
        operation: str,
        backend: str | None,
        argv: list[str],
        *,
        precondition: Check | None = None,
        postcondition: Check | None = None,
    ) -> Iterator[object]:
        if not isinstance(application, str) or not _APPLICATION_ID.fullmatch(application):
            raise ValueError("application must be a valid lowercase application identifier")
        if not isinstance(operation, str) or not operation:
            raise ValueError("operation must be a non-empty string")
        if not isinstance(argv, list) or not argv or any(not isinstance(item, str) for item in argv):
            raise ValueError("argv must be a non-empty list of strings")

        with self._lock_context(application):
            if precondition is not None:
                precondition()
            with self._log_context(application, operation, backend, argv) as log_path:
                yield log_path
                if postcondition is not None:
                    postcondition()
