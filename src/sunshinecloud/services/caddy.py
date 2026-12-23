from pathlib import Path
import secrets
import subprocess

from ..manifest import Manifest


CONFIG_DIR = Path("/etc/caddy/conf.d")


def generate_config(manifest: Manifest) -> Path:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    path = CONFIG_DIR / f"sunshinecloud-{manifest.id}.caddy"
    credentials_dir = Path("/var/lib/sunshinecloud/caddy")
    credentials_dir.mkdir(parents=True, exist_ok=True)
    credential_path = credentials_dir / f"{manifest.id}.txt"
    if credential_path.is_file():
        credentials = credential_path.read_text(encoding="utf-8").strip()
    else:
        credentials = secrets.token_urlsafe(18)
        credential_path.write_text(credentials + "\n", encoding="utf-8")
        credential_path.chmod(0o600)

    caddy = None
    for candidate in ("/usr/bin/caddy", "/usr/sbin/caddy"):
        if Path(candidate).is_file():
            caddy = candidate
            break
    if caddy is None:
        password_hash = "<install-caddy-and-run-caddy-hash-password>"
    else:
        result = subprocess.run(
            [caddy, "hash-password", "--plaintext", credentials],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=True,
        )
        password_hash = result.stdout.strip()
    content = (
        ":8443 {\n"
        "    tls internal\n"
        "    basicauth /* {\n"
        f"        sunshinecloud {password_hash}\n"
        "    }\n"
        f"    reverse_proxy {manifest.host}:{manifest.port}\n"
        "}\n"
    )
    path.write_text(content, encoding="utf-8")
    return path
