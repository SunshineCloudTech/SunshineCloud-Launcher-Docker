import grp
import os
import shutil
import subprocess
from pathlib import Path

from ..errors import SunshineCloudError
from ..manifest import Manifest
from .config_transaction import FileSnapshot, apply_files, capture_files, restore_files


CONFIG_DIR = Path("/etc/supervisor/conf.d")
MAIN_CONFIG = Path("/etc/supervisor/supervisord.conf")
LOG_DIR = Path("/var/log/sunshinecloud")
SUPERVISORCTL = "/usr/bin/supervisorctl"
SUPERVISORD = "/usr/bin/supervisord"


def render_config(manifest: Manifest) -> str:
    return (
        f"[program:{manifest.supervisor_program}]\n"
        f"command=/usr/bin/sunshinecloud-internal-run {manifest.id}\n"
        f"directory={manifest.application_path}\n"
        f"user={manifest.user}\n"
        "umask=027\n"
        "autostart=true\n"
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


def _execute(command: list[str]) -> str:
    try:
        result = subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=True,
        )
        return result.stdout.strip()
    except FileNotFoundError as exc:
        raise SunshineCloudError(f"required service command not found: {command[0]}") from exc
    except subprocess.CalledProcessError as exc:
        raise SunshineCloudError(
            f"service command failed ({' '.join(command)}):\n{exc.stdout.rstrip()}"
        ) from exc


def validate_config() -> None:
    if not Path(SUPERVISORD).is_file() or not MAIN_CONFIG.is_file():
        raise SunshineCloudError("Supervisor is not installed or its main configuration is missing")
    _execute([SUPERVISORD, "-t", "-c", str(MAIN_CONFIG)])


def reload_supervisor() -> None:
    if not Path(SUPERVISORCTL).is_file():
        raise SunshineCloudError("supervisorctl is not installed")
    _execute([SUPERVISORCTL, "reread"])
    _execute([SUPERVISORCTL, "update"])


def generate_config(manifest: Manifest) -> Path:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chown(LOG_DIR, 0, grp.getgrnam("micromamba").gr_gid)
        os.chmod(LOG_DIR, 0o750)
    except KeyError as exc:
        raise SunshineCloudError("micromamba group is missing; reinstall SunshineCloud core") from exc
    path = CONFIG_DIR / f"{manifest.supervisor_program}.conf"
    apply_files(
        {path: render_config(manifest).encode("utf-8")},
        validate_config,
        reload_supervisor,
    )
    return path


def config_snapshot(manifest: Manifest) -> FileSnapshot:
    return capture_files([CONFIG_DIR / f"{manifest.supervisor_program}.conf"])


def restore_config(manifest: Manifest, snapshot: FileSnapshot) -> None:
    restore_files(snapshot, validate_config, reload_supervisor)


def remove_config(manifest: Manifest) -> None:
    path = CONFIG_DIR / f"{manifest.supervisor_program}.conf"
    if not path.exists():
        return
    apply_files({path: None}, validate_config, reload_supervisor)


def control(program: str, action: str, application_id: str) -> str:
    if action not in ("start", "stop", "restart", "status"):
        raise SunshineCloudError(f"unsupported Supervisor action: {action}")
    if os.geteuid() == 0:
        return _execute([SUPERVISORCTL, action, program])
    if shutil.which("sudo") is None:
        raise SunshineCloudError("sudo is required for restricted Supervisor control")
    return _execute([
        "sudo", "-n", "/usr/bin/sunshinecloud-internal-supervisor",
        application_id, action,
    ])
