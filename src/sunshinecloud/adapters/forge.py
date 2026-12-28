"""Independent Stable Diffusion WebUI Forge adapter.

Forge's own bootstrap is deliberately bypassed: Micromamba owns the prefix and
uv is the only Python package installer used by the platform.
"""
from __future__ import annotations

import grp
import json
import logging
import os
import pwd
import re
import shutil
import stat
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ..errors import NotInstalledError, SunshineCloudError
from ..hardware import nvidia_status, validate_backend, validate_cuda_backend_host
from ..locks import application_lock
from ..manifest import Manifest
from ..permissions import (
    assert_no_symlink_components,
    require_administrator,
    secure_runtime_metadata,
    secure_tree,
    verify_application_permissions,
)
from ..python_environment import (
    create_python_environment,
    validate_python_environment,
    validate_python_environment_ownership,
)
from ..runtime import (
    ensure_core_tools,
    install_python_packages,
    install_python_requirements,
    install_pytorch,
    install_system_packages,
    record_install,
    run,
)
from ..services import supervisor
from .base import AdapterCapabilities, ApplicationAdapter


STATE_DIR = Path("/var/lib/sunshinecloud/apps")
_PERSISTENT_DATA_DIRS = ("models", "extensions", "outputs")


def _service_is_active(status: str) -> bool:
    return "RUNNING" in status or "STARTING" in status


def _assert_no_symlinks(root: Path) -> None:
    if root.is_symlink():
        raise SunshineCloudError(f"refusing symbolic link in Forge path: {root}")
    if not root.exists():
        return
    for current, directories, files in os.walk(root, followlinks=False):
        base = Path(current)
        for name in tuple(directories) + tuple(files):
            path = base / name
            if path.is_symlink():
                raise SunshineCloudError(f"refusing symbolic link in Forge path: {path}")


def _clone_at_commit(repository: str, commit: str, target: Path) -> None:
    """Clone into a unique sibling, verify origin and exact HEAD, then activate."""
    target = Path(target)
    assert_no_symlink_components(target.parent)
    if target.exists() or target.is_symlink():
        raise SunshineCloudError(f"refusing to replace existing Forge checkout path: {target}")
    staging = target.parent / f".{target.name}.clone-{uuid.uuid4().hex}"
    try:
        staging.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", "--no-checkout", repository, str(staging)])
        run(["git", "checkout", "--detach", commit], cwd=staging)
        actual_remote = run(["git", "remote", "get-url", "origin"], cwd=staging).stdout.strip()
        actual_commit = run(["git", "rev-parse", "HEAD"], cwd=staging).stdout.strip()
        if actual_remote != repository:
            raise SunshineCloudError(
                f"Forge dependency origin mismatch for {target.name}: "
                f"expected {repository}, got {actual_remote}"
            )
        if actual_commit != commit:
            raise SunshineCloudError(
                f"Forge dependency commit mismatch for {target.name}: "
                f"expected {commit}, got {actual_commit}"
            )
        os.replace(staging, target)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise


def _install_pinned_repositories(application: Path, manifest: Manifest) -> None:
    root = application / "repositories"
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise SunshineCloudError(f"Forge repositories path is unsafe: {root}")
    if root.exists() and any(root.iterdir()):
        raise SunshineCloudError(f"Forge repositories staging path is not empty: {root}")
    root.mkdir(parents=True, exist_ok=True)
    for repository in manifest.repositories:
        name = repository["name"]
        target = root / name
        if target.parent != root or target.name != name:
            raise SunshineCloudError(f"invalid Forge dependency repository name: {name!r}")
        _clone_at_commit(repository["url"], repository["commit"], target)
        _verify_repository(target, repository["url"], repository["commit"])


def _verify_repository(path: Path, expected_remote: str, expected_commit: str) -> None:
    if path.is_symlink() or not path.is_dir() or (path / ".git").is_symlink():
        raise SunshineCloudError(f"Forge Git repository is missing or unsafe: {path}")
    remote = run(["git", "remote", "get-url", "origin"], cwd=path).stdout.strip()
    commit = run(["git", "rev-parse", "HEAD"], cwd=path).stdout.strip()
    if remote != expected_remote or commit != expected_commit:
        raise SunshineCloudError(
            f"Forge repository verification failed at {path}: "
            f"expected {expected_remote}@{expected_commit}, got {remote}@{commit}"
        )
    status = run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        cwd=path,
    ).stdout.strip()
    if status:
        raise SunshineCloudError(f"Forge dependency repository contains local changes: {path}")


def _verify_source(
    application: Path,
    manifest: Manifest,
    *,
    expected_commit: str | None = None,
    expected_repositories: dict[str, str] | None = None,
) -> None:
    if application.is_symlink() or not application.is_dir() or (application / ".git").is_symlink():
        raise SunshineCloudError(f"Forge source directory is missing or unsafe: {application}")
    expected_commit = expected_commit or manifest.commit
    remote = run(["git", "remote", "get-url", "origin"], cwd=application).stdout.strip()
    commit = run(["git", "rev-parse", "HEAD"], cwd=application).stdout.strip()
    if remote != manifest.repository or commit != expected_commit:
        raise SunshineCloudError(
            f"Forge source revision mismatch: expected {manifest.repository}@{expected_commit}, "
            f"got {remote}@{commit}"
        )
    # repositories/ and config_states/ are the only application-owned runtime
    # directories intentionally excluded from the upstream source cleanliness
    # check. They are independently validated below.
    status = run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        cwd=application,
    ).stdout.strip()
    ignored = run(
        ["git", "ls-files", "--others", "--ignored", "--exclude-standard"],
        cwd=application,
    ).stdout.splitlines()
    unexpected_ignored = [
        item for item in ignored
        if not item.startswith("repositories/") and not item.startswith("config_states/")
    ]
    if status or unexpected_ignored:
        details = [status] if status else []
        details.extend(f"ignored: {item}" for item in unexpected_ignored)
        raise SunshineCloudError(
            "Forge source contains unexpected local or ignored files: " + "; ".join(details)
        )
    repositories_root = application / "repositories"
    if repositories_root.is_symlink() or not repositories_root.is_dir():
        raise SunshineCloudError(f"Forge pinned repositories directory is missing or unsafe: {repositories_root}")
    repository_pins = expected_repositories or {
        item["name"]: item["commit"] for item in manifest.repositories
    }
    expected_names = {item["name"] for item in manifest.repositories}
    if set(repository_pins) != expected_names:
        raise SunshineCloudError(
            "installed Forge auxiliary repository set differs from the current adapter contract"
        )
    for repository in manifest.repositories:
        _verify_repository(
            repositories_root / repository["name"],
            repository["url"],
            repository_pins[repository["name"]],
        )
    config_states = application / "config_states"
    if config_states.is_symlink() or (config_states.exists() and not config_states.is_dir()):
        raise SunshineCloudError(f"Forge config_states path is unsafe: {config_states}")
    if config_states.exists():
        _assert_no_symlinks(config_states)


