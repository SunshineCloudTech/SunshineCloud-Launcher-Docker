import hashlib
import json
import logging
import os
import pwd
import re
import shlex
import shutil
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Iterator
from urllib.parse import urlparse

from .errors import SunshineCloudError
from .manifest import TorchSpec
from .logging import redact_command, redact_text


MICROMAMBA = "/opt/sunshinecloud/bin/micromamba"
UV = "/opt/sunshinecloud/bin/uv"
ROOT_PREFIX = Path("/opt/sunshinecloud")
BUNDLED_TOOLS_DIR = Path("/usr/lib/sunshinecloud/runtime-tools")
_TORCH_REQUIREMENT = re.compile(r"^\s*(?:-e\s+)?([A-Za-z0-9_.-]+)(?:\[.*?\])?(?:\s|[<=>!~;@]|$)")
_PYTORCH_UV_POLICY_FILE = ".sunshinecloud-pytorch-uv.json"
_PYTORCH_UV_CONSTRAINTS_FILE = ".sunshinecloud-pytorch-constraints.txt"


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


def _tool_version(binary: Path, tool: str, expected: str) -> str:
    output = run([str(binary), "--version"]).stdout.strip()
    pattern = r"^uv\s+(\d+\.\d+\.\d+)(?:\s|$)" if tool == "uv" else r"^(\d+\.\d+\.\d+)(?:\s|$)"
    match = re.match(pattern, output)
    actual = match.group(1) if match else ""
    if actual != expected:
        raise SunshineCloudError(
            f"bundled {tool} reports version {output!r}; expected release {expected!r}"
        )
    return output


