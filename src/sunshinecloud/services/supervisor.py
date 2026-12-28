import configparser
import logging
import grp
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Callable
from pathlib import Path

from ..errors import SunshineCloudError
from ..manifest import Manifest
from ..logging import redact_command
from .config_transaction import FileSnapshot, apply_files, capture_files, restore_files


CONFIG_DIR = Path("/etc/supervisor/conf.d")
MAIN_CONFIG = Path("/etc/supervisor/supervisord.conf")
LOG_DIR = Path("/var/log/sunshinecloud")
SUPERVISORCTL = "/usr/bin/supervisorctl"
SUPERVISORD = "/usr/bin/supervisord"
_NO_CHANGES = "no config updates to processes"
_REREAD_LINE = re.compile(r"^([^:]+): (available|changed|disappeared)$")


def render_config(manifest: Manifest, *, autostart: bool = True) -> str:
    return (
        f"[program:{manifest.supervisor_program}]\n"
        f"command=/usr/bin/sunshinecloud-internal-run {manifest.id}\n"
        f"directory={manifest.application_path}\n"
        f"user={manifest.user}\n"
        "umask=027\n"
        f"autostart={'true' if autostart else 'false'}\n"
        "autorestart=unexpected\n"
        "startsecs=30\n"
        "stopwaitsecs=60\n"
        "stopsignal=TERM\n"
        "stopasgroup=true\n"
        "killasgroup=true\n"
        f'environment=HOME="{manifest.data_path}",XDG_CACHE_HOME="{manifest.data_path}/.cache"\n'
        "redirect_stderr=true\n"
        f"stdout_logfile={LOG_DIR / (manifest.id + '.log')}\n"
        "stdout_logfile_maxbytes=50MB\n"
        "stdout_logfile_backups=5\n"
    )


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    logger = logging.getLogger("sunshinecloud.supervisor")
    logger.info("$ %s", " ".join(redact_command(command)))
    try:
        result = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        output = _output(result)
        if output:
            logger.info("service command output:\n%s", output)
        logger.info("service command exit code: %s", result.returncode)
        return result
    except FileNotFoundError as exc:
        logger.exception("service command executable was not found")
        raise SunshineCloudError(f"required service command not found: {command[0]}") from exc
    except OSError as exc:
        logger.exception("service command could not be executed")
        raise SunshineCloudError(
            f"could not execute service command {' '.join(redact_command(command))}: {exc}"
        ) from exc


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return "\n".join(part.strip() for part in (result.stdout, result.stderr) if part and part.strip())


def _is_stopped_status_result(
    program: str, result: subprocess.CompletedProcess[str]
) -> bool:
    """Recognize Supervisor's exit-code-3 response for this exact stopped program."""
    if result.returncode != 3 or (result.stderr or "").strip():
        return False
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    if not lines:
        return False
    expected = re.compile(
        rf"{re.escape(program)}(?::[A-Za-z0-9_.-]+)?[ \t]+STOPPED(?:[ \t].*)?"
    )
    return all(expected.fullmatch(line) is not None for line in lines)


def _execute(command: list[str], *, stopped_program: str | None = None) -> str:
    result = _run(command)
    if result.returncode:
        if stopped_program is not None and _is_stopped_status_result(stopped_program, result):
            return _output(result)
        details = []
        if result.stdout and result.stdout.strip():
            details.append(f"stdout:\n{result.stdout.rstrip()}")
        if result.stderr and result.stderr.strip():
            details.append(f"stderr:\n{result.stderr.rstrip()}")
        output = "\n".join(details) or "(no command output)"
        raise SunshineCloudError(
            f"service command failed (exit code {result.returncode}; "
            f"{' '.join(command)}):\n{output}"
        )
    return _output(result)


