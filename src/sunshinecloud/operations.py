"""Structured outcomes for platform-managed application operations."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any
import time


class OperationState(str, Enum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class OperationOutcome:
    operation_id: str
    application: str
    operation: str
    state: OperationState
    started_at: str
    finished_at: str | None = None
    duration_seconds: float | None = None
    error_type: str | None = None
    error_message: str | None = None
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["state"] = self.state.value
        return data


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def monotonic_seconds() -> float:
    return time.monotonic()
