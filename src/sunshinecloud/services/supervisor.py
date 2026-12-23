import subprocess
from pathlib import Path

from ..errors import SunshineCloudError
from ..manifest import Manifest


CONFIG_DIR = Path("/etc/supervisor/conf.d")
LOG_DIR = Path("/var/log/sunshinecloud")


def generate_config(manifest: Manifest) -> Path:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = CONFIG_DIR / f"{manifest.supervisor_program}.conf"
    content = (
        f"[program:{manifest.supervisor_program}]\n"
        "command=/usr/bin/sunshinecloud-internal-run %s\n"
        f"directory={manifest.application_path}\n"
        f"user={manifest.user}\n"
        "autostart=true\n"
        "autorestart=unexpected\n"
        "startsecs=30\n"
        "stopwaitsecs=60\n"
        "stopsignal=TERM\n"
        "stopasgroup=true\n"
        "killasgroup=true\n"
        "redirect_stderr=true\n"
        f"stdout_logfile={LOG_DIR / (manifest.id + '.log')}\n"
        "stdout_logfile_maxbytes=50MB\n"
        "stdout_logfile_backups=5\n"
    ) % manifest.id
    path.write_text(content, encoding="utf-8")
    return path


def remove_config(manifest: Manifest) -> None:
    path = CONFIG_DIR / f"{manifest.supervisor_program}.conf"
    path.unlink(missing_ok=True)
    reload_supervisor()


def reload_supervisor() -> None:
    if Path("/usr/bin/supervisorctl").is_file():
        subprocess.run(["supervisorctl", "reread"], check=True)
        subprocess.run(["supervisorctl", "update"], check=True)


def control(program: str, action: str) -> str:
    if action not in ("start", "stop", "restart", "status"):
        raise SunshineCloudError(f"unsupported Supervisor action: {action}")
    try:
        result = subprocess.run(
            ["supervisorctl", action, program],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=True,
        )
        return result.stdout.strip()
    except FileNotFoundError as exc:
        raise SunshineCloudError("supervisorctl is not installed") from exc
    except subprocess.CalledProcessError as exc:
        raise SunshineCloudError(exc.stdout.strip() or f"Supervisor {action} failed") from exc
