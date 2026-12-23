import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import urllib.request
from pathlib import Path
from typing import Iterable

from .errors import SunshineCloudError


MICROMAMBA = "/opt/sunshinecloud/bin/micromamba"
UV = "/opt/sunshinecloud/bin/uv"


def _download(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    with urllib.request.urlopen(url, timeout=30) as response:
        with temporary.open("wb") as stream:
            shutil.copyfileobj(response, stream)
    os.replace(temporary, destination)


def _github_release_asset(repo: str, predicate) -> tuple[str, str]:
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        release = json.load(response)
    for asset in release.get("assets", []):
        name = asset["name"]
        if predicate(name):
            return str(release["tag_name"]), asset["browser_download_url"]
    raise SunshineCloudError(f"no compatible Linux amd64 asset found for {repo}")


def initialize_core_tools() -> dict:
    base = Path("/opt/sunshinecloud")
    bin_dir = base / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (base / "runtimes" / "base").mkdir(parents=True, exist_ok=True)
    (base / "runtimes" / "python").mkdir(parents=True, exist_ok=True)
    (base / "runtimes" / "environments").mkdir(parents=True, exist_ok=True)

    micromamba_version, micromamba_url = _github_release_asset(
        "mamba-org/micromamba-releases",
        lambda name: name == "micromamba-linux-64",
    )
    micromamba_path = bin_dir / "micromamba"
    _download(micromamba_url, micromamba_path)
    micromamba_path.chmod(0o755)

    uv_version, uv_url = _github_release_asset(
        "astral-sh/uv",
        lambda name: name.startswith("uv-x86_64-unknown-linux-musl") and name.endswith(".tar.gz"),
    )
    uv_archive = bin_dir / "uv.tar.gz"
    _download(uv_url, uv_archive)
    with tarfile.open(uv_archive, "r:gz") as archive:
        members = [member for member in archive.getmembers() if member.name.endswith("/uv")]
        if len(members) != 1:
            uv_archive.unlink(missing_ok=True)
            raise SunshineCloudError("uv archive has an unexpected layout")
        member = members[0]
        source = archive.extractfile(member)
        if source is None:
            uv_archive.unlink(missing_ok=True)
            raise SunshineCloudError("uv binary could not be extracted")
        uv_path = bin_dir / "uv"
        with uv_path.open("wb") as destination:
            shutil.copyfileobj(source, destination)
    uv_archive.unlink(missing_ok=True)
    uv_path.chmod(0o755)

    record = {
        "micromamba": {
            "version": micromamba_version,
            "source": micromamba_url,
            "sha256": sha256(micromamba_path),
        },
        "uv": {
            "version": uv_version,
            "source": uv_url,
            "sha256": sha256(uv_path),
        },
    }
    record_install(base / "release-tools.json", record)
    return record


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(command: list[str], *, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=check,
        )
    except FileNotFoundError as exc:
        raise SunshineCloudError(f"required executable not found: {command[0]}") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stdout.strip() if exc.stdout else "command failed"
        raise SunshineCloudError(f"command failed ({' '.join(command)}): {detail}") from exc


def ensure_core_tools() -> None:
    for path in (MICROMAMBA, UV):
        if not Path(path).is_file():
            raise SunshineCloudError(
                f"required core tool is missing: {path}. Run sunshinecloud-core initialization."
            )


def create_environment(environment: Path, python_version: str) -> None:
    ensure_core_tools()
    environment.parent.mkdir(parents=True, exist_ok=True)
    temporary = environment.with_name(environment.name + ".new")
    shutil.rmtree(temporary, ignore_errors=True)
    run([
        MICROMAMBA, "create", "-y", "-p", str(temporary),
        f"python={python_version}", "pip",
    ])
    run([MICROMAMBA, "clean", "-y", "--all"], check=False)
    if environment.exists():
        shutil.rmtree(environment)
    temporary.rename(environment)


def install_python_requirements(environment: Path, requirements: Iterable[Path]) -> None:
    python = environment / "bin" / "python"
    if not python.is_file():
        raise SunshineCloudError(f"Python interpreter missing from environment: {python}")
    run([UV, "pip", "install", "--python", str(python)])
    for requirement in requirements:
        if requirement.is_file():
            run([UV, "pip", "install", "--python", str(python), "-r", str(requirement)])


def install_pytorch(environment: Path, backend: str, torch: str = "2.10.0",
                    torchvision: str = "0.25.0", torchaudio: str = "2.10.0") -> None:
    if backend not in ("cpu", "cuda-12.8"):
        raise SunshineCloudError(f"unsupported compute backend: {backend}")
    index = "https://download.pytorch.org/whl/cpu" if backend == "cpu" else "https://download.pytorch.org/whl/cu128"
    environment = Path(environment)
    python = environment / "bin" / "python"
    run([
        UV, "pip", "install", "--python", str(python),
        f"torch=={torch}", f"torchvision=={torchvision}", f"torchaudio=={torchaudio}",
        "--index-url", index,
    ])


def record_install(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)
