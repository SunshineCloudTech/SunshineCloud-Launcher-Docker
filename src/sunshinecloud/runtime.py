import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Iterator
from urllib.request import Request, urlopen

from .errors import SunshineCloudError
from .manifest import TorchSpec


MICROMAMBA = "/opt/sunshinecloud/bin/micromamba"
UV = "/opt/sunshinecloud/bin/uv"
_SHA256 = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")
_TORCH_REQUIREMENT = re.compile(r"^\s*(?:-e\s+)?([A-Za-z0-9_.-]+)(?:\[.*?\])?(?:\s|[<=>!~;@]|$)")


@dataclass
class EnvironmentTransaction:
    path: Path
    packages: tuple[str, ...]
    python_version: str
    conda_packages: tuple[dict, ...]
    backup: Path | None

    def rollback(self) -> None:
        if self.path.exists():
            shutil.rmtree(self.path)
        if self.backup is not None and self.backup.exists():
            os.replace(self.backup, self.path)
        self.backup = None

    def finalize(self) -> None:
        if self.backup is not None:
            shutil.rmtree(self.backup, ignore_errors=True)
            self.backup = None


def _asset_for_release(repo: str, asset_name: str) -> tuple[str, str, str]:
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    request = Request(url, headers={"Accept": "application/vnd.github+json"})
    try:
        with urlopen(request, timeout=30) as response:
            release = json.load(response)
    except Exception as exc:
        raise SunshineCloudError(f"failed to resolve latest stable release for {repo}: {exc}") from exc
    assets = {asset["name"]: asset["browser_download_url"] for asset in release.get("assets", [])}
    checksum_name = asset_name + ".sha256"
    if asset_name not in assets or checksum_name not in assets:
        raise SunshineCloudError(f"release {repo}@{release.get('tag_name')} has no {asset_name} and checksum")
    return str(release["tag_name"]), assets[asset_name], assets[checksum_name]


def _read_url(url: str, timeout: int = 30) -> bytes:
    try:
        with urlopen(url, timeout=timeout) as response:
            return response.read()
    except Exception as exc:
        raise SunshineCloudError(f"download failed from {url}: {exc}") from exc


def _download_verified(url: str, checksum_url: str, destination: Path) -> str:
    checksum_body = _read_url(checksum_url).decode("ascii", errors="strict")
    match = _SHA256.search(checksum_body)
    if match is None:
        raise SunshineCloudError(f"official SHA-256 file has invalid contents: {checksum_url}")
    expected = match.group(0).lower()

    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".download", dir=destination.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(_read_url(url, timeout=120))
            stream.flush()
            os.fsync(stream.fileno())
        actual = sha256(temporary)
        if actual != expected:
            raise SunshineCloudError(
                f"SHA-256 verification failed for {url}: expected {expected}, got {actual}"
            )
        os.chmod(temporary, 0o755)
        os.replace(temporary, destination)
        return expected
    finally:
        temporary.unlink(missing_ok=True)