@contextmanager
def _application_source(
    manifest: Manifest,
    *,
    previous_record: dict | None = None,
) -> Iterator[Path]:
    """Stage and verify source plus nested repositories; preserve config_states."""
    application = Path(manifest.application_path)
    assert_no_symlink_components(application.parent)
    application.parent.mkdir(parents=True, exist_ok=True)
    if application.is_symlink():
        raise SunshineCloudError(f"refusing to replace Forge source symlink: {application}")
    if application.exists():
        if not (application / ".git").is_dir():
            raise SunshineCloudError(
                f"refusing to replace unmanaged Forge source directory: {application}"
            )
        if previous_record is None:
            _verify_source(application, manifest)
        else:
            _verify_source(
                application,
                manifest,
                expected_commit=previous_record.get("commit"),
                expected_repositories=previous_record.get("repositories"),
            )

    staging = application.parent / f".{application.name}.source-{uuid.uuid4().hex}"
    backup: Path | None = None
    persistent_backup: Path | None = None
    try:
        _clone_at_commit(manifest.repository, manifest.commit, staging)
        _install_pinned_repositories(staging, manifest)
        old_config_states = application / "config_states"
        persistent_config_states = Path(manifest.data_path) / "config_states"
        assert_no_symlink_components(persistent_config_states)
        if old_config_states.exists() and persistent_config_states.exists():
            raise SunshineCloudError(
                f"both source and persistent Forge config_states exist; refusing ambiguous recovery: "
                f"{old_config_states}, {persistent_config_states}"
            )
        restore_persistent_config_states = (
            not old_config_states.exists() and persistent_config_states.exists()
        )
        preserved_config_states = old_config_states if old_config_states.exists() else persistent_config_states
        if preserved_config_states.exists():
            _assert_no_symlinks(preserved_config_states)
            shutil.copytree(preserved_config_states, staging / "config_states", symlinks=False)
        (staging / "config_states").mkdir(mode=0o750, exist_ok=True)
        _verify_source(staging, manifest)

        if application.exists():
            backup = application.parent / f".{application.name}.backup-{uuid.uuid4().hex}"
            os.replace(application, backup)
        try:
            os.replace(staging, application)
        except OSError:
            if backup is not None and backup.exists():
                os.replace(backup, application)
                backup = None
            raise

        try:
            # Move the persistent copy out of its canonical location before the
            # transaction is committed. If the install fails, it can be restored
            # atomically; after success, cleanup failure leaves only a hidden
            # recovery copy rather than two competing config_states directories.
            if restore_persistent_config_states:
                persistent_backup = (
                    persistent_config_states.parent
                    / f".{persistent_config_states.name}.backup-{uuid.uuid4().hex}"
                )
                os.replace(persistent_config_states, persistent_backup)
            yield application
        except BaseException as exc:
            rollback_errors = []
            if application.exists():
                try:
                    shutil.rmtree(application)
                except Exception as rollback_error:
                    rollback_errors.append(f"remove staged source {application}: {rollback_error}")
            if backup is not None and backup.exists():
                try:
                    os.replace(backup, application)
                    backup = None
                except Exception as rollback_error:
                    rollback_errors.append(f"restore previous source {application}: {rollback_error}")
            if persistent_backup is not None and persistent_backup.exists():
                try:
                    os.replace(persistent_backup, persistent_config_states)
                    persistent_backup = None
                except Exception as rollback_error:
                    rollback_errors.append(
                        f"restore persistent config_states {persistent_config_states}: {rollback_error}"
                    )
            if rollback_errors:
                raise SunshineCloudError(
                    f"Forge source transaction failed: {exc}; rollback incomplete: "
                    + "; ".join(rollback_errors)
                ) from exc
            raise
        else:
            for cleanup_path, description in (
                (persistent_backup, "persistent config_states recovery copy"),
                (backup, "previous Forge source backup"),
            ):
                if cleanup_path is None or not cleanup_path.exists():
                    continue
                try:
                    shutil.rmtree(cleanup_path)
                except Exception as cleanup_error:
                    logging.getLogger("sunshinecloud.forge").warning(
                        "Forge source transaction committed, but %s cleanup failed; "
                        "leaving recovery copy at %s: %s",
                        description,
                        cleanup_path,
                        cleanup_error,
                    )
                else:
                    if cleanup_path == persistent_backup:
                        persistent_backup = None
                    elif cleanup_path == backup:
                        backup = None
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