def initialize_core_tools(base: Path = Path("/opt/sunshinecloud")) -> dict:
    """Install the package-bundled tool binaries into the persistent runtime path.

    The package payload is immutable and checksum-pinned. The copies under
    /opt/sunshinecloud/bin intentionally remain outside dpkg ownership so a
    package remove/reinstall cycle does not erase the runtime tools.
    """
    base = Path(base)
    manifest_path = BUNDLED_TOOLS_DIR / "manifest.json"
    try:
        bundled = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SunshineCloudError(
            f"bundled runtime-tools manifest is missing or invalid: {manifest_path}: {exc}"
        ) from exc
    if bundled.get("schema_version") != 1 or bundled.get("architecture") != "amd64":
        raise SunshineCloudError("unsupported bundled runtime-tools manifest")

    tool_records = bundled.get("tools")
    if not isinstance(tool_records, dict):
        raise SunshineCloudError("bundled runtime-tools manifest has no tools object")

    base.mkdir(parents=True, exist_ok=True)
    bin_dir = base / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    # Standard Micromamba root-prefix layout: Base, shared package cache, named envs.
    (base / "envs").mkdir(parents=True, exist_ok=True)
    (base / "pkgs").mkdir(parents=True, exist_ok=True)
    # Micromamba shell init writes its hook under <root-prefix>/etc/profile.d.
    # Create this standard root-prefix directory before postinst initializes
    # each service account's interactive shell.
    (base / "etc" / "profile.d").mkdir(parents=True, exist_ok=True)

    package_tools: dict[str, dict] = {}
    sources: dict[str, Path] = {}
    for tool in ("micromamba", "uv"):
        metadata = tool_records.get(tool)
        source = BUNDLED_TOOLS_DIR / tool
        if not isinstance(metadata, dict):
            raise SunshineCloudError(f"bundled runtime-tools manifest is missing {tool}")
        expected_hash = metadata.get("binary_sha256")
        expected_version = metadata.get("version")
        if (not isinstance(expected_hash, str) or len(expected_hash) != 64
                or not isinstance(expected_version, str) or not expected_version):
            raise SunshineCloudError(f"invalid bundled metadata for {tool}")
        if source.is_symlink() or not source.is_file():
            raise SunshineCloudError(f"bundled runtime tool is missing or unsafe: {source}")
        actual_hash = sha256(source)
        if actual_hash != expected_hash:
            raise SunshineCloudError(
                f"bundled {tool} checksum mismatch: expected {expected_hash}, got {actual_hash}"
            )
        version_output = _tool_version(source, tool, expected_version)
        package_tools[tool] = {
            "release": metadata.get("release"),
            "version": version_output,
            "source": metadata.get("source"),
            "checksum_source": metadata.get("sha256_source"),
            "sha256": actual_hash,
        }
        if metadata.get("archive_sha256"):
            package_tools[tool]["archive_sha256"] = metadata["archive_sha256"]
        sources[tool] = source

    record_path = base / "release-tools.json"
    previous_record: dict = {}
    if record_path.exists():
        try:
            loaded = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SunshineCloudError(
                f"existing runtime-tools record is invalid; refusing to replace tools: {exc}"
            ) from exc
        if not isinstance(loaded, dict):
            raise SunshineCloudError("existing runtime-tools record is not a JSON object")
        previous_record = loaded

    staged: dict[str, Path] = {}
    targets: dict[str, Path] = {}
    backups: dict[str, Path] = {}
    replaced: list[str] = []
    rollback_failures: list[str] = []
    try:
        for tool in ("micromamba", "uv"):
            destination = bin_dir / tool
            targets[tool] = destination
            if destination.is_symlink():
                raise SunshineCloudError(
                    f"refusing to replace runtime-tool symlink: {destination}"
                )
            if destination.exists() and not destination.is_file():
                raise SunshineCloudError(
                    f"refusing to replace non-file runtime tool: {destination}"
                )

            expected_hash = package_tools[tool]["sha256"]
            if destination.is_file():
                current_hash = sha256(destination)
                if current_hash == expected_hash:
                    continue
                old_metadata = previous_record.get(tool)
                if not isinstance(old_metadata, dict) or old_metadata.get("sha256") != current_hash:
                    raise SunshineCloudError(
                        f"existing {tool} does not match its recorded managed checksum; "
                        f"refusing to overwrite {destination}"
                    )

            temporary = bin_dir / f".{tool}.staging-{uuid.uuid4().hex}"
            staged[tool] = temporary
            shutil.copyfile(sources[tool], temporary)
            os.chmod(temporary, 0o755)
            if sha256(temporary) != expected_hash:
                raise SunshineCloudError(f"staged {tool} checksum changed during installation")
            _tool_version(temporary, tool, tool_records[tool]["version"])

        for tool, temporary in staged.items():
            destination = targets[tool]
            if destination.exists():
                backup = bin_dir / f".{tool}.backup-{uuid.uuid4().hex}"
                os.replace(destination, backup)
                backups[tool] = backup
            os.replace(temporary, destination)
            replaced.append(tool)

        _configure_micromamba_root(base)
        # Micromamba is a standalone executable: its root prefix is a cache and
        # named-environment container, not a Python runtime. Keep Base empty.
        run(
            [MICROMAMBA, "info"],
            env={"MAMBA_ROOT_PREFIX": str(base)},
        )
        base_python_present = any(
            candidate.exists() or candidate.is_symlink()
            for candidate in (bin_dir / "python", bin_dir / "python3")
        )
        conda_meta = base / "conda-meta"
        if conda_meta.is_dir():
            base_python_present = base_python_present or any(conda_meta.glob("python-*.json"))
        package_tools["base_environment"] = {
            "root_prefix": str(base),
            "python": "legacy-present" if base_python_present else "not-installed",
        }
        if base_python_present:
            logging.getLogger("sunshinecloud.runtime").warning(
                "legacy Python detected in Micromamba Base; leaving it untouched. "
                "Platform Python dependencies must use named application environments."
            )
        record_install(record_path, package_tools)
    except Exception as install_error:
        for tool in reversed(replaced):
            destination = targets[tool]
            backup = backups.get(tool)
            try:
                destination.unlink(missing_ok=True)
                if backup is not None and backup.exists():
                    os.replace(backup, destination)
            except OSError as rollback_error:
                rollback_failures.append(
                    f"{tool}: could not restore {destination} from {backup}: {rollback_error}"
                )
        for tool, backup in backups.items():
            if tool not in replaced and backup.exists():
                try:
                    os.replace(backup, targets[tool])
                except OSError as rollback_error:
                    rollback_failures.append(
                        f"{tool}: could not restore {targets[tool]} from {backup}: {rollback_error}"
                    )
        if rollback_failures:
            retained = [
                str(backup) for backup in backups.values() if backup.exists()
            ]
            raise SunshineCloudError(
                "runtime tool provisioning failed and rollback was incomplete: "
                f"{install_error}; {'; '.join(rollback_failures)}. "
                f"Recovery backups were retained: {retained}"
            ) from install_error
        raise
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)
        if not rollback_failures:
            for backup in backups.values():
                backup.unlink(missing_ok=True)

    return package_tools