def initialize_core_tools(base: Path = Path("/opt/sunshinecloud")) -> dict:
    base = Path(base)
    bin_dir = base / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (base / "runtimes" / "base").mkdir(parents=True, exist_ok=True)
    (base / "runtimes" / "python").mkdir(parents=True, exist_ok=True)
    (base / "runtimes" / "environments").mkdir(parents=True, exist_ok=True)

    micromamba_version, micromamba_url, micromamba_checksum_url = _asset_for_release(
        "mamba-org/micromamba-releases", "micromamba-linux-64"
    )
    micromamba_path = bin_dir / "micromamba"
    micromamba_sha = _download_verified(
        micromamba_url, micromamba_checksum_url, micromamba_path
    )

    uv_version, uv_url, uv_checksum_url = _asset_for_release(
        "astral-sh/uv", "uv-x86_64-unknown-linux-gnu.tar.gz"
    )
    archive_path = bin_dir / f".uv-{uuid.uuid4().hex}.tar.gz"
    archive_sha = _download_verified(uv_url, uv_checksum_url, archive_path)
    staged_uv = bin_dir / f".uv-{uuid.uuid4().hex}"
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            members = [
                member for member in archive.getmembers()
                if PurePosixPath(member.name).name == "uv" and member.isfile()
            ]
            if len(members) != 1 or ".." in PurePosixPath(members[0].name).parts:
                raise SunshineCloudError("verified uv archive has an unexpected layout")
            source = archive.extractfile(members[0])
            if source is None:
                raise SunshineCloudError("verified uv archive contains no readable binary")
            with staged_uv.open("wb") as destination:
                shutil.copyfileobj(source, destination)
            staged_uv.chmod(0o755)
            os.replace(staged_uv, bin_dir / "uv")
    except (OSError, tarfile.TarError) as exc:
        raise SunshineCloudError(f"could not safely extract verified uv archive: {exc}") from exc
    finally:
        archive_path.unlink(missing_ok=True)
        staged_uv.unlink(missing_ok=True)

    micromamba_path = bin_dir / "micromamba"
    uv_path = bin_dir / "uv"
    record = {
        "micromamba": {
            "release": micromamba_version,
            "version": run([str(micromamba_path), "--version"]).stdout.strip(),
            "source": micromamba_url,
            "checksum_source": micromamba_checksum_url,
            "sha256": micromamba_sha,
        },
        "uv": {
            "release": uv_version,
            "version": run([str(uv_path), "--version"]).stdout.strip(),
            "source": uv_url,
            "checksum_source": uv_checksum_url,
            "sha256": sha256(uv_path),
            "archive_sha256": archive_sha,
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


def run(
    command: list[str],
    *,
    cwd: Path | None = None,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=check,
        )
    except FileNotFoundError as exc:
        raise SunshineCloudError(f"required executable not found: {command[0]}") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stdout if exc.stdout else "command failed without output"
        raise SunshineCloudError(
            f"command failed ({shlex.join(command)}):\n{detail.rstrip()}"
        ) from exc


def ensure_core_tools() -> None:
    for path in (MICROMAMBA, UV):
        if not Path(path).is_file():
            raise SunshineCloudError(
                f"required core tool is missing: {path}. Run sunshinecloud-admin init-runtime."
            )


def _python(environment: Path) -> Path:
    return environment / "bin" / "python"


def _validate_python(environment: Path, python_version: str) -> str:
    executable = _python(environment)
    if not executable.is_file():
        raise SunshineCloudError(f"Python interpreter missing from staged environment: {executable}")
    output = run([
        str(executable), "-c",
        "import sys; print('.'.join(map(str, sys.version_info[:3])))",
    ]).stdout.strip()
    if output != python_version and not output.startswith(f"{python_version}."):
        raise SunshineCloudError(
            f"created Python {output} does not match the manifest requirement {python_version}"
        )
    return output


@contextmanager
def create_environment(
    environment: Path,
    python_version: str,
    configure: Callable[[Path], None] | None = None,
    validate: Callable[[Path], None] | None = None,
) -> Iterator[EnvironmentTransaction]:
    ensure_core_tools()
    environment = Path(environment)
    environment.parent.mkdir(parents=True, exist_ok=True)
    staging = environment.parent / f".{environment.name}.staging-{uuid.uuid4().hex}"
    backup: Path | None = None
    transaction: EnvironmentTransaction | None = None
    try:
        run([
            MICROMAMBA, "create", "-y", "-p", str(staging),
            "--channel", "conda-forge", "--strict-channel-priority",
            f"python={python_version}", "pip",
        ])
        actual_python = _validate_python(staging, python_version)
        if configure is not None:
            configure(staging)
        if validate is not None:
            validate(staging)
        packages = tuple(
            line for line in run([UV, "pip", "freeze", "--python", str(_python(staging))]).stdout.splitlines()
            if line.strip()
        )
        conda_result = run([MICROMAMBA, "list", "--json", "-p", str(staging)])
        try:
            conda_packages = tuple(json.loads(conda_result.stdout))
        except json.JSONDecodeError as exc:
            raise SunshineCloudError(
                f"micromamba returned invalid package inventory for {staging}: {exc}"
            ) from exc
        if environment.is_symlink() or (environment.exists() and not environment.is_dir()):
            raise SunshineCloudError(f"refusing to replace non-directory environment: {environment}")
        if environment.exists():
            backup = environment.parent / f".{environment.name}.backup-{uuid.uuid4().hex}"
            os.replace(environment, backup)
        try:
            os.replace(staging, environment)
        except OSError:
            if backup is not None and backup.exists():
                os.replace(backup, environment)
                backup = None
            raise
        transaction = EnvironmentTransaction(
            environment, packages, actual_python, conda_packages, backup
        )
        yield transaction
    except BaseException:
        if transaction is not None:
            transaction.rollback()
        raise
    else:
        if transaction is not None:
            transaction.finalize()
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def install_python_requirements(
    environment: Path,
    requirements: Iterable[Path],
    *,
    exclude: frozenset[str] = frozenset({"torch", "torchvision", "torchaudio"}),
) -> None:
    python = _python(Path(environment))
    if not python.is_file():
        raise SunshineCloudError(f"Python interpreter missing from environment: {python}")
    ensure_core_tools()
    for requirement in requirements:
        requirement = Path(requirement)
        if not requirement.is_file():
            continue
        filtered: list[str] = []
        for line in requirement.read_text(encoding="utf-8").splitlines():
            match = _TORCH_REQUIREMENT.match(line)
            if match and match.group(1).lower().replace("_", "-") in exclude:
                continue
            filtered.append(line)
        if not any(line.strip() and not line.lstrip().startswith("#") for line in filtered):
            continue
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{requirement.name}.", suffix=".filtered", dir=requirement.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write("\n".join(filtered) + "\n")
            run([
                UV, "pip", "install", "--python", str(python),
                "--requirements", str(temporary),
            ], cwd=requirement.parent)
        finally:
            temporary.unlink(missing_ok=True)


def install_python_packages(environment: Path, packages: Iterable[dict]) -> None:
    python = _python(Path(environment))
    for package in packages:
        command = [UV, "pip", "install", "--python", str(python)]
        constraints = package.get("build_constraints", [])
        if constraints:
            with tempfile.TemporaryDirectory(
                prefix="sunshinecloud-build-constraints-"
            ) as temporary_directory:
                constraints_file = Path(temporary_directory) / "constraints.txt"
                constraints_file.write_text(
                    "\n".join(constraints) + "\n",
                    encoding="utf-8",
                )
                command.extend(["--build-constraints", str(constraints_file)])
                if package.get("no_dependencies", False):
                    command.append("--no-deps")
                command.append(package["url"])
                run(command)
        else:
            if package.get("no_dependencies", False):
                command.append("--no-deps")
            command.append(package["url"])
            run(command)


def install_pytorch(environment: Path, spec: TorchSpec) -> None:
    python = _python(Path(environment))
    command = [
        UV, "pip", "install", "--python", str(python),
        f"torch=={spec.torch}", f"torchvision=={spec.torchvision}",
        "--index-url", spec.index_url,
    ]
    if spec.torchaudio is not None:
        command.append(f"torchaudio=={spec.torchaudio}")
    run(command)


def record_install(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o640)
    os.replace(temporary, path)
