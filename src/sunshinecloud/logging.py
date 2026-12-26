import grp
import json
import logging
import os
import re
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .operations import OperationOutcome, OperationState, monotonic_seconds, utc_now


LOG_DIR = Path("/var/log/sunshinecloud")
OPERATIONS_DIR = LOG_DIR / "operations"
_SECRET_FLAG = re.compile(r"(?i)^--(?:password|token|api[-_]?key|api[-_]?token|apikey|client[-_]?secret|secret|access[-_]?token|refresh[-_]?token)$")
_INLINE_SECRET = re.compile(
    r"(?i)(--(?:password|token|api[-_]?key|api[-_]?token|apikey|client[-_]?secret|secret|access[-_]?token|refresh[-_]?token)=)([^\s]+)"
)
_URL_CREDENTIALS = re.compile(r"(?i)(https?://)[^/@\s]+@")
_BEARER = re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+")


_STRUCTURED_SECRET = re.compile(
    r"""(?i)(["']?(?:password|token|access[_-]?token|refresh[_-]?token|api[_-]?key|client[_-]?secret|secret)["']?\s*[:=]\s*["']?)([^"'\s,}]+)"""
)


def redact_text(value: str) -> str:
    value = _INLINE_SECRET.sub(r"\1<redacted>", str(value))
    value = _STRUCTURED_SECRET.sub(r"\1<redacted>", value)
    value = _URL_CREDENTIALS.sub(r"\1<redacted>@", value)
    value = _BEARER.sub(r"\1<redacted>", value)
    return value


def configure_logging(verbose: bool = False, level: str | None = None) -> logging.Logger:
    level_name = "DEBUG" if verbose else (level or "INFO")
    if level_name not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ValueError(f"unsupported logging level: {level_name}")
    level_value = getattr(logging, level_name)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger("sunshinecloud")
    root.setLevel(level_value)
    root.handlers.clear()
    root.addHandler(handler)
    return root


def redact_command(command: list[str]) -> list[str]:
    """Redact common credentials in both split and --option=value forms."""
    redacted = []
    hide_next = False
    for raw_value in command:
        value = str(raw_value)
        if hide_next:
            redacted.append("<redacted>")
            hide_next = False
            continue
        if _SECRET_FLAG.fullmatch(value):
            redacted.append(value)
            hide_next = True
            continue
        value = redact_text(value)
        redacted.append(value)
    return redacted



def _write_operation_outcome(path: Path, outcome: OperationOutcome) -> None:
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(outcome.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    try:
        group_id = grp.getgrnam("micromamba").gr_gid
        os.chown(temporary, 0, group_id)
    except (KeyError, PermissionError):
        pass
    os.chmod(temporary, 0o640)
    os.replace(temporary, path)


@contextmanager
def operation_log(application: str, operation: str, backend: str | None, argv: list[str]):
    """Persist a transcript and machine-readable terminal outcome for an operation."""
    OPERATIONS_DIR.mkdir(parents=True, exist_ok=True, mode=0o750)
    if OPERATIONS_DIR.is_symlink() or not OPERATIONS_DIR.is_dir():
        raise RuntimeError(f"unsafe operation log directory: {OPERATIONS_DIR}")
    try:
        group_id = grp.getgrnam("micromamba").gr_gid
        os.chown(OPERATIONS_DIR, 0, group_id)
    except (KeyError, PermissionError):
        pass
    os.chmod(OPERATIONS_DIR, 0o750)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    operation_id = uuid.uuid4().hex
    filename = f"{application}-{operation}-{timestamp}-{os.getpid()}-{operation_id[:8]}.log"
    path = OPERATIONS_DIR / filename
    outcome_path = path.with_suffix(".json")
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o640)
    os.close(descriptor)
    started_at = utc_now()
    started_clock = monotonic_seconds()
    state = OperationState.RUNNING
    error_type = None
    error_message = None
    _write_operation_outcome(
        outcome_path,
        OperationOutcome(
            operation_id=operation_id,
            application=application,
            operation=operation,
            state=state,
            started_at=started_at,
        ),
    )
    try:
        try:
            group_id = grp.getgrnam("micromamba").gr_gid
            os.chown(path, 0, group_id)
        except (KeyError, PermissionError):
            pass
        os.chmod(path, 0o640)
        handler = logging.FileHandler(path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger = logging.getLogger("sunshinecloud")
        logger.addHandler(handler)
        logger.info("===== SunshineCloud operation started =====")
        logger.info("operation_id=%s application=%s operation=%s backend=%s",
                    operation_id, application, operation, backend or "n/a")
        logger.info("argv=%s", " ".join(redact_command(argv)))
        logger.info("log_file=%s", path)
        try:
            yield path
        except (KeyboardInterrupt, SystemExit) as exc:
            state = OperationState.CANCELLED
            error_type = type(exc).__name__
            error_message = redact_text(str(exc)) or "operation interrupted"
            logger.error("operation cancelled (%s): %s", error_type, error_message)
            raise
        except BaseException as exc:
            state = OperationState.FAILED
            error_type = type(exc).__name__
            error_message = redact_text(str(exc))
            logger.error("operation failed (%s): %s", error_type, error_message)
            raise
        else:
            state = OperationState.SUCCEEDED
            logger.info("operation completed successfully")
        finally:
            logger.info("operation state=%s", state.value)
            logger.info("===== SunshineCloud operation finished =====")
            handler.flush()
            logger.removeHandler(handler)
            handler.close()
    except BaseException as exc:
        if state == OperationState.RUNNING:
            state = OperationState.FAILED
            error_type = type(exc).__name__
            error_message = redact_text(str(exc))
        if path.exists() and path.stat().st_size == 0:
            path.unlink(missing_ok=True)
        raise
    finally:
        outcome = OperationOutcome(
            operation_id=operation_id,
            application=application,
            operation=operation,
            state=state,
            started_at=started_at,
            finished_at=utc_now(),
            duration_seconds=round(monotonic_seconds() - started_clock, 6),
            error_type=error_type,
            error_message=error_message,
        )
        _write_operation_outcome(outcome_path, outcome)


def read_operation_logs(application: str, lines: int = 200, *, list_only: bool = False) -> str:
    if lines < 1:
        raise ValueError("log line count must be positive")
    if OPERATIONS_DIR.is_symlink() or not OPERATIONS_DIR.is_dir():
        raise FileNotFoundError(f"operation log directory not found: {OPERATIONS_DIR}")
    paths = sorted(OPERATIONS_DIR.glob(f"{application}-*.log"), key=lambda item: item.stat().st_mtime, reverse=True)
    if list_only:
        return "\n".join(str(path) for path in paths) or "No operation logs found."
    if not paths:
        raise FileNotFoundError(f"no operation logs found for {application} in {OPERATIONS_DIR}")
    content = paths[0].read_text(encoding="utf-8", errors="replace").splitlines()
    outcome_path = paths[0].with_suffix(".json")
    outcome_summary = ""
    if outcome_path.is_file() and not outcome_path.is_symlink():
        try:
            outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
            outcome_summary = f"\nStructured outcome: {outcome.get('state', 'unknown')}"
        except (OSError, json.JSONDecodeError):
            outcome_summary = "\nStructured outcome: unavailable (invalid metadata)"
    return f"Latest operation log: {paths[0]}{outcome_summary}\n" + "\n".join(content[-lines:])
