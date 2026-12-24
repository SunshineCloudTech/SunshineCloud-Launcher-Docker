import grp
import logging
import os
import re
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


LOG_DIR = Path("/var/log/sunshinecloud")
OPERATIONS_DIR = LOG_DIR / "operations"


def configure_logging(verbose: bool = False) -> logging.Logger:
    level = logging.DEBUG if verbose else logging.INFO
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger("sunshinecloud")
    root.setLevel(level)
    root.handlers.clear()
    root.addHandler(handler)
    return root


def redact_command(command: list[str]) -> list[str]:
    """Remove common inline credentials before a command is written to logs."""
    redacted = []
    hide_next = False
    for value in command:
        if hide_next:
            redacted.append("<redacted>")
            hide_next = False
            continue
        if value.lower() in ("--password", "--token", "--api-key", "--apikey", "--secret"):
            redacted.append(value)
            hide_next = True
            continue
        value = re.sub(
            r"(https?://)[^/@\\s]+:[^/@\\s]+@",
            r"\\1<redacted>@",
            str(value),
            flags=re.IGNORECASE,
        )
        redacted.append(value)
    return redacted


@contextmanager
def operation_log(application: str, operation: str, backend: str | None, argv: list[str]):
    """Persist a complete administrative operation transcript under /var/log."""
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
    filename = f"{application}-{operation}-{timestamp}-{os.getpid()}-{uuid.uuid4().hex[:8]}.log"
    path = OPERATIONS_DIR / filename
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o640)
    os.close(descriptor)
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
        logger.info("application=%s operation=%s backend=%s", application, operation, backend or "n/a")
        logger.info("argv=%s", " ".join(redact_command(argv)))
        logger.info("log_file=%s", path)
        try:
            yield path
        except BaseException:
            logger.exception("operation failed")
            raise
        else:
            logger.info("operation completed successfully")
        finally:
            logger.info("===== SunshineCloud operation finished =====")
            handler.flush()
            logger.removeHandler(handler)
            handler.close()
    except BaseException:
        if path.exists() and path.stat().st_size == 0:
            path.unlink(missing_ok=True)
        raise


def read_operation_logs(application: str, lines: int = 200, *, list_only: bool = False) -> str:
    if lines < 1:
        raise ValueError("log line count must be positive")
    if OPERATIONS_DIR.is_symlink() or not OPERATIONS_DIR.is_dir():
        raise FileNotFoundError(f"operation log directory not found: {OPERATIONS_DIR}")
    paths = sorted(OPERATIONS_DIR.glob(f"{application}-*.log"), key=lambda item: item.stat().st_mtime, reverse=True)
    if list_only:
        return "\\n".join(str(path) for path in paths) or "No operation logs found."
    if not paths:
        raise FileNotFoundError(f"no operation logs found for {application} in {OPERATIONS_DIR}")
    content = paths[0].read_text(encoding="utf-8", errors="replace").splitlines()
    return f"Latest operation log: {paths[0]}\\n" + "\\n".join(content[-lines:])
