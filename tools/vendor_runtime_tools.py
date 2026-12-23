#!/usr/bin/env python3
"""Fetch pinned upstream runtime tools for inclusion in the Debian package.

This is a build-time helper. It never installs files on the target machine and
never resolves a moving "latest" release.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "debian" / "runtime-tools.lock.json"
OUTPUT_DIR = ROOT / ".vendor-runtime-tools"
MAX_DOWNLOAD_SIZE = 128 * 1024 * 1024


def fail(message: str) -> None:
    raise SystemExit(f"runtime-tools: ERROR: {message}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, destination: Path) -> None:
    request = Request(
        url,
        headers={"User-Agent": "SunshineCloud-Debian-Packager/1.0"},
    )
    try:
        with urlopen(request, timeout=60) as response, destination.open("wb") as stream:
            total = 0
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                total += len(block)
                if total > MAX_DOWNLOAD_SIZE:
                    fail(f"download exceeds size limit: {url}")
                stream.write(block)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception as exc:
        destination.unlink(missing_ok=True)
        fail(f"download failed from {url}: {exc}")


def verify(path: Path, expected: str, label: str) -> str:
    actual = sha256(path)
    if actual != expected:
        fail(f"SHA-256 mismatch for {label}: expected {expected}, got {actual}")
    return actual


def check_version(binary: Path, expected: str, tool: str) -> str:
    try:
        result = subprocess.run(
            [str(binary), "--version"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        fail(f"cannot execute staged {tool}: {exc}")
    output = result.stdout.strip()
    pattern = r"^uv\\s+(\\d+\\.\\d+\\.\\d+)(?:\\s|$)" if tool == "uv" else r"^(\\d+\\.\\d+\\.\\d+)(?:\\s|$)"
    match = re.match(pattern, output)
    actual = match.group(1) if match else ""
    if actual != expected:
        fail(f"staged {tool} reports version {output!r}; expected release {expected!r}")
    return output


def read_lock() -> dict:
    try:
        lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"cannot read pinned runtime-tools lock {LOCK_PATH}: {exc}")
    if lock.get("schema_version") != 1 or lock.get("architecture") != "amd64":
        fail("unsupported runtime-tools lock schema or architecture")
    for tool in ("micromamba", "uv"):
        item = lock.get("tools", {}).get(tool)
        if not isinstance(item, dict):
            fail(f"lock file is missing {tool}")
        if not isinstance(item.get("url"), str) or not item["url"].startswith("https://"):
            fail(f"{tool} must use an HTTPS release URL")
        if not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64:
            fail(f"{tool} must have a pinned SHA-256 digest")
    return lock


def stage_micromamba(item: dict, output: Path) -> dict:
    destination = output / "micromamba"
    with tempfile.TemporaryDirectory(prefix="sunshinecloud-micromamba-") as temporary:
        downloaded = Path(temporary) / "micromamba"
        download(item["url"], downloaded)
        asset_sha = verify(downloaded, item["sha256"], "micromamba release asset")
        shutil.copyfile(downloaded, destination)
    destination.chmod(0o755)
    version_output = check_version(destination, item["version"], "micromamba")
    return {
        "release": item["release"],
        "version": item["version"],
        "version_output": version_output,
        "source": item["url"],
        "sha256_source": item["sha256_source"],
        "asset_sha256": asset_sha,
        "binary_sha256": sha256(destination),
    }


def stage_uv(item: dict, output: Path) -> dict:
    destination = output / "uv"
    with tempfile.TemporaryDirectory(prefix="sunshinecloud-uv-") as temporary:
        archive_path = Path(temporary) / "uv.tar.gz"
        download(item["url"], archive_path)
        archive_sha = verify(archive_path, item["sha256"], "uv release archive")
        try:
            with tarfile.open(archive_path, "r:gz") as archive:
                expected_member = item["archive_member"]
                matches = [
                    member for member in archive.getmembers()
                    if member.name == expected_member and member.isfile()
                    and not member.issym() and not member.islnk()
                    and not PurePosixPath(member.name).is_absolute()
                    and ".." not in PurePosixPath(member.name).parts
                ]
                if len(matches) != 1:
                    fail(f"uv archive does not contain exactly one safe {expected_member!r}")
                source = archive.extractfile(matches[0])
                if source is None:
                    fail("uv archive member cannot be read")
                with destination.open("wb") as stream:
                    shutil.copyfileobj(source, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
        except (OSError, tarfile.TarError) as exc:
            fail(f"cannot safely extract uv release archive: {exc}")
    destination.chmod(0o755)
    version_output = check_version(destination, item["version"], "uv")
    return {
        "release": item["release"],
        "version": item["version"],
        "version_output": version_output,
        "source": item["url"],
        "sha256_source": item["sha256_source"],
        "archive_sha256": archive_sha,
        "binary_sha256": sha256(destination),
    }


def main() -> int:
    if platform.system() != "Linux" or platform.machine().lower() not in ("x86_64", "amd64"):
        fail("this package currently supports only Linux amd64")
    lock = read_lock()
    if OUTPUT_DIR.is_symlink() or (OUTPUT_DIR.exists() and not OUTPUT_DIR.is_dir()):
        fail(f"refusing unsafe staging path: {OUTPUT_DIR}")

    temporary_root = Path(tempfile.mkdtemp(prefix=".vendor-runtime-tools-staging-", dir=ROOT))
    backup_dir = ROOT / f".vendor-runtime-tools-backup-{os.getpid()}"
    try:
        staged = {
            "micromamba": stage_micromamba(lock["tools"]["micromamba"], temporary_root),
            "uv": stage_uv(lock["tools"]["uv"], temporary_root),
        }
        manifest = {
            "schema_version": 1,
            "architecture": "amd64",
            "tools": staged,
        }
        manifest_path = temporary_root / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        manifest_path.chmod(0o644)

        if backup_dir.exists():
            fail(f"refusing stale staging backup: {backup_dir}")
        if OUTPUT_DIR.exists():
            os.replace(OUTPUT_DIR, backup_dir)
        try:
            os.replace(temporary_root, OUTPUT_DIR)
        except Exception:
            if backup_dir.exists():
                os.replace(backup_dir, OUTPUT_DIR)
            raise
        if backup_dir.exists():
            shutil.rmtree(backup_dir)

        print(f"Staged pinned micromamba {staged['micromamba']['version']}")
        print(f"Staged pinned uv {staged['uv']['version']}")
        print(f"Package payload directory: {OUTPUT_DIR}")
        return 0
    finally:
        if temporary_root.exists():
            shutil.rmtree(temporary_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