def _configure_micromamba_root(base: Path) -> None:
    """Persist root-prefix uv and package-cache isolation policy."""
    config = Path(base) / ".condarc"
    if config.is_symlink():
        raise SunshineCloudError(f"refusing to follow Micromamba config symlink: {config}")
    existing = config.read_text(encoding="utf-8") if config.exists() else ""
    for key in ("use_uv", "always_copy"):
        matches = list(re.finditer(rf"(?m)^\s*{re.escape(key)}\s*:\s*.*$", existing))
        if len(matches) > 1:
            raise SunshineCloudError(f"Micromamba config contains duplicate {key} settings: {config}")
        if matches:
            match = matches[0]
            existing = existing[:match.start()] + f"{key}: true" + existing[match.end():]
        else:
            existing = existing.rstrip() + ("\n" if existing.strip() else "") + f"{key}: true\n"
    temporary = config.with_name(f".{config.name}.tmp-{uuid.uuid4().hex}")
    temporary.write_text(existing, encoding="utf-8")
    os.chmod(temporary, 0o644)
    os.replace(temporary, config)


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
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    """Execute an argv command and capture a consistent, redacted transcript.

    Environment values are passed unchanged to the child process and are never
    logged. stdout/stderr remain separate on successful CompletedProcess results.
    """
    if not command or not all(isinstance(part, str) for part in command):
        raise ValueError("command must be a non-empty list of strings")
    if timeout is not None and timeout <= 0:
        raise ValueError("timeout must be greater than zero")
    logger = logging.getLogger("sunshinecloud.command")
    safe_command = shlex.join(redact_command(command))
    logger.info("$ %s", safe_command)
    if cwd is not None:
        logger.info("working directory: %s", cwd)
    if env is None:
        logger.info("environment: inherited")
    else:
        logger.info("environment variable names: %s", ", ".join(sorted(env)) or "(empty); values redacted")
    try:
        child_env = env
        if command[0] == MICROMAMBA:
            child_env = dict(os.environ) if env is None else {**os.environ, **env}
            explicit_env = env or {}
            if "HOME" not in explicit_env:
                child_env["HOME"] = pwd.getpwuid(os.geteuid()).pw_dir
            if "XDG_CONFIG_HOME" not in explicit_env:
                child_env["XDG_CONFIG_HOME"] = str(Path(child_env["HOME"]) / ".config")
            child_env.setdefault("MAMBA_ROOT_PREFIX", str(ROOT_PREFIX))
            # Micromamba's native use_uv integration resolves the uv executable
            # through PATH. The release-bundled uv intentionally lives beside
            # micromamba in the selected root-prefix bin directory, which is not
            # guaranteed to be present in a non-interactive service PATH.
            root_bin = str(Path(child_env["MAMBA_ROOT_PREFIX"]) / "bin")
            path_entries = child_env.get("PATH", "").split(os.pathsep)
            if root_bin not in path_entries:
                child_env["PATH"] = os.pathsep.join([root_bin, *filter(None, path_entries)])
        result = subprocess.run(
            command, cwd=str(cwd) if cwd else None, env=child_env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
            timeout=timeout,
        )
        if result.stdout and result.stdout.strip():
            logger.info("stdout:\n%s", redact_text(result.stdout.rstrip()))
        if result.stderr and result.stderr.strip():
            logger.info("stderr:\n%s", redact_text(result.stderr.rstrip()))
        logger.info("command exit code: %s", result.returncode)
        if check and result.returncode != 0:
            detail = "\n".join(part for part in (result.stdout, result.stderr) if part)
            detail = redact_text(detail.rstrip()) or "command failed without output"
            raise SunshineCloudError(
                f"command failed ({safe_command}), exit code {result.returncode}:\n{detail}"
            )
        return result
    except FileNotFoundError as exc:
        logger.exception("command executable was not found")
        raise SunshineCloudError(f"required executable not found: {command[0]}") from exc
    except subprocess.CalledProcessError as exc:
        stdout = exc.stdout or exc.output or ""
        stderr = exc.stderr or ""
        detail = "\n".join(part for part in (stdout, stderr) if part)
        detail = redact_text(detail.rstrip()) or "command failed without output"
        logger.error("command exit code: %s", exc.returncode)
        logger.error("command output:\n%s", detail)
        raise SunshineCloudError(
            f"command failed ({safe_command}), exit code {exc.returncode}:\n{detail}"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        if stdout.strip():
            logger.error("stdout before timeout:\n%s", redact_text(stdout.rstrip()))
        if stderr.strip():
            logger.error("stderr before timeout:\n%s", redact_text(stderr.rstrip()))
        logger.error("command timed out after %s seconds", timeout)
        raise SunshineCloudError(
            f"command timed out after {timeout} seconds ({safe_command})"
        ) from exc

def ensure_core_tools() -> None:
    for path in (MICROMAMBA, UV):
        executable = Path(path)
        if executable.is_symlink() or not executable.is_file() or not os.access(executable, os.X_OK):
            raise SunshineCloudError(
                f"required core tool is missing or not executable: {path}. "
                "Run sunshinecloud-admin init-runtime to restore it from the installed package."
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


def _environment_name(environment: Path) -> str:
    environment = Path(environment)
    expected_parent_name = "envs"
    if environment.parent.name != expected_parent_name or not re.fullmatch(r"[a-z][a-z0-9_-]{1,63}", environment.name):
        raise SunshineCloudError(
            f"managed environments must use the named envs/<app> layout: {environment}"
        )
    return environment.name


@contextmanager
def create_environment(
    environment: Path,
    python_version: str,
    configure: Callable[[Path], None] | None = None,
    validate: Callable[[Path], None] | None = None,
) -> Iterator[EnvironmentTransaction]:
    ensure_core_tools()
    environment = Path(environment)
    name = _environment_name(environment)
    environment.parent.mkdir(parents=True, exist_ok=True)
    backup_root = environment.parent.parent / ".environment-backups"
    backup_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup: Path | None = None
    transaction: EnvironmentTransaction | None = None
    created = False
    try:
        if environment.is_symlink() or (environment.exists() and not environment.is_dir()):
            raise SunshineCloudError(f"refusing to replace non-directory environment: {environment}")
        if environment.exists():
            backup = backup_root / f"{name}.{uuid.uuid4().hex}"
            os.replace(environment, backup)

        # Named environments are created directly at their canonical root-prefix
        # location. Conda prefixes contain absolute paths, so never rename a
        # populated staging prefix into place.
        run([
            MICROMAMBA, "create", "--name", name, "--yes",
            "--channel", "conda-forge", "--strict-channel-priority",
            f"python={python_version}", "pip",
        ])
        created = True
        actual_python = _validate_python(environment, python_version)
        if configure is not None:
            configure(environment)
        if validate is not None:
            validate(environment)
        packages = tuple(
            line for line in run([UV, "pip", "freeze", "--python", str(_python(environment))]).stdout.splitlines()
            if line.strip()
        )
        conda_result = run([MICROMAMBA, "list", "--json", "--name", name])
        try:
            inventory = json.loads(conda_result.stdout)
        except json.JSONDecodeError as exc:
            raise SunshineCloudError(
                f"micromamba returned invalid package inventory for {environment}: {exc}"
            ) from exc
        if not isinstance(inventory, dict):
            raise SunshineCloudError(
                f"micromamba returned an invalid package inventory object for {environment}"
            )
        conda_packages = inventory.get("packages")
        if (
            not isinstance(conda_packages, list)
            or any(
                not isinstance(package, dict)
                or not isinstance(package.get("name"), str)
                or not isinstance(package.get("version"), str)
                for package in conda_packages
            )
        ):
            raise SunshineCloudError(
                f"micromamba returned an invalid package list for {environment}"
            )
        transaction = EnvironmentTransaction(
            environment, packages, actual_python, tuple(conda_packages), backup
        )
        yield transaction
    except BaseException:
        # A failed create/update can leave a partially populated named prefix
        # even when the command exits non-zero. The previous environment, if
        # any, has already been moved out of envs/, so this path is ours to clean.
        if environment.exists():
            try:
                run([MICROMAMBA, "env", "remove", "--name", name, "--yes"], check=False)
            except Exception:
                pass
            if environment.exists():
                shutil.rmtree(environment, ignore_errors=True)
        if backup is not None and backup.exists():
            os.replace(backup, environment)
        raise
    else:
        if transaction is not None and backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
            transaction.backup = None


def _write_pytorch_uv_policy(environment: Path, spec: TorchSpec) -> None:
    """Persist the selected PyTorch index and exact versions for later uv installs."""
    environment = Path(environment)
    if environment.is_symlink():
        raise SunshineCloudError(f"refusing to write PyTorch policy through a symlink: {environment}")
    environment.mkdir(parents=True, exist_ok=True)
    parsed = urlparse(spec.index_url)
    if parsed.scheme != "https" or parsed.netloc != "download.pytorch.org" or not parsed.path.startswith("/whl/"):
        raise SunshineCloudError(f"unsupported PyTorch wheel index URL: {spec.index_url!r}")

    wheel_channel = parsed.path.rstrip("/").split("/")[-1]
    if wheel_channel != "cpu" and not re.fullmatch(r"cu\\d{3}", wheel_channel):
        raise SunshineCloudError(f"unsupported PyTorch wheel channel: {wheel_channel!r}")
    constraints = (
        f"torch=={spec.torch}+{wheel_channel}\n"
        f"torchvision=={spec.torchvision}+{wheel_channel}\n"
        f"torchaudio=={spec.torchaudio}+{wheel_channel}\n"
    )
    constraints_path = environment / _PYTORCH_UV_CONSTRAINTS_FILE
    policy_path = environment / _PYTORCH_UV_POLICY_FILE
    if constraints_path.is_symlink() or policy_path.is_symlink():
        raise SunshineCloudError("refusing to replace a symlinked PyTorch uv policy file")
    policy = {
        "schema_version": 1,
        "index_url": spec.index_url,
        "default_index_url": "https://pypi.org/simple",
        "index_strategy": "first-index",
        "constraints_file": _PYTORCH_UV_CONSTRAINTS_FILE,
        "wheel_channel": wheel_channel,
        "torch": spec.torch,
        "torchvision": spec.torchvision,
        "torchaudio": spec.torchaudio,
    }
    for destination, content in (
        (constraints_path, constraints),
        (policy_path, json.dumps(policy, indent=2, sort_keys=True) + "\n"),
    ):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", prefix=".sunshinecloud-pytorch-",
                dir=str(environment), delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(content)
            os.chmod(temporary, 0o640)
            os.replace(temporary, destination)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def _pytorch_uv_environment(environment: Path) -> dict[str, str]:
    """Return the persisted PyTorch index and constraints for every later uv install."""
    environment = Path(environment)
    policy_path = environment / _PYTORCH_UV_POLICY_FILE
    if not policy_path.exists():
        return {}
    if policy_path.is_symlink():
        raise SunshineCloudError(f"refusing to read a symlinked PyTorch uv policy: {policy_path}")
    try:
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SunshineCloudError(f"invalid PyTorch uv policy {policy_path}: {exc}") from exc
    if not isinstance(policy, dict) or policy.get("schema_version") != 1:
        raise SunshineCloudError(f"unsupported PyTorch uv policy schema: {policy_path}")
    index_url = policy.get("index_url")
    default_index_url = policy.get("default_index_url")
    index_strategy = policy.get("index_strategy")
    if (
        not isinstance(index_url, str)
        or not isinstance(default_index_url, str)
        or not isinstance(index_strategy, str)
        or policy.get("constraints_file") != _PYTORCH_UV_CONSTRAINTS_FILE
        or any(not isinstance(policy.get(name), str) or not policy[name] for name in ("torch", "torchvision", "torchaudio"))
    ):
        raise SunshineCloudError(f"incomplete PyTorch uv policy: {policy_path}")
    parsed = urlparse(index_url)
    if parsed.scheme != "https" or parsed.netloc != "download.pytorch.org" or not parsed.path.startswith("/whl/"):
        raise SunshineCloudError(f"unsupported PyTorch wheel index in policy: {index_url!r}")
    constraints_path = environment / _PYTORCH_UV_CONSTRAINTS_FILE
    if constraints_path.is_symlink() or not constraints_path.is_file():
        raise SunshineCloudError(f"PyTorch uv constraints file is missing or unsafe: {constraints_path}")
    wheel_channel = policy.get("wheel_channel")
    if not isinstance(wheel_channel, str) or (
        wheel_channel != "cpu" and not re.fullmatch(r"cu\\d{3}", wheel_channel)
    ):
        raise SunshineCloudError(f"unsupported PyTorch wheel channel in policy: {policy_path}")
    if parsed.path.rstrip("/").split("/")[-1] != wheel_channel:
        raise SunshineCloudError(f"PyTorch wheel channel does not match index URL: {policy_path}")
    expected_constraints = (
        f"torch=={policy['torch']}+{wheel_channel}\n"
        f"torchvision=={policy['torchvision']}+{wheel_channel}\n"
        f"torchaudio=={policy['torchaudio']}+{wheel_channel}\n"
    )
    try:
        actual_constraints = constraints_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SunshineCloudError(f"cannot read PyTorch uv constraints {constraints_path}: {exc}") from exc
    if actual_constraints != expected_constraints:
        raise SunshineCloudError(f"PyTorch uv constraints do not match policy: {constraints_path}")
    if default_index_url != "https://pypi.org/simple" or index_strategy != "first-index":
        raise SunshineCloudError(f"unsupported PyTorch uv index policy: {policy_path}")
    # Only the initial PyTorch install uses the dedicated wheel index. Later
    # requirements use PyPI plus exact local-version constraints so common
    # packages (e.g. setuptools) can resolve from PyPI without changing torch.
    return {
        "UV_DEFAULT_INDEX": default_index_url,
        "UV_CONSTRAINT": str(constraints_path),
    }


def _install_uv_specs(
    environment: Path,
    specs: Iterable[str],
    *,
    cwd: Path | None = None,
    timeout: float | None = None,
    uv_environment: dict[str, str] | None = None,
) -> None:
    """Install Python packages through Micromamba's native use_uv pip-section support.

    uv configuration belongs in the child process environment, not in the YAML
    pip requirement list: Micromamba treats each pip-section item as a package
    requirement and otherwise forwards CLI options as malformed requirements.
    """
    environment = Path(environment)
    name = _environment_name(environment)
    values = tuple(specs)
    if not values:
        return
    if any(not isinstance(item, str) or not item or "\n" in item or "\r" in item for item in values):
        raise SunshineCloudError("Micromamba uv package specifications must be non-empty single-line strings")
    lines = [
        f"name: {json.dumps(name)}",
        "channels:",
        "  - conda-forge",
        "dependencies:",
        "  - pip",
        # An explicit uv dependency makes Micromamba route the pip: section
        # through uv even when the use_uv toggle is not propagated by a CLI path.
        "  - uv",
        "  - pip:",
    ]
    lines.extend(f"      - {json.dumps(item)}" for item in values)
    working_directory = Path(cwd).absolute() if cwd is not None else None
    if working_directory is not None and not working_directory.is_dir():
        raise SunshineCloudError(f"Python dependency working directory does not exist: {working_directory}")
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        prefix=".sunshinecloud-mamba-uv-",
        suffix=".yml",
        dir=str(working_directory) if working_directory is not None else None,
        delete=False,
    ) as handle:
        spec_file = Path(handle.name)
        handle.write("\n".join(lines) + "\n")
    try:
        effective_uv_environment = _pytorch_uv_environment(environment)
        if uv_environment:
            effective_uv_environment.update(uv_environment)
        run(
            [MICROMAMBA, "env", "update", "--yes", "--use-uv", "--name", name, "--file", str(spec_file)],
            cwd=working_directory or spec_file.parent,
            timeout=timeout,
            env=effective_uv_environment or None,
        )
    finally:
        spec_file.unlink(missing_ok=True)


def install_python_requirements(
    environment: Path,
    requirements: Iterable[Path],
    *,
    exclude: frozenset[str] = frozenset({"torch", "torchvision", "torchaudio"}),
    extra_requirements: Iterable[str] = (),
) -> None:
    python = _python(Path(environment))
    if not python.is_file():
        raise SunshineCloudError(f"Python interpreter missing from environment: {python}")
    extras: list[str] = []
    for extra in extra_requirements:
        if not isinstance(extra, str) or not extra or "\n" in extra or "\r" in extra:
            raise SunshineCloudError("additional Python requirements must be single-line strings")
        match = _TORCH_REQUIREMENT.match(extra.strip())
        if match and match.group(1).lower().replace("_", "-") in exclude:
            continue
        extras.append(extra)
    ensure_core_tools()
    extras_added = False
    for requirement in requirements:
        requirement = Path(requirement)
        if not requirement.is_file():
            continue
        filtered: list[str] = []
        for line in requirement.read_text(encoding="utf-8").splitlines():
            match = _TORCH_REQUIREMENT.match(line)
            if match and match.group(1).lower().replace("_", "-") in exclude:
                continue
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            normalized = line.strip()
            if normalized.startswith("-"):
                raise SunshineCloudError(
                    f"unsupported pip option in upstream requirements file {requirement}: "
                    f"{normalized!r}; declare option-bearing URL packages in manifest.python_packages "
                    "so Micromamba can pass uv settings through its environment/config interface"
                )
            filtered.append(normalized)
        if not extras_added:
            filtered.extend(extras)
            extras_added = True
        _install_uv_specs(Path(environment), filtered)
    if extras and not extras_added:
        raise SunshineCloudError(
            "additional Python requirements cannot be installed without an existing requirements file"
        )


def install_python_packages(environment: Path, packages: Iterable[dict]) -> None:
    for package in packages:
        # Micromamba serializes each pip-section entry as a requirement-file
        # line. Never place uv CLI flags in this list: they become malformed
        # requirements instead of command-line options.
        specs = [package["url"]]
        constraints = package.get("build_constraints", [])
        no_dependencies = package.get("no_dependencies", False)
        with tempfile.TemporaryDirectory(prefix="sunshinecloud-uv-options-") as temporary_directory:
            options_dir = Path(temporary_directory)
            uv_environment: dict[str, str] = {}
            if constraints:
                constraints_file = options_dir / "build-constraints.txt"
                constraints_file.write_text(
                    "\n".join(constraints) + "\n", encoding="utf-8"
                )
                # Official uv environment-variable equivalent of
                # --build-constraints; this survives Micromamba's requirements
                # file transport without being mistaken for a package name.
                uv_environment["UV_BUILD_CONSTRAINT"] = str(constraints_file)
            if no_dependencies:
                uv_config = options_dir / "uv.toml"
                uv_config.write_text(
                    "[pip]\nno-deps = true\n", encoding="utf-8"
                )
                # uv has no UV_NO_DEPS environment variable. Its documented
                # [pip].no-deps setting is selected via UV_CONFIG_FILE.
                uv_environment["UV_CONFIG_FILE"] = str(uv_config)
            _install_uv_specs(
                Path(environment),
                specs,
                uv_environment=uv_environment or None,
            )


def install_system_packages(groups: Iterable[Iterable[str]]) -> None:
    """Install manifest-declared native runtime libraries using available package alternatives."""
    alternatives = [tuple(group) for group in groups]
    if not alternatives:
        return

    def resolve() -> list[str]:
        selected = []
        missing = []
        for group in alternatives:
            for candidate in group:
                try:
                    run(["apt-cache", "show", candidate])
                except SunshineCloudError:
                    continue
                selected.append(candidate)
                break
            else:
                missing.append(" | ".join(group))
        if missing:
            raise SunshineCloudError(
                "no supported Debian package candidate is available for: "
                + "; ".join(missing)
            )
        return selected

    try:
        packages = resolve()
    except SunshineCloudError:
        run(["apt-get", "update"])
        packages = resolve()
    run(["apt-get", "install", "-y", "--no-install-recommends", *packages])


def _verify_python_abi(environment: Path, python_abi: str) -> None:
    python = Path(environment) / "bin" / "python"
    script = (
        "import json, sys, sysconfig\n"
        "print(json.dumps({"
        "'version': f'{sys.version_info.major}.{sys.version_info.minor}', "
        "'soabi': sysconfig.get_config_var('SOABI')"
        "}))\n"
    )
    completed = run([str(python), "-c", script])
    try:
        actual = json.loads(completed.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise SunshineCloudError(
            f"cannot determine Python ABI for {python}: {completed.stdout!r}"
        ) from exc
    expected_version = f"{python_abi[2]}.{python_abi[3:]}"
    expected_soabi = f"cpython-{python_abi[2:]}"
    if (
        actual.get("version") != expected_version
        or not isinstance(actual.get("soabi"), str)
        or not actual["soabi"].startswith(expected_soabi)
    ):
        raise SunshineCloudError(
            f"Python ABI mismatch in {environment}: expected {python_abi} "
            f"({expected_version}), detected {actual}"
        )


def install_pytorch(environment: Path, spec: TorchSpec) -> None:
    _verify_python_abi(Path(environment), spec.python_abi)
    specs = [
        f"torch=={spec.torch}",
        f"torchvision=={spec.torchvision}",
        f"torchaudio=={spec.torchaudio}",
    ]
    logging.getLogger("sunshinecloud.runtime").info(
        "Installing PyTorch %s/%s/%s (CUDA %s) from official index %s",
        spec.torch,
        spec.torchvision,
        spec.torchaudio,
        spec.cuda or "CPU",
        spec.index_url,
    )
    _write_pytorch_uv_policy(Path(environment), spec)
    pytorch_uv_environment = _pytorch_uv_environment(Path(environment))
    pytorch_uv_environment.update(
        {
            "UV_INDEX": spec.index_url,
            "UV_INDEX_STRATEGY": "first-index",
        }
    )
    _install_uv_specs(Path(environment), specs, uv_environment=pytorch_uv_environment)


def record_install(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o640)
    os.replace(temporary, path)