class ForgeAdapter(ApplicationAdapter):
    """Forge-specific lifecycle policy using shared SunshineCloud primitives."""

    @property
    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            compute_backends=self.manifest.compute_backends,
            default_compute_backend="cpu",
            installation_report=True,
            service_reconfiguration=True,
        )

    @property
    def launch_command(self) -> tuple[str, ...]:
        record = self._installation_record()
        if record is None:
            raise SunshineCloudError("Forge cannot launch without a trusted installation record")
        backend = record.get("backend")
        if backend not in self.manifest.compute_backends:
            raise SunshineCloudError("Forge installation record contains an unsupported backend")
        self._require_gpu(backend)
        command = list(self.manifest.launch_command)
        if backend == "cpu":
            command.extend(["--always-cpu", "--skip-torch-cuda-test"])
        return tuple(command)

    def _state_path(self) -> Path:
        return STATE_DIR / f"{self.manifest.id}.json"

    def _installation_record(self) -> dict | None:
        path = self._state_path()
        assert_no_symlink_components(path)
        if path.is_symlink():
            raise SunshineCloudError(f"Forge installation record must not be a symlink: {path}")
        if not path.is_file():
            return None
        metadata = path.stat(follow_symlinks=False)
        expected_group = grp.getgrnam("micromamba").gr_gid
        if (
            metadata.st_uid != 0
            or metadata.st_gid != expected_group
            or stat.S_IMODE(metadata.st_mode) != 0o640
            or metadata.st_mode & 0o022
        ):
            raise SunshineCloudError(
                f"Forge installation record has unsafe ownership or permissions: {path}"
            )
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SunshineCloudError(f"invalid Forge installation record {path}: {exc}") from exc
        if not isinstance(value, dict):
            raise SunshineCloudError(f"invalid Forge installation record {path}: expected an object")
        return value

    def _write_record(self, record: dict) -> None:
        path = self._state_path()
        record_install(path, record)
        os.chown(path, 0, grp.getgrnam("micromamba").gr_gid)
        os.chmod(path, 0o640)

    def _require_gpu(self, backend: str, *, allow_missing: bool = False) -> bool:
        if not backend.startswith("cuda-"):
            return True
        status = nvidia_status()
        if not status.get("gpu_present"):
            if allow_missing:
                return False
            raise SunshineCloudError(
                f"Forge backend {backend} requires a visible NVIDIA GPU; "
                "install/enable the NVIDIA driver or select the CPU backend"
            )
        validate_cuda_backend_host(backend, status)
        return True

    def _data_root(self, *, create: bool = False) -> Path:
        path = Path(self.manifest.data_path)
        assert_no_symlink_components(path)
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise SunshineCloudError(f"Forge data path is not a safe directory: {path}")
        account = pwd.getpwnam(self.manifest.user)
        if create and not path.exists():
            path.mkdir(parents=True, mode=0o750)
            os.chown(path, account.pw_uid, account.pw_gid)
            os.chmod(path, 0o750)
        if path.exists():
            metadata = path.stat(follow_symlinks=False)
            if metadata.st_uid != account.pw_uid or metadata.st_gid != account.pw_gid:
                raise SunshineCloudError(
                    f"refusing to change ownership of existing Forge user data: {path}"
                )
            if metadata.st_mode & 0o002:
                raise SunshineCloudError(f"Forge data directory must not be world-writable: {path}")
        return path

    def _ensure_data_directories(self, data: Path) -> None:
        account = pwd.getpwnam(self.manifest.user)
        for name in _PERSISTENT_DATA_DIRS:
            directory = data / name
            assert_no_symlink_components(directory)
            if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
                raise SunshineCloudError(f"Forge persistent data path is unsafe: {directory}")
            if not directory.exists():
                directory.mkdir(mode=0o750)
                os.chown(directory, account.pw_uid, account.pw_gid)
                os.chmod(directory, 0o750)
                continue
            metadata = directory.stat(follow_symlinks=False)
            if metadata.st_uid != account.pw_uid or metadata.st_gid != account.pw_gid:
                raise SunshineCloudError(
                    f"refusing to change ownership of existing Forge user data: {directory}"
                )
            if metadata.st_mode & 0o002:
                raise SunshineCloudError(f"Forge user data must not be world-writable: {directory}")

    def _prepare_config_states(self, application: Path, *, adopt: bool = False) -> None:
        directory = application / "config_states"
        assert_no_symlink_components(directory)
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise SunshineCloudError(f"Forge config_states path is unsafe: {directory}")
        _assert_no_symlinks(directory)
        existed = directory.exists()
        directory.mkdir(mode=0o750, exist_ok=True)
        account = pwd.getpwnam(self.manifest.user)
        if adopt or not existed:
            os.chown(directory, account.pw_uid, account.pw_gid)
            os.chmod(directory, 0o750)
        else:
            root_metadata = directory.stat(follow_symlinks=False)
            if root_metadata.st_uid != account.pw_uid or root_metadata.st_gid != account.pw_gid:
                raise SunshineCloudError(
                    f"Forge config_states root is not owned by {self.manifest.user}: {directory}"
                )
        root_stat = directory.stat(follow_symlinks=False)
        if not adopt and (root_stat.st_mode & 0o002):
            raise SunshineCloudError(f"Forge config_states directory must not be world-writable: {directory}")
        for current, directories, files in os.walk(directory, followlinks=False):
            for name in tuple(directories) + tuple(files):
                item = Path(current) / name
                if item.is_symlink():
                    raise SunshineCloudError(f"Forge config_states contains a symbolic link: {item}")
                metadata = item.stat(follow_symlinks=False)
                if not adopt and (metadata.st_mode & 0o002):
                    raise SunshineCloudError(f"Forge config_states entry must not be world-writable: {item}")
                if adopt:
                    os.chown(item, account.pw_uid, account.pw_gid)
                    os.chmod(item, 0o750 if item.is_dir() else 0o640)
                elif metadata.st_uid != account.pw_uid or metadata.st_gid != account.pw_gid:
                    raise SunshineCloudError(
                        f"Forge config_states entry is not owned by {self.manifest.user}: {item}"
                    )

    def _configure_git_safe_directory(self, application: Path, data: Path) -> None:
        """Trust only the verified Forge checkout and its three pinned repos."""
        account = pwd.getpwnam(self.manifest.user)
        if data.is_symlink() or not data.is_dir() or data.stat().st_uid != account.pw_uid:
            raise SunshineCloudError(f"Forge service HOME is missing or unsafe: {data}")
        config = data / ".gitconfig"
        if config.is_symlink() or (config.exists() and not config.is_file()):
            raise SunshineCloudError(f"Forge Git global config is unsafe: {config}")
        if config.exists():
            owner = config.stat().st_uid
            if owner == 0:
                os.chown(config, account.pw_uid, account.pw_gid)
            elif owner != account.pw_uid:
                raise SunshineCloudError(f"Forge Git global config has unexpected owner: {config}")
            os.chmod(config, 0o600)
        runuser = shutil.which("runuser")
        if not runuser:
            raise SunshineCloudError("runuser is required to configure Forge Git safe.directory")
        command = [
            runuser, "--user", self.manifest.user, "--", "env", f"HOME={data}",
            "git", "config", "--file", str(config), "--no-includes",
        ]
        result = run([*command, "--get-all", "safe.directory"], cwd=data, check=False)
        if result.returncode not in (0, 1):
            raise SunshineCloudError(
                f"could not read Forge Git safe.directory settings: {result.stdout.strip()}"
            )
        trusted = {line.strip() for line in result.stdout.splitlines() if line.strip()}
        paths = [
            application,
            *(application / "repositories" / item["name"] for item in self.manifest.repositories),
        ]
        for path in paths:
            if path.is_symlink() or not path.is_dir():
                raise SunshineCloudError(f"cannot trust missing or unsafe Forge Git checkout: {path}")
            value = str(path)
            if value not in trusted:
                run([*command, "--add", "safe.directory", value], cwd=data)
                trusted.add(value)
        os.chown(config, account.pw_uid, account.pw_gid)
        os.chmod(config, 0o600)
        metadata = config.stat(follow_symlinks=False)
        if metadata.st_uid != account.pw_uid or metadata.st_gid != account.pw_gid or stat.S_IMODE(metadata.st_mode) != 0o600:
            raise SunshineCloudError(f"Forge Git global config ownership/mode is unsafe: {config}")

    def _validate_torch(
        self,
        backend: str,
        python: Path,
        *,
        expected_spec: dict | None = None,
    ) -> None:
        spec = expected_spec or self.manifest.pytorch[backend]
        script = (
            "import json, torch, torchvision, torchaudio; "
            "print(json.dumps({'torch':torch.__version__.split('+')[0], "
            "'torchvision':torchvision.__version__.split('+')[0], "
            "'torchaudio':torchaudio.__version__.split('+')[0], "
            "'cuda':torch.version.cuda}))"
        )
        result = run([str(python), "-B", "-c", script])
        try:
            actual = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise SunshineCloudError("Forge PyTorch validation returned invalid JSON") from exc
        expected = {
            "torch": spec["torch"] if isinstance(spec, dict) else spec.torch,
            "torchvision": spec["torchvision"] if isinstance(spec, dict) else spec.torchvision,
            "torchaudio": spec["torchaudio"] if isinstance(spec, dict) else spec.torchaudio,
            "cuda": spec["cuda"] if isinstance(spec, dict) else spec.cuda,
        }
        if actual != expected:
            raise SunshineCloudError(
                f"Forge PyTorch runtime mismatch: expected {expected}, got {actual}"
            )
        runuser = shutil.which("runuser")
        if not runuser:
            raise SunshineCloudError("runuser is required for Forge service-user import validation")
        run(
            [
                runuser, "--user", self.manifest.user, "--", "env",
                f"HOME={self.manifest.data_path}",
                f"PATH={python.parent}:/usr/bin:/bin",
                "PYTHONNOUSERSITE=1",
                "PYTHONDONTWRITEBYTECODE=1",
                (
                    f"COMMANDLINE_ARGS=--data-dir {self.manifest.data_path} "
                    f"--skip-prepare-environment --disable-xformers "
                    f"--server-name 127.0.0.1 --port {self.manifest.port} --always-cpu"
                ),
                str(python), "-B", "-c",
                "import modules.paths; import modules.launch_utils; import modules.shared; "
                "import backend.memory_management; import clip; import gradio",
            ],
            cwd=Path(self.manifest.application_path),
        )

    def validate(self, backend: str | None = None) -> None:
        if backend is None or backend not in self.manifest.compute_backends:
            raise SunshineCloudError(
                "Forge requires one of these compute backends: "
                + ", ".join(self.manifest.compute_backends)
            )
        validate_backend(backend)
        self._require_gpu(backend, allow_missing=True)
        if shutil.which("git") is None:
            raise SunshineCloudError("git is required to install Forge")
        ensure_core_tools()
        if not Path("/usr/bin/supervisorctl").is_file() or not supervisor.MAIN_CONFIG.is_file():
            raise SunshineCloudError("Supervisor is required to install Forge")
        assert_no_symlink_components(Path(self.manifest.application_path).parent)
        if not Path(self.manifest.application_path).parent.is_dir():
            Path(self.manifest.application_path).parent.mkdir(parents=True, exist_ok=True)
        try:
            pwd.getpwnam(self.manifest.user)
            grp.getgrnam(self.manifest.user)
            grp.getgrnam("micromamba")
        except KeyError as exc:
            raise SunshineCloudError(f"Forge service account or micromamba group is missing: {exc}") from exc

    def _installation_report(self) -> dict:
        state_path = self._state_path()
        application = Path(self.manifest.application_path)
        environment = Path(self.manifest.environment_path)
        data = Path(self.manifest.data_path)
        config = supervisor.CONFIG_DIR / f"{self.manifest.supervisor_program}.conf"
        if state_path.is_symlink():
            return {"state": "incomplete", "issues": [f"installation record is a symlink: {state_path}"]}
        if not state_path.exists():
            leftovers = [path for path in (application, environment, config) if path.exists() or path.is_symlink()]
            if leftovers:
                return {"state": "incomplete", "issues": [
                    "installation record is missing",
                    *[f"orphaned managed component exists: {path}" for path in leftovers],
                ]}
            return {"state": "not-installed", "issues": []}
        try:
            record = self._installation_record()
        except SunshineCloudError as exc:
            return {"state": "incomplete", "issues": [str(exc)]}
        required = (
            "application", "version", "commit", "backend", "python",
            "python_requirement", "pytorch", "dependencies", "conda_packages",
            "repositories", "application_path", "environment_path", "data_path",
            "healthcheck", "service_state",
        )
        issues = [f"installation record is missing required field: {key}" for key in required if key not in record]
        expected = {
            "application": self.manifest.id,
            "application_path": str(application),
            "environment_path": str(environment),
            "data_path": str(data),
        }
        for key, value in expected.items():
            if record.get(key) != value:
                issues.append(f"installation record {key} does not match the Forge manifest")
        if not isinstance(record.get("version"), str) or not re.fullmatch(r"[A-Za-z0-9._+-]{1,128}", record["version"]):
            issues.append("Forge installation record version is invalid")
        if not isinstance(record.get("commit"), str) or not re.fullmatch(r"[0-9a-f]{40}", record["commit"]):
            issues.append("Forge installation record commit is invalid")
        backend = record.get("backend")
        if backend not in self.manifest.compute_backends:
            issues.append("Forge installation record backend is invalid")
        if not isinstance(record.get("dependencies"), list) or not isinstance(record.get("conda_packages"), list):
            issues.append("Forge package inventories are invalid")
        expected_repository_names = {item["name"] for item in self.manifest.repositories}
        repository_inventory = record.get("repositories")
        if (
            not isinstance(repository_inventory, dict)
            or set(repository_inventory) != expected_repository_names
            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value)
                   for value in repository_inventory.values())
        ):
            issues.append("Forge repository inventory is invalid")
        healthcheck = record.get("healthcheck")
        if (
            not isinstance(healthcheck, dict)
            or healthcheck.get("type") != "http"
            or not isinstance(healthcheck.get("path"), str)
            or not healthcheck["path"].startswith("/")
        ):
            issues.append("Forge healthcheck record is invalid")
        if record.get("service_state") not in ("installed", "stopped", "running"):
            issues.append("Forge service state in installation record is invalid")
        if application.is_symlink() or not application.is_dir():
            issues.append(f"Forge source directory is missing or unsafe: {application}")
        else:
            try:
                if isinstance(repository_inventory, dict):
                    _verify_source(
                        application,
                        self.manifest,
                        expected_commit=record.get("commit"),
                        expected_repositories=repository_inventory,
                    )
                self._prepare_config_states(application)
            except (SunshineCloudError, OSError) as exc:
                issues.append(f"Forge source validation failed: {exc}")
        try:
            python_requirement = record.get("python_requirement")
            if not isinstance(python_requirement, str) or not re.fullmatch(r"3\.\d+(?:\.\d+)?", python_requirement):
                raise SunshineCloudError("Forge installation record Python requirement is invalid")
            env = validate_python_environment(
                environment, python_requirement, application_id=self.manifest.id,
                require_root_owned_metadata=True,
            )
            if record.get("python") != env.python_version:
                issues.append("Forge Python version does not match the installation record")
            if record.get("dependencies") != list(env.packages):
                issues.append("Forge uv inventory does not match the managed prefix")
            if record.get("conda_packages") != list(env.conda_packages):
                issues.append("Forge Micromamba inventory does not match the managed prefix")
            if backend in self.manifest.compute_backends:
                expected_torch = record.get("pytorch")
                if (
                    not isinstance(expected_torch, dict)
                    or not isinstance(expected_torch.get("torch"), str)
                    or not isinstance(expected_torch.get("torchvision"), str)
                    or (expected_torch.get("cuda") is not None and not re.fullmatch(r"\d+\.\d+", str(expected_torch.get("cuda"))))
                ):
                    issues.append("Forge PyTorch plan in installation record is invalid")
                else:
                    self._validate_torch(backend, env.python, expected_spec=expected_torch)
        except (SunshineCloudError, OSError) as exc:
            issues.append(f"Forge Python environment validation failed: {exc}")
        try:
            data_stat = data.stat(follow_symlinks=False)
            account = pwd.getpwnam(self.manifest.user)
            if data.is_symlink() or not data.is_dir() or data_stat.st_uid != account.pw_uid or data_stat.st_gid != account.pw_gid or data_stat.st_mode & 0o002:
                raise SunshineCloudError(f"Forge persistent data root has unsafe ownership or permissions: {data}")
            self._ensure_data_directories(data)
        except (OSError, KeyError, SunshineCloudError) as exc:
            issues.append(str(exc))
        if config.is_symlink() or not config.is_file():
            issues.append(f"Forge Supervisor configuration is missing or unsafe: {config}")
        if issues:
            return {"state": "incomplete", "issues": issues}
        try:
            service_status = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
        except SunshineCloudError as exc:
            return {"state": "incomplete", "issues": [f"Supervisor status failed: {exc}"]}
        if "RUNNING" in service_status:
            return {"state": "running" if self.healthcheck() else "unhealthy",
                    "issues": [] if self.healthcheck() else ["Forge process is running but HTTP readiness failed"]}
        if "STOPPED" in service_status:
            return {"state": "installed" if record.get("service_state") == "installed" else "stopped", "issues": []}
        return {"state": "unhealthy", "issues": [f"unexpected Supervisor state: {service_status}"]}

    def installation_report(self) -> dict:
        return self._installation_report()

    def _set_service_state(self, state: str) -> None:
        if os.geteuid() != 0:
            return
        record = self._installation_record()
        if record is not None:
            record["service_state"] = state
            self._write_record(record)

    def install(self, backend: str | None = None, *, force: bool = False, defer_start: bool = False) -> None:
        require_administrator()
        self.validate(backend)
        with application_lock(self.manifest.id):
            report = self._installation_report()
            previous_record = self._installation_record()
            if previous_record is not None and not force:
                raise SunshineCloudError("Forge is already installed; use sunshinecloud-admin upgrade forge")
            if previous_record is None and report["state"] != "not-installed":
                raise SunshineCloudError(
                    "Forge has orphaned or unmanaged components; inspect and recover them before installing"
                )
            if force and report["state"] not in ("running", "stopped", "installed", "unhealthy"):
                raise SunshineCloudError(
                    f"cannot upgrade Forge from state {report['state']}: " + "; ".join(report["issues"])
                )
            previous_state = self._state_path().read_bytes() if self._state_path().is_file() else None
            was_running = False
            service_config_generated = False
            if previous_record is not None:
                was_running = _service_is_active(supervisor.control(
                    self.manifest.supervisor_program, "status", self.manifest.id
                ))
            config_snapshot = supervisor.config_snapshot(self.manifest)
            data = self._data_root(create=True)
            self._data_root()
            self._ensure_data_directories(data)
            try:
                if was_running:
                    supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)
                install_system_packages(self.manifest.system_packages)
                with _application_source(self.manifest, previous_record=previous_record) as application:
                    requirements = [application / name for name in self.manifest.requirements]

                    def configure(staging: Path) -> None:
                        spec = self.manifest.pytorch[backend]
                        install_pytorch(staging, spec)
                        # Forge requirements_versions.txt includes a bare torch
                        # requirement. Exclude all PyTorch packages so the
                        # manifest's exact wheel pair cannot be overwritten.
                        install_python_requirements(
                            staging, requirements,
                            exclude=frozenset({"torch", "torchvision", "torchaudio"}),
                            extra_requirements=self.manifest.python_requirements,
                        )
                        install_python_packages(staging, self.manifest.python_packages)

                    with create_python_environment(
                        self.manifest.environment_path, self.manifest.python,
                        application_id=self.manifest.id,
                        dependency_input=self.manifest.commit,
                        configure=configure,
                    ):
                        environment = Path(self.manifest.environment_path)
                        secure_tree(environment, group_name=self.manifest.user, owner_name=self.manifest.user)
                        secure_runtime_metadata(environment)
                        secure_tree(application)
                        verify_application_permissions(
                            application, environment, data,
                            environment_user=self.manifest.user,
                            environment_group=self.manifest.user,
                        )
                        self._prepare_config_states(application, adopt=True)
                        self._configure_git_safe_directory(application, data)
                        validated = validate_python_environment(
                            environment, self.manifest.python,
                            application_id=self.manifest.id,
                            require_root_owned_metadata=True,
                        )
                        self._validate_torch(backend, validated.python)
                        gpu_available = self._require_gpu(backend, allow_missing=True)
                        defer_start = defer_start or (backend.startswith("cuda-") and not gpu_available)
                        self._write_record({
                            "application": self.manifest.id,
                            "name": self.manifest.name,
                            "version": self.manifest.version,
                            "commit": self.manifest.commit,
                            "backend": backend,
                            "python": validated.python_version,
                            "python_requirement": self.manifest.python,
                            "pytorch": {
                                "torch": self.manifest.pytorch[backend].torch,
                                "torchvision": self.manifest.pytorch[backend].torchvision,
                                "torchaudio": self.manifest.pytorch[backend].torchaudio,
                                "index_url": self.manifest.pytorch[backend].index_url,
                                "cuda": self.manifest.pytorch[backend].cuda,
                                "verification": self.manifest.pytorch[backend].verification,
                                "note": self.manifest.pytorch[backend].note,
                            },
                            "dependencies": list(validated.packages),
                            "conda_packages": list(validated.conda_packages),
                            "repositories": {item["name"]: item["commit"] for item in self.manifest.repositories},
                            "application_path": str(application),
                            "environment_path": str(environment),
                            "data_path": str(data),
                            "healthcheck": {"type": self.manifest.healthcheck_type, "path": self.manifest.healthcheck_path},
                            "service_state": "installed",
                        })
                        supervisor.generate_config(self.manifest, autostart=not defer_start)
                        service_config_generated = True
                        current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
                        if defer_start:
                            if _service_is_active(current):
                                supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)
                            self._set_service_state("installed")
                            logging.getLogger("sunshinecloud.install").info(
                                "Forge software environment installed; service start deferred until model preload verification or compatible GPU availability"
                            )
                            return
                        if not _service_is_active(current):
                            supervisor.control(self.manifest.supervisor_program, "start", self.manifest.id)
                        if not self.wait_for_healthcheck():
                            raise SunshineCloudError("Forge did not become ready at its HTTP health endpoint")
                        if not was_running:
                            supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)
                            self._set_service_state("installed")
                        else:
                            self._set_service_state("running")
            except Exception as exc:
                rollback_errors = []
                try:
                    supervisor.restore_config(self.manifest, config_snapshot)
                except Exception as rollback_error:
                    rollback_errors.append(f"Supervisor configuration: {rollback_error}")
                try:
                    if previous_state is None:
                        self._state_path().unlink(missing_ok=True)
                    else:
                        temporary = self._state_path().with_suffix(".rollback")
                        temporary.write_bytes(previous_state)
                        os.chmod(temporary, 0o640)
                        os.chown(temporary, 0, grp.getgrnam("micromamba").gr_gid)
                        os.replace(temporary, self._state_path())
                except Exception as rollback_error:
                    rollback_errors.append(f"installation record: {rollback_error}")
                if not rollback_errors:
                    try:
                        if was_running:
                            supervisor.control(
                                self.manifest.supervisor_program, "start", self.manifest.id
                            )
                            if not self.wait_for_healthcheck():
                                rollback_errors.append(
                                    "previous Forge instance did not recover HTTP readiness"
                                )
                        elif service_config_generated:
                            try:
                                supervisor.control(
                                    self.manifest.supervisor_program, "stop", self.manifest.id
                                )
                            except SunshineCloudError as stop_error:
                                message = str(stop_error).lower()
                                if "no such process" not in message and "no such group" not in message:
                                    raise
                    except Exception as rollback_error:
                        rollback_errors.append(f"previous service state: {rollback_error}")
                if rollback_errors:
                    raise SunshineCloudError(
                        f"Forge installation failed: {exc}; rollback failed: " + "; ".join(rollback_errors)
                    ) from exc
                raise

    def start(self) -> None:
        with application_lock(self.manifest.id):
            report = self._installation_report()
            if report["state"] not in ("installed", "stopped", "running", "unhealthy"):
                raise NotInstalledError(
                    f"Forge is not ready to start: {report['state']}: " + "; ".join(report["issues"])
                )
            record = self._installation_record()
            if record is None:
                raise NotInstalledError("Forge installation record is missing")
            self._require_gpu(record.get("backend"))
            supervisor.generate_config_for_lifecycle(self.manifest, autostart=True)
            try:
                current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
                if not _service_is_active(current):
                    supervisor.control(self.manifest.supervisor_program, "start", self.manifest.id)
                if not self.wait_for_healthcheck():
                    raise SunshineCloudError("Forge failed its HTTP readiness check")
            except Exception as exc:
                rollback_errors = []
                service_stopped = False
                try:
                    current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
                    if _service_is_active(current):
                        supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)
                        current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
                    service_stopped = not _service_is_active(current)
                    if not service_stopped:
                        rollback_errors.append("Forge process remains active after stop request")
                except Exception as rollback_error:
                    rollback_errors.append(f"stop failed Forge process: {rollback_error}")
                try:
                    supervisor.generate_config_for_lifecycle(self.manifest, autostart=False)
                except Exception as rollback_error:
                    rollback_errors.append(f"disable Supervisor autostart: {rollback_error}")
                try:
                    self._set_service_state("stopped" if service_stopped else "unhealthy")
                except Exception as rollback_error:
                    rollback_errors.append(f"record failed service state: {rollback_error}")
                if rollback_errors:
                    raise SunshineCloudError(
                        f"Forge start failed: {exc}; rollback incomplete: " + "; ".join(rollback_errors)
                    ) from exc
                raise SunshineCloudError(
                    f"Forge start failed: {exc}; service was stopped and autostart disabled"
                ) from exc
            self._set_service_state("running")

    def stop(self) -> None:
        with application_lock(self.manifest.id):
            report = self._installation_report()
            if report["state"] not in ("installed", "stopped", "running", "unhealthy"):
                raise NotInstalledError(f"Forge is not installed: {report['state']}")
            supervisor.generate_config_for_lifecycle(self.manifest, autostart=False)
            current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
            if _service_is_active(current):
                supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)
            self._set_service_state("stopped")

    def restart(self) -> None:
        with application_lock(self.manifest.id):
            report = self._installation_report()
            if report["state"] not in ("installed", "stopped", "running", "unhealthy"):
                raise NotInstalledError(f"Forge is not installed: {report['state']}")
            record = self._installation_record()
            if record is None:
                raise NotInstalledError("Forge installation record is missing")
            self._require_gpu(record.get("backend"))
            supervisor.generate_config_for_lifecycle(self.manifest, autostart=True)
            try:
                current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
                if "RUNNING" in current:
                    supervisor.control(self.manifest.supervisor_program, "restart", self.manifest.id)
                elif not _service_is_active(current):
                    supervisor.control(self.manifest.supervisor_program, "start", self.manifest.id)
                if not self.wait_for_healthcheck():
                    raise SunshineCloudError("Forge failed HTTP readiness after restart")
            except Exception as exc:
                rollback_errors = []
                service_stopped = False
                try:
                    current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
                    if _service_is_active(current):
                        supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)
                        current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
                    service_stopped = not _service_is_active(current)
                    if not service_stopped:
                        rollback_errors.append("Forge process remains active after stop request")
                except Exception as rollback_error:
                    rollback_errors.append(f"stop failed Forge process: {rollback_error}")
                try:
                    supervisor.generate_config_for_lifecycle(self.manifest, autostart=False)
                except Exception as rollback_error:
                    rollback_errors.append(f"disable Supervisor autostart: {rollback_error}")
                try:
                    self._set_service_state("stopped" if service_stopped else "unhealthy")
                except Exception as rollback_error:
                    rollback_errors.append(f"record failed service state: {rollback_error}")
                if rollback_errors:
                    raise SunshineCloudError(
                        f"Forge restart failed: {exc}; rollback incomplete: " + "; ".join(rollback_errors)
                    ) from exc
                raise SunshineCloudError(
                    f"Forge restart failed: {exc}; service was stopped and autostart disabled"
                ) from exc
            self._set_service_state("running")

    def status(self) -> str:
        report = self._installation_report()
        details = "; ".join(report["issues"])
        return f"{report['state']}: {details}" if details else report["state"]

    def logs(self, lines: int = 200) -> str:
        if not isinstance(lines, int) or isinstance(lines, bool) or lines < 1:
            raise SunshineCloudError("log line count must be a positive integer")
        path = Path("/var/log/sunshinecloud/forge.log")
        assert_no_symlink_components(path)
        if path.is_symlink() or not path.is_file():
            raise SunshineCloudError(f"Forge log file is missing or unsafe: {path}")
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])

    def healthcheck(self) -> bool:
        url = f"http://127.0.0.1:{self.manifest.port}{self.manifest.healthcheck_path}"
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                return (
                    response.geturl() == url
                    and response.status in self.manifest.healthcheck_statuses
                )
        except (OSError, urllib.error.URLError, TimeoutError):
            return False

    def wait_for_healthcheck(self, timeout: float = 180, interval: float = 2) -> bool:
        return supervisor.wait_for_running_healthcheck(
            self.manifest.supervisor_program,
            self.manifest.id,
            self.healthcheck,
            timeout=timeout,
            interval=interval,
        )

    def upgrade(self, backend: str | None = None, *, defer_start: bool = False) -> None:
        report = self._installation_report()
        if report["state"] not in ("installed", "stopped", "running", "unhealthy"):
            raise NotInstalledError(f"Forge cannot be upgraded from {report['state']}: " + "; ".join(report["issues"]))
        record = self._installation_record()
        self.install(backend or (record or {}).get("backend"), force=True, defer_start=defer_start)

    def reconfigure_service(self) -> bool:
        """Rebuild Supervisor integration after package upgrade/removal.

        Debian upgrades may leave the service running; stop it before touching
        source/config-state ownership. Debian remove may also have removed the
        Supervisor program, so the durable installation record is the fallback
        for restoring the desired running/stopped state.
        """
        require_administrator()
        with application_lock(self.manifest.id):
            record = self._installation_record()
            if record is None:
                return False

            manager_running = supervisor.manager_is_running()
            was_running = record.get("service_state") == "running"
            if manager_running:
                try:
                    current = supervisor.control(
                        self.manifest.supervisor_program, "status", self.manifest.id
                    )
                    was_running = _service_is_active(current) or was_running
                    if _service_is_active(current):
                        supervisor.control(
                            self.manifest.supervisor_program, "stop", self.manifest.id
                        )
                        current = supervisor.control(
                            self.manifest.supervisor_program, "status", self.manifest.id
                        )
                        if "STOPPED" not in current:
                            raise SunshineCloudError(
                                f"Forge service did not stop before reconfiguration: {current}"
                            )
                except SunshineCloudError as exc:
                    # The Debian prerm may already have removed the program
                    # from Supervisor. Do not swallow unrelated RPC/permission errors.
                    message = str(exc).lower()
                    if "no such process" not in message and "no such group" not in message:
                        raise

            application = Path(self.manifest.application_path)
            environment = Path(self.manifest.environment_path)
            data = self._data_root()
            self._ensure_data_directories(data)
            assert_no_symlink_components(application)
            assert_no_symlink_components(environment)
            _verify_source(
                application,
                self.manifest,
                expected_commit=record.get("commit"),
                expected_repositories=record.get("repositories"),
            )
            secure_tree(environment, group_name=self.manifest.user, owner_name=self.manifest.user)
            secure_runtime_metadata(environment)
            secure_tree(application)
            verify_application_permissions(
                application,
                environment,
                data,
                environment_user=self.manifest.user,
                environment_group=self.manifest.user,
            )
            self._prepare_config_states(application, adopt=True)
            self._configure_git_safe_directory(application, data)
            python_requirement = record.get("python_requirement")
            if not isinstance(python_requirement, str):
                raise SunshineCloudError("Forge installation record Python requirement is missing")
            validated = validate_python_environment(
                environment,
                python_requirement,
                application_id=self.manifest.id,
                require_root_owned_metadata=True,
            )
            backend = record.get("backend")
            if backend not in self.manifest.compute_backends:
                raise SunshineCloudError("Forge installation record contains an unsupported backend")
            self._validate_torch(backend, validated.python, expected_spec=record.get("pytorch"))
            gpu_available = self._require_gpu(backend, allow_missing=True)
            should_run = was_running and gpu_available

            config_snapshot = supervisor.config_snapshot(self.manifest)
            supervisor.generate_config(
                self.manifest, allow_inactive=True, autostart=should_run
            )
            if not manager_running:
                self._set_service_state(
                    "installed" if backend.startswith("cuda-") and not gpu_available else "stopped"
                )
                return True

            current = supervisor.control(
                self.manifest.supervisor_program, "status", self.manifest.id
            )
            if should_run:
                if not _service_is_active(current):
                    supervisor.control(self.manifest.supervisor_program, "start", self.manifest.id)
                if not self.wait_for_healthcheck():
                    rollback_errors = []
                    try:
                        supervisor.control(
                            self.manifest.supervisor_program, "stop", self.manifest.id
                        )
                    except Exception as rollback_error:
                        rollback_errors.append(f"stop new service: {rollback_error}")
                    try:
                        supervisor.restore_config(self.manifest, config_snapshot)
                    except Exception as rollback_error:
                        rollback_errors.append(f"restore Supervisor config: {rollback_error}")
                    if not rollback_errors:
                        try:
                            supervisor.control(
                                self.manifest.supervisor_program, "start", self.manifest.id
                            )
                            if self.wait_for_healthcheck():
                                self._set_service_state("running")
                            else:
                                self._set_service_state("stopped")
                                rollback_errors.append(
                                    "previous Forge service did not recover HTTP readiness"
                                )
                        except Exception as rollback_error:
                            rollback_errors.append(f"restore previous service state: {rollback_error}")
                    if rollback_errors:
                        raise SunshineCloudError(
                            "Forge reconfiguration failed and rollback was incomplete: "
                            + "; ".join(rollback_errors)
                        )
                    raise SunshineCloudError(
                        "Forge failed HTTP readiness after service reconfiguration; "
                        "previous service state was restored"
                    )
                self._set_service_state("running")
            else:
                if _service_is_active(current):
                    supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)
                self._set_service_state(
                    "installed" if backend.startswith("cuda-") and not gpu_available else "stopped"
                )
            return True

    def _assert_uninstall_ownership(self, record: dict, *, purge_data: bool) -> None:
        state_path = self._state_path()
        assert_no_symlink_components(state_path)
        if state_path.is_symlink() or not state_path.is_file():
            raise SunshineCloudError(f"refusing to uninstall without a regular installation record: {state_path}")
        metadata = state_path.stat(follow_symlinks=False)
        expected_group = grp.getgrnam("micromamba").gr_gid
        if metadata.st_uid != 0 or metadata.st_gid != expected_group or stat.S_IMODE(metadata.st_mode) != 0o640:
            raise SunshineCloudError(f"refusing to uninstall from an untrusted installation record: {state_path}")
        expected = {
            "application": self.manifest.id,
            "application_path": str(self.manifest.application_path),
            "environment_path": str(self.manifest.environment_path),
            "data_path": str(self.manifest.data_path),
        }
        for key, value in expected.items():
            if record.get(key) != value:
                raise SunshineCloudError(f"refusing to uninstall: installation record {key} does not match manifest")
        if not isinstance(record.get("version"), str) or not isinstance(record.get("commit"), str) or not re.fullmatch(r"[0-9a-f]{40}", record["commit"]):
            raise SunshineCloudError("refusing to uninstall: installation record version or commit is invalid")
        repository_inventory = record.get("repositories")
        if not isinstance(repository_inventory, dict):
            raise SunshineCloudError("refusing to uninstall: installation record repository inventory is invalid")
        application = Path(self.manifest.application_path)
        if application.exists():
            _verify_source(
                application,
                self.manifest,
                expected_commit=record["commit"],
                expected_repositories=repository_inventory,
            )
            config_states = application / "config_states"
            if config_states.exists():
                _assert_no_symlinks(config_states)
                self._prepare_config_states(application)
        environment = Path(self.manifest.environment_path)
        if environment.exists():
            validate_python_environment_ownership(
                environment, application_id=self.manifest.id, require_root_owned_metadata=True
            )
        if Path(self.manifest.data_path).exists():
            self._data_root()

    def validate_operation(self, operation: str, backend: str | None = None) -> None:
        if operation == "uninstall":
            record = self._installation_record()
            if record is None:
                raise NotInstalledError("Forge is not installed or has no trusted installation record")
            self._assert_uninstall_ownership(record, purge_data=False)
            return
        super().validate_operation(operation, backend)

    def uninstall(self, purge_data: bool = False) -> None:
        require_administrator()
        with application_lock(self.manifest.id):
            record = self._installation_record()
            if record is None:
                raise NotInstalledError("refusing to uninstall Forge without its trusted installation record")
            paths = (
                Path(self.manifest.application_path),
                Path(self.manifest.environment_path),
                Path(self.manifest.data_path),
            )
            for path in paths:
                assert_no_symlink_components(path)
                if path.is_symlink():
                    raise SunshineCloudError(f"refusing to uninstall Forge symlink path: {path}")
            self._assert_uninstall_ownership(record, purge_data=purge_data)
            config_path = supervisor.CONFIG_DIR / f"{self.manifest.supervisor_program}.conf"
            if config_path.is_symlink() or (config_path.exists() and not config_path.is_file()):
                raise SunshineCloudError(f"refusing to remove unsafe Forge Supervisor configuration: {config_path}")
            if config_path.is_file():
                content = config_path.read_text(encoding="utf-8")
                if f"[program:{self.manifest.supervisor_program}]" not in content or "sunshinecloud-internal-run forge" not in content:
                    raise SunshineCloudError("refusing to remove a Supervisor configuration not owned by Forge")

            # Snapshot the managed service configuration before stopping anything:
            # a snapshot/parse failure must not leave a previously running service down.
            config_snapshot = supervisor.config_snapshot(self.manifest)
            was_running = False
            if supervisor.manager_is_running():
                status = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
                was_running = _service_is_active(status)
                if was_running:
                    supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)
                    status = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
                if "STOPPED" not in status:
                    raise SunshineCloudError(f"refusing to remove Forge files before service stop is confirmed: {status}")
            application = Path(self.manifest.application_path)
            environment = Path(self.manifest.environment_path)
            state_path = self._state_path()
            persistent_config_states = Path(self.manifest.data_path) / "config_states"
            persistent_config_states_created = False
            try:
                supervisor.remove_config(self.manifest)
                if not purge_data:
                    source_config_states = application / "config_states"
                    if source_config_states.exists():
                        if persistent_config_states.exists() or persistent_config_states.is_symlink():
                            raise SunshineCloudError(
                                f"refusing to overwrite preserved Forge config_states data: {persistent_config_states}"
                            )
                        _assert_no_symlinks(source_config_states)
                        persistent_config_states_created = True
                        shutil.copytree(source_config_states, persistent_config_states, symlinks=False)
                        account = pwd.getpwnam(self.manifest.user)
                        for current, directories, files in os.walk(persistent_config_states, followlinks=False):
                            for name in tuple(directories) + tuple(files):
                                item = Path(current) / name
                                if item.is_symlink():
                                    raise SunshineCloudError(f"Forge config_states contains a symbolic link: {item}")
                                os.chown(item, account.pw_uid, account.pw_gid)
                                os.chmod(item, 0o750 if item.is_dir() else 0o640)
                        os.chown(persistent_config_states, account.pw_uid, account.pw_gid)
                        os.chmod(persistent_config_states, 0o750)

                # Keep the trusted record until every managed removal has succeeded.
                # Cleanup failures remain failed operations; never report a partial
                # uninstall as successful.
                for path in (application, environment):
                    if path.exists():
                        shutil.rmtree(path)
                if purge_data and Path(self.manifest.data_path).exists():
                    shutil.rmtree(Path(self.manifest.data_path))
                state_path.unlink(missing_ok=True)
            except Exception as exc:
                if persistent_config_states_created and persistent_config_states.exists():
                    shutil.rmtree(persistent_config_states, ignore_errors=True)
                rollback_errors = []
                try:
                    supervisor.restore_config(self.manifest, config_snapshot)
                except Exception as restore_error:
                    rollback_errors.append(f"Supervisor configuration: {restore_error}")
                managed_paths_intact = application.is_dir() and environment.is_dir() and state_path.is_file()
                if was_running:
                    if managed_paths_intact:
                        try:
                            supervisor.control(self.manifest.supervisor_program, "start", self.manifest.id)
                            if not self.wait_for_healthcheck():
                                rollback_errors.append("previous Forge service did not recover HTTP readiness")
                        except Exception as restore_error:
                            rollback_errors.append(f"previous service state: {restore_error}")
                    else:
                        rollback_errors.append(
                            "previous source, environment, or installation record is incomplete after removal failure"
                        )
                elif not managed_paths_intact:
                    rollback_errors.append(
                        "uninstall cleanup partially removed the previous source, environment, or installation record"
                    )
                if rollback_errors:
                    raise SunshineCloudError(
                        f"Forge uninstall failed: {exc}; rollback incomplete: " + "; ".join(rollback_errors)
                    ) from exc
                raise
