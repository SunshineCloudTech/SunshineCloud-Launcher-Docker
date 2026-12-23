import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path

from ..errors import SunshineCloudError
from ..manifest import Manifest
from .config_transaction import FileSnapshot, apply_files, capture_files, restore_files


CONFIG_DIR = Path("/etc/caddy/conf.d")
CADDYFILE = Path("/etc/caddy/Caddyfile")
CREDENTIAL_DIR = Path("/etc/sunshinecloud/caddy")


def _auth_directive(caddy: str) -> str:
    """Return the HTTP Basic Auth directive supported by the installed Caddy."""
    try:
        result = subprocess.run(
            [caddy, "version"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        output = getattr(exc, "stdout", "") or str(exc)
        raise SunshineCloudError(f"failed to determine Caddy version:\n{output.rstrip()}") from exc

    output = (result.stdout or "").strip()
    match = re.search(r"\bv?(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]+)?\b", output)
    if not match:
        raise SunshineCloudError(
            f"could not parse Caddy version from caddy version output: {output!r}"
        )
    version = tuple(int(part) for part in match.groups())
    return "basic_auth" if version >= (2, 8, 0) else "basicauth"


def render_config(
    manifest: Manifest, password_hash: str, auth_directive: str = "basic_auth"
) -> str:
    if auth_directive not in {"basic_auth", "basicauth"}:
        raise ValueError("unsupported Caddy HTTP Basic Auth directive")
    if not password_hash or any(char.isspace() for char in password_hash):
        raise ValueError("Caddy password hash must be a non-empty single token")
    proxy = f"reverse_proxy {manifest.host}:{manifest.port}"
    if manifest.proxy_path != "/":
        proxy = f"handle_path {manifest.proxy_path.rstrip('/')}/* {{\n        {proxy}\n    }}"
    return (
        ":8443 {\n"
        "    tls internal\n"
        f"    {auth_directive} /* {{\n"
        f"        sunshinecloud {password_hash}\n"
        "    }\n"
        f"    {proxy}\n"
        "    log {\n"
        f"        output file /var/log/caddy/sunshinecloud-{manifest.id}.log {{\n"
        "            roll_size 50MiB\n"
        "            roll_keep 5\n"
        "        }\n"
        "    }\n"
        "}\n"
    )


def _credentials(manifest: Manifest) -> str:
    CREDENTIAL_DIR.mkdir(parents=True, exist_ok=True)
    os.chown(CREDENTIAL_DIR, 0, 0)
    os.chmod(CREDENTIAL_DIR, 0o700)
    path = CREDENTIAL_DIR / f"{manifest.id}.credentials"
    if path.is_symlink():
        raise SunshineCloudError(f"refusing credentials symlink: {path}")
    if path.exists():
        os.chown(path, 0, 0)
        os.chmod(path, 0o600)
        password = path.read_text(encoding="utf-8").strip()
        if password:
            return password
    password = secrets.token_urlsafe(24)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(password + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.chown(path, 0, 0)
    return password


def _caddy_path() -> str:
    caddy = shutil.which("caddy")
    if not caddy:
        raise SunshineCloudError("Caddy is not installed; install Caddy before configuring the proxy")
    return caddy


def _password_hash(caddy: str, password: str) -> str:
    try:
        result = subprocess.run(
            [caddy, "hash-password", "--plaintext", password],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        output = getattr(exc, "stdout", "") or str(exc)
        raise SunshineCloudError(f"failed to hash Caddy authentication password:\n{output.rstrip()}") from exc
    password_hash = result.stdout.strip()
    if not password_hash.startswith("$2"):
        raise SunshineCloudError("Caddy returned an invalid basic-auth password hash")
    return password_hash


def validate_config(caddy: str | None = None) -> None:
    caddy = caddy or _caddy_path()
    try:
        subprocess.run(
            [caddy, "validate", "--config", str(CADDYFILE), "--adapter", "caddyfile"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        output = getattr(exc, "stdout", "") or str(exc)
        raise SunshineCloudError(f"Caddy configuration validation failed:\n{output.rstrip()}") from exc


def reload_caddy() -> None:
    try:
        active = subprocess.run(
            ["systemctl", "is-active", "--quiet", "caddy"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
    except OSError as exc:
        raise SunshineCloudError(f"could not determine Caddy service state: {exc}") from exc
    command = ["systemctl", "reload", "caddy"] if active.returncode == 0 else [
        "systemctl", "enable", "--now", "caddy"
    ]
    try:
        subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        output = getattr(exc, "stdout", "") or str(exc)
        raise SunshineCloudError(f"Caddy service activation failed:\n{output.rstrip()}") from exc


def generate_config(manifest: Manifest) -> Path:
    caddy = _caddy_path()
    if not CADDYFILE.is_file():
        raise SunshineCloudError(f"Caddy main configuration is missing: {CADDYFILE}")
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    password = _credentials(manifest)
    password_hash = _password_hash(caddy, password)
    auth_directive = _auth_directive(caddy)
    path = CONFIG_DIR / f"sunshinecloud-{manifest.id}.caddy"

    main_contents = CADDYFILE.read_text(encoding="utf-8")
    import_line = "import /etc/caddy/conf.d/*.caddy"
    if import_line not in main_contents.splitlines():
        main_contents = main_contents.rstrip() + "\n\n" + import_line + "\n"

    apply_files(
        {
            CADDYFILE: main_contents.encode("utf-8"),
            path: render_config(manifest, password_hash, auth_directive).encode("utf-8"),
        },
        lambda: validate_config(caddy),
        reload_caddy,
    )
    return path


def config_snapshot(manifest: Manifest) -> FileSnapshot:
    return capture_files([
        CADDYFILE,
        CONFIG_DIR / f"sunshinecloud-{manifest.id}.caddy",
        CREDENTIAL_DIR / f"{manifest.id}.credentials",
    ])


def restore_config(manifest: Manifest, snapshot: FileSnapshot) -> None:
    restore_files(snapshot, validate_config, reload_caddy)


def remove_config(manifest: Manifest) -> None:
    path = CONFIG_DIR / f"sunshinecloud-{manifest.id}.caddy"
    if not path.exists():
        return
    caddy = _caddy_path()
    apply_files(
        {path: None},
        lambda: validate_config(caddy),
        reload_caddy,
    )