def _main_config_parser() -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser()
    try:
        with MAIN_CONFIG.open(encoding="utf-8") as stream:
            parser.read_file(stream)
    except (OSError, configparser.Error) as exc:
        raise SunshineCloudError(f"could not parse Supervisor main configuration {MAIN_CONFIG}: {exc}") from exc
    return parser


def _path_from_config(value: str, default: Path) -> Path:
    expanded = value.replace("%(here)s", str(MAIN_CONFIG.parent)).strip()
    return Path(os.path.expandvars(expanded)) if expanded else default


def _require_root() -> None:
    if os.geteuid() != 0:
        raise SunshineCloudError(
            "Supervisor configuration management requires root; use the "
            "sunshinecloud-admin entrypoint"
        )


def _supervisor_process_is_alive() -> bool:
    try:
        parser = _main_config_parser()
    except SunshineCloudError:
        return False
    pid_path = _path_from_config(
        parser.get("supervisord", "pidfile", fallback="/var/run/supervisord.pid"),
        Path("/var/run/supervisord.pid"),
    )
    try:
        pid = int(pid_path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        pid = None
    if pid is not None:
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except ProcessLookupError:
            pass
    socket_path = parser.get("unix_http_server", "file", fallback="").strip()
    if socket_path:
        return _path_from_config(socket_path, Path(socket_path)).exists()
    return False


def _detect_service_manager() -> str | None:
    """Detect OpenRC or SysVinit from PID 1 and the corresponding service interface."""
    try:
        pid1_comm = Path("/proc/1/comm").read_text(encoding="ascii").strip().lower()
    except OSError:
        pid1_comm = ""
    try:
        pid1_exe = Path("/proc/1/exe").resolve().name.lower()
    except OSError:
        pid1_exe = ""

    # OpenRC can provide compatibility with traditional /etc/init.d scripts,
    # so prefer its native interface when OpenRC itself is PID 1.
    openrc_pid1 = "openrc" in pid1_comm or "openrc" in pid1_exe
    if openrc_pid1 and shutil.which("rc-service") and Path("/run/openrc").exists():
        return "openrc"

    # Do not infer SysVinit merely from the presence of the 'service' wrapper.
    # Require an init-style PID 1 and the Supervisor init script.
    sysvinit_pid1 = pid1_comm in {"init", "sysvinit"} or pid1_exe in {"init", "sysvinit"}
    if (
        sysvinit_pid1
        and Path("/etc/init.d/supervisor").is_file()
        and shutil.which("service")
    ):
        return "sysvinit"
    return None


def _start_supervisor_service() -> bool:
    """Start Supervisor through OpenRC or SysVinit; never daemonize it ourselves."""
    manager = _detect_service_manager()
    if manager is None:
        logging.getLogger("sunshinecloud.supervisor").info(
            "no supported init system detected; leaving Supervisor lifecycle to the container entrypoint"
        )
        return False

    if manager == "openrc":
        executable = shutil.which("rc-service")
        command = [executable, "supervisor", "start"] if executable else []
    elif manager == "sysvinit":
        executable = shutil.which("service")
        command = [executable, "supervisor", "start"] if executable else []
    else:
        raise SunshineCloudError(f"unsupported service manager: {manager}")

    if not command:
        raise SunshineCloudError(
            f"{manager} was detected but its service control command is unavailable"
        )

    logger = logging.getLogger("sunshinecloud.supervisor")
    logger.info("starting Supervisor through %s", manager)
    _execute(command)

    pid_command = [SUPERVISORCTL, "-c", str(MAIN_CONFIG), "pid"]
    for attempt in range(20):
        result = _run(pid_command)
        if result.returncode == 0:
            if (result.stdout or "").strip().isdigit():
                logger.info("Supervisor RPC became available after %s startup check(s)", attempt + 1)
                return True
            raise SunshineCloudError(
                f"Supervisor RPC returned an invalid pid after {manager} startup: "
                f"{_output(result) or '(empty response)'}"
            )
        time.sleep(0.5)

    raise SunshineCloudError(
        f"{manager} reported Supervisor started, but its RPC interface did not become available: "
        f"{_output(result) or f'exit code {result.returncode}'}"
    )


def _parse_reread_output(output: str) -> dict[str, str]:
    changes: dict[str, str] = {}
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if len(lines) == 1 and lines[0].lower() == _NO_CHANGES:
        return changes
    if not lines:
        raise SunshineCloudError("Supervisor reread succeeded without reporting configuration state")
    for line in lines:
        match = _REREAD_LINE.fullmatch(line)
        if not match:
            raise SunshineCloudError(f"unrecognized Supervisor reread response: {line}")
        changes[match.group(1)] = match.group(2)
    return changes


def _validate_isolated() -> None:
    if not Path(SUPERVISORD).is_file():
        raise SunshineCloudError("supervisord is not installed")
    parser = _main_config_parser()
    with tempfile.TemporaryDirectory(prefix="sunshinecloud-supervisor-check-") as directory:
        temporary_dir = Path(directory)
        socket_path = temporary_dir / "supervisor.sock"
        for section in parser.sections():
            for key, value in parser.items(section, raw=True):
                if key != "files":
                    parser.set(
                        section,
                        key,
                        value.replace("%(here)s", str(MAIN_CONFIG.parent)),
                    )
        if not parser.has_section("unix_http_server"):
            parser.add_section("unix_http_server")
        parser.set("unix_http_server", "file", str(socket_path))
        parser.set("unix_http_server", "chmod", "0700")
        if not parser.has_section("supervisord"):
            parser.add_section("supervisord")
        parser.set("supervisord", "logfile", str(temporary_dir / "supervisord.log"))
        parser.set("supervisord", "pidfile", str(temporary_dir / "supervisord.pid"))
        parser.set("supervisord", "childlogdir", str(temporary_dir / "childlogs"))
        (temporary_dir / "childlogs").mkdir()
        if not parser.has_section("supervisorctl"):
            parser.add_section("supervisorctl")
        parser.set("supervisorctl", "serverurl", f"unix://{socket_path}")
        if parser.has_section("include"):
            include_files = parser.get("include", "files", fallback="", raw=True)
            patterns = []
            for pattern in include_files.split():
                expanded = pattern.replace("%(here)s", str(MAIN_CONFIG.parent))
                path = Path(expanded)
                patterns.append(str(path if path.is_absolute() else MAIN_CONFIG.parent / path))
            if patterns:
                parser.set("include", "files", " ".join(patterns))
        temporary_config = temporary_dir / "supervisord.conf"
        with temporary_config.open("w", encoding="utf-8") as stream:
            parser.write(stream)
        _execute([SUPERVISORD, "-t", "-c", str(temporary_config)])


class _SupervisorConfigActivation:
    def __init__(
        self,
        program: str,
        expected_present: bool,
        config_path: Path | None = None,
        allow_inactive: bool = False,
    ):
        self.program = program
        self.expected_present = expected_present
        self.config_path = config_path
        self.allow_inactive = allow_inactive
        self.manager_running = False
        self.changes: dict[str, str] = {}

    def validate(self) -> None:
        if self.config_path is not None:
            self.expected_present = self.config_path.is_file()
        if not Path(SUPERVISORCTL).is_file():
            raise SunshineCloudError("supervisorctl is not installed")
        if not MAIN_CONFIG.is_file():
            raise SunshineCloudError(
                f"Supervisor main configuration is missing: {MAIN_CONFIG}"
            )
        _require_root()

        result = _run([SUPERVISORCTL, "-c", str(MAIN_CONFIG), "pid"])
        if result.returncode == 0:
            if not (result.stdout or "").strip().isdigit():
                raise SunshineCloudError(
                    f"Supervisor RPC returned an invalid pid: {_output(result) or '(empty)'}"
                )
            self.manager_running = True
            reread = _execute([SUPERVISORCTL, "-c", str(MAIN_CONFIG), "reread"])
            self.changes = _parse_reread_output(reread)
            return

        if _supervisor_process_is_alive():
            output = _output(result) or "(no command output)"
            raise SunshineCloudError(
                "Supervisor appears to be running, but its RPC interface is "
                f"unavailable (exit code {result.returncode}): {output}"
            )
        if _start_supervisor_service():
            self.manager_running = True
            reread = _execute([SUPERVISORCTL, "-c", str(MAIN_CONFIG), "reread"])
            self.changes = _parse_reread_output(reread)
            return

        self.manager_running = False
        self.changes = {}
        _validate_isolated()

    def activate(self) -> None:
        if not self.manager_running:
            if self.expected_present and not self.allow_inactive:
                raise SunshineCloudError(
                    "Supervisor is not running; configuration passed isolated validation "
                    "but could not be activated"
                )
            return

        state = self.changes.get(self.program)
        if self.expected_present:
            if state == "disappeared":
                raise SunshineCloudError(
                    f"Supervisor reread reports the required program {self.program} disappeared"
                )
            if state in ("available", "changed"):
                _execute([
                    SUPERVISORCTL, "-c", str(MAIN_CONFIG), "update", self.program
                ])
            self._verify_program_present()
            return

        if state in ("available", "changed"):
            raise SunshineCloudError(
                f"Supervisor reread reports unexpected {state} program {self.program}"
            )
        if state == "disappeared":
            _execute([SUPERVISORCTL, "-c", str(MAIN_CONFIG), "update", self.program])
        self._verify_program_absent()

    def _verify_program_present(self) -> None:
        command = [SUPERVISORCTL, "-c", str(MAIN_CONFIG), "status", self.program]
        result = _run(command)
        output = _output(result)
        if result.returncode and not _is_stopped_status_result(self.program, result):
            raise SunshineCloudError(
                f"Supervisor did not load program {self.program} "
                f"(exit code {result.returncode}): {output or '(no command output)'}"
            )
        if not output or not any(
            line.split(maxsplit=1)[0] == self.program for line in output.splitlines()
        ):
            raise SunshineCloudError(
                f"Supervisor status did not confirm program {self.program}: "
                f"{output or '(empty response)'}"
            )

    def _verify_program_absent(self) -> None:
        command = [SUPERVISORCTL, "-c", str(MAIN_CONFIG), "status", self.program]
        result = _run(command)
        output = _output(result)
        if result.returncode and "no such process" in output.lower():
            return
        if result.returncode:
            raise SunshineCloudError(
                f"could not verify removal of Supervisor program {self.program} "
                f"(exit code {result.returncode}): {output or '(no command output)'}"
            )
        raise SunshineCloudError(
            f"Supervisor still reports removed program {self.program}: "
            f"{output or '(empty response)'}"
        )


def manager_is_running() -> bool:
    """Return whether the configured Supervisor manager is reachable."""
    if not Path(SUPERVISORCTL).is_file() or not MAIN_CONFIG.is_file():
        return False
    result = _run([SUPERVISORCTL, "-c", str(MAIN_CONFIG), "pid"])
    if result.returncode == 0:
        if not (result.stdout or "").strip().isdigit():
            raise SunshineCloudError(
                f"Supervisor RPC returned an invalid pid: {_output(result) or '(empty)'}"
            )
        return True
    if _supervisor_process_is_alive():
        raise SunshineCloudError(
            "Supervisor appears to be running, but its RPC interface is unavailable: "
            + (_output(result) or "(no command output)")
        )
    return False


def validate_config() -> None:
    if not Path(SUPERVISORD).is_file():
        raise SunshineCloudError("supervisord is not installed")
    activation = _SupervisorConfigActivation("", expected_present=False)
    activation.validate()


def reload_supervisor(program: str, expected_present: bool = True) -> None:
    activation = _SupervisorConfigActivation(program, expected_present)
    activation.validate()
    activation.activate()


def generate_config_for_lifecycle(
    manifest: Manifest, *, allow_inactive: bool = False, autostart: bool = True
) -> Path | None:
    """Defer config writes to the privileged internal lifecycle helper."""
    if os.geteuid() != 0:
        return None
    return generate_config(manifest, allow_inactive=allow_inactive, autostart=autostart)


def generate_config(
    manifest: Manifest, *, allow_inactive: bool = False, autostart: bool = True
) -> Path:
    _require_root()
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chown(LOG_DIR, 0, grp.getgrnam("micromamba").gr_gid)
        os.chmod(LOG_DIR, 0o750)
    except KeyError as exc:
        raise SunshineCloudError("micromamba group is missing; reinstall SunshineCloud core") from exc
    path = CONFIG_DIR / f"{manifest.supervisor_program}.conf"
    activation = _SupervisorConfigActivation(
        manifest.supervisor_program,
        expected_present=True,
        config_path=path,
        allow_inactive=allow_inactive,
    )
    apply_files(
        {path: render_config(manifest, autostart=autostart).encode("utf-8")},
        activation.validate,
        activation.activate,
    )
    return path


def config_snapshot(manifest: Manifest) -> FileSnapshot:
    return capture_files([CONFIG_DIR / f"{manifest.supervisor_program}.conf"])


def restore_config(manifest: Manifest, snapshot: FileSnapshot) -> None:
    _require_root()
    config_path = CONFIG_DIR / f"{manifest.supervisor_program}.conf"
    activation = _SupervisorConfigActivation(
        manifest.supervisor_program,
        expected_present=snapshot.get(config_path) is not None,
        config_path=config_path,
    )
    restore_files(snapshot, activation.validate, activation.activate)


def remove_config(manifest: Manifest) -> None:
    _require_root()
    path = CONFIG_DIR / f"{manifest.supervisor_program}.conf"
    if not path.exists():
        return
    activation = _SupervisorConfigActivation(
        manifest.supervisor_program,
        expected_present=False,
        config_path=path,
    )
    apply_files({path: None}, activation.validate, activation.activate)


def control(program: str, action: str, application_id: str) -> str:
    if action not in ("start", "stop", "restart", "status"):
        raise SunshineCloudError(f"unsupported Supervisor action: {action}")
    if os.geteuid() == 0:
        command = [SUPERVISORCTL, "-c", str(MAIN_CONFIG), action, program]
    else:
        if shutil.which("sudo") is None:
            raise SunshineCloudError("sudo is required for restricted Supervisor control")
        command = [
            "sudo", "-n", "/usr/bin/sunshinecloud-internal-supervisor",
            application_id, action,
        ]
    return _execute(command, stopped_program=program if action == "status" else None)

def wait_for_running_healthcheck(
    program: str,
    application_id: str,
    healthcheck: Callable[[], bool],
    *,
    timeout: float = 180,
    interval: float = 2,
) -> bool:
    """Wait until Supervisor reports RUNNING and the application's HTTP check passes.

    Supervisor intentionally keeps processes in STARTING for startsecs=30 even
    when their HTTP endpoint is already responding. Treating that transient
    state as unhealthy makes the CLI start postcondition race Supervisor.
    """
    if timeout <= 0 or interval <= 0:
        raise ValueError("timeout and interval must be positive")
    deadline = time.monotonic() + timeout
    while True:
        try:
            status = control(program, "status", application_id)
        except SunshineCloudError as exc:
            message = str(exc).lower()
            if "no such process" in message or "no such program" in message:
                return False
            status = ""

        if re.search(r"\bRUNNING\b", status):
            if healthcheck():
                return True
        elif re.search(r"\b(?:STOPPED|EXITED|FATAL|BACKOFF)\b", status):
            return False

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(interval, remaining))


