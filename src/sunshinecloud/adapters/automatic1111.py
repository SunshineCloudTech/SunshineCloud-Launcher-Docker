import grp
import json
import logging
import os
import pwd
import shutil
import tempfile
from dataclasses import replace
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ..errors import NotInstalledError, SunshineCloudError
from ..hardware import nvidia_status, validate_backend, validate_cuda_backend_host
from ..manifest import Manifest
from ..locks import application_lock
from ..permissions import (
    PERSISTENT_ENTRIES,
    assert_no_symlink_components,
    prepare_user_data,
    require_administrator,
    secure_tree,
    verify_application_permissions,
)
from ..runtime import (
    create_environment,
    ensure_core_tools,
    install_python_packages,
    install_system_packages,
    install_python_requirements,
    install_pytorch,
    record_install,
    run,
)
from ..services import supervisor
from ..services.config_transaction import FileSnapshot
from .base import AdapterCapabilities, ApplicationAdapter


STATE_DIR = Path("/var/lib/sunshinecloud/apps")
LOCK_DIR = Path("/run/lock")


def _installation_lock(application_id: str) -> Iterator[None]:
    """Use the same re-entrant lock as Platform Core orchestration."""
    return application_lock(application_id)


def _clone_at_commit(
    repository: str,
    commit: str,
    target: Path,
    dependency_name: str = "application source",
) -> None:
    staging = target.parent / f".{target.name}.clone-{uuid.uuid4().hex}"
    try:
        if target.exists() or target.is_symlink():
            raise SunshineCloudError(f"refusing to replace existing repository path: {target}")
        staging.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", "--no-checkout", repository, str(staging)])
        run(["git", "checkout", "--detach", commit], cwd=staging)
        actual = run(["git", "rev-parse", "HEAD"], cwd=staging).stdout.strip()
        if actual != commit:
            raise SunshineCloudError(
                f"upstream checkout mismatch for {repository}: expected {commit}, got {actual}"
            )
        os.replace(staging, target)
    except BaseException as exc:
        shutil.rmtree(staging, ignore_errors=True)
        if isinstance(exc, Exception):
            raise SunshineCloudError(
                f"failed to install Git dependency {dependency_name} from {repository} "
                f"at commit {commit}: {exc}"
            ) from exc
        raise


def _assert_repository_has_no_local_files(
    repository: Path,
    *,
    allowed_top_level: frozenset[str] = frozenset(),
    allowed_paths: frozenset[str] = frozenset(),
) -> None:
    result = run(
        [
            "git", "status", "--porcelain=v1", "--untracked-files=all",
            "--ignored=matching",
        ],
        cwd=repository,
    ).stdout
    unexpected = []
    for line in result.splitlines():
        if len(line) < 4:
            continue
        name = line[3:].split(" -> ")[-1].rstrip("/")
        if name in allowed_paths:
            continue
        if name.split("/", 1)[0] not in allowed_top_level:
            unexpected.append(line[3:])
    if unexpected:
        paths = ", ".join(unexpected[:5])
        extra = f" and {len(unexpected) - 5} more" if len(unexpected) > 5 else ""
        raise SunshineCloudError(
            f"repository contains unrecognized tracked, untracked, or ignored files: "
            f"{repository}: {paths}{extra}; move or back up these paths before upgrading"
        )


def _tracked_repository_paths(repository: Path) -> frozenset[str]:
    paths = run(["git", "ls-files", "-z"], cwd=repository).stdout
    return frozenset(path for path in paths.split("\0") if path)


def _configure_git_safe_directory(manifest: Manifest) -> None:
    """Trust only the pinned application and dependency checkouts for the service account."""
    account = pwd.getpwnam(manifest.user)
    home = Path(manifest.data_path)
    application = Path(manifest.application_path)
    repositories = application / "repositories"
    trusted_repositories = list(dict.fromkeys([
        application,
        repositories / "stable-diffusion-webui-assets",
        *(repositories / repository["name"] for repository in manifest.repositories),
    ]))
    if home.is_symlink() or not home.is_dir():
        raise SunshineCloudError(f"service HOME is missing or unsafe: {home}")
    if home.stat().st_uid != account.pw_uid:
        raise SunshineCloudError(
            f"service HOME must be owned by {manifest.user}: {home}"
        )

    config = home / ".gitconfig"
    if config.is_symlink():
        raise SunshineCloudError(f"refusing Git global-config symlink: {config}")
    if config.exists():
        if not config.is_file():
            raise SunshineCloudError(f"Git global config is not a regular file: {config}")
        owner = config.stat().st_uid
        if owner == 0:
            # Repair a root-created config from an earlier manual setup without
            # replacing its existing safe.directory entries or other settings.
            os.chown(config, account.pw_uid, account.pw_gid)
        elif owner != account.pw_uid:
            raise SunshineCloudError(
                f"Git global config is owned by an unexpected account: {config}"
            )
        os.chmod(config, 0o600)
    runuser = shutil.which("runuser")
    if not runuser:
        raise SunshineCloudError("runuser is required to configure the service user's Git settings")

    # Use only the service account's dedicated config file. The invoking
    # administrator may inherit Git/XDG configuration from CI (for example,
    # checkout's safe.directory entry or includeIf directives that reference
    # an inaccessible workspace). Those settings must not affect this check.
    command = [
        runuser, "--user", manifest.user, "--", "env",
        f"HOME={home}", "git", "config", "--file", str(config), "--no-includes",
    ]
    result = run(
        [*command, "--get-all", "safe.directory"],
        cwd=home,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise SunshineCloudError(
            f"could not read {manifest.user}'s Git global safe.directory settings: "
            f"{result.stdout.strip()}"
        )
    trusted_paths = {
        line.strip() for line in result.stdout.splitlines() if line.strip()
    }
    for repository in trusted_repositories:
        trusted_path = str(repository)
        if trusted_path not in trusted_paths:
            run(
                [*command, "--add", "safe.directory", trusted_path],
                cwd=home,
            )
            trusted_paths.add(trusted_path)

    metadata = config.stat()
    if metadata.st_uid != account.pw_uid:
        raise SunshineCloudError(
            f"Git global config is not owned by {manifest.user}: {config}"
        )
    os.chmod(config, 0o600)


@contextmanager
def _application_source(manifest: Manifest) -> Iterator[Path]:
    application = Path(manifest.application_path)
    application.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    staging = application.parent / f".{application.name}.source-{uuid.uuid4().hex}"

    if application.is_symlink():
        raise SunshineCloudError(f"refusing to replace application symlink: {application}")
    if application.exists():
        git_dir = application / ".git"
        if git_dir.is_symlink() or not git_dir.is_dir():
            raise SunshineCloudError(
                f"refusing to replace non-git application path: {application}"
            )
        managed_patch_paths = (
            frozenset({"modules/safe.py"})
            if _is_managed_torch_load_patch(application)
            else frozenset()
        )
        _assert_repository_has_no_local_files(
            application,
            allowed_top_level=frozenset(name for name, _ in PERSISTENT_ENTRIES),
            allowed_paths=managed_patch_paths,
        )
        prepare_user_data(
            application,
            Path(manifest.data_path),
            manifest.user,
            tracked_paths=_tracked_repository_paths(application),
        )

    try:
        _clone_at_commit(
            manifest.repository, manifest.commit, staging, "AUTOMATIC1111 source"
        )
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
            yield application
        except BaseException:
            if application.exists():
                shutil.rmtree(application)
            if backup is not None and backup.exists():
                os.replace(backup, application)
                backup = None
            raise
        else:
            if backup is not None:
                shutil.rmtree(backup, ignore_errors=True)
                backup = None
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _has_checkpoint(manifest: Manifest) -> bool:
    """Check whether the manifest-selected preload checkpoint is available."""
    candidates = [
        Path(manifest.data_path) / "models" / "Stable-diffusion",
        Path(manifest.application_path) / "models" / "Stable-diffusion",
    ]
    root_checkpoint = Path(manifest.application_path) / "model.ckpt"
    if root_checkpoint.is_file():
        return True
    for directory in candidates:
        if directory.is_dir() and any(
            item.is_file() and item.suffix.lower() in {".safetensors", ".ckpt"}
            for item in directory.iterdir()
        ):
            return True
    return False


def _require_checkpoint(manifest: Manifest) -> None:
    if _has_checkpoint(manifest):
        return
    expected = Path(manifest.data_path) / "models" / "Stable-diffusion"
    raise SunshineCloudError(
        "AUTOMATIC1111 has no verified preload checkpoint and cannot start. "
        f"Run the administrator install command with --model to provision it in {expected}. "
        "The standalone download-model command has been removed; model preload is part of installation."
    )


def _patched_safe_source(source: str) -> str | None:
    """Return the one expected managed patch, or None if upstream has drifted."""
    original = "unsafe_torch_load = torch.load"
    patched = (
        "_original_torch_load = torch.load\n"
        "\ndef unsafe_torch_load(filename, *args, **kwargs):\n"
        "    # RestrictedUnpickler has already validated the checkpoint globals.\n"
        "    # PyTorch 2.6+ otherwise defaults to weights_only=True and rejects\n"
        "    # legacy globals explicitly allowed by AUTOMATIC1111's safe loader.\n"
        "    kwargs.setdefault('weights_only', False)\n"
        "    return _original_torch_load(filename, *args, **kwargs)"
    )
    if patched in source:
        return source
    if source.count(original) != 1:
        return None
    return source.replace(original, patched, 1)


def _is_managed_torch_load_patch(repository: Path) -> bool:
    """Recognize only the exact safe.py change derived from this checkout's HEAD."""
    safe_module = repository / "modules" / "safe.py"
    if safe_module.is_symlink() or not safe_module.is_file():
        return False
    try:
        current = safe_module.read_text(encoding="utf-8")
        upstream = run(
            ["git", "show", "HEAD:modules/safe.py"], cwd=repository
        ).stdout
    except (OSError, SunshineCloudError):
        return False
    expected = _patched_safe_source(upstream)
    return expected is not None and current == expected and current != upstream


def _patch_torch_load_compatibility(application: Path) -> None:
    """Keep A1111's restricted checkpoint validation compatible with PyTorch 2.6+."""
    safe_module = application / "modules" / "safe.py"
    if safe_module.is_symlink() or not safe_module.is_file():
        raise SunshineCloudError(
            f"AUTOMATIC1111 safe checkpoint loader is missing or unsafe: {safe_module}"
        )

    source = safe_module.read_text(encoding="utf-8")
    updated = _patched_safe_source(source)
    if updated is None:
        raise SunshineCloudError(
            "AUTOMATIC1111 safe.py no longer matches the expected upstream torch.load "
            "hook; refusing to apply an unreviewed compatibility patch"
        )
    if updated == source:
        return

    temporary = safe_module.with_name(f".{safe_module.name}.sunshinecloud-tmp")
    try:
        temporary.write_text(updated, encoding="utf-8")
        os.chmod(temporary, safe_module.stat().st_mode & 0o777)
        os.replace(temporary, safe_module)
    finally:
        temporary.unlink(missing_ok=True)


def _install_pinned_repositories(application: Path, manifest: Manifest) -> None:
    repositories = application / "repositories"
    repositories.mkdir(parents=True, exist_ok=True)
    for repository in manifest.repositories:
        try:
            _install_pinned_repository(repositories, repository)
        except Exception as exc:
            dependency_name = repository["name"]
            dependency_url = repository["url"]
            dependency_commit = repository["commit"]
            prefix = (
                f"failed to install Git dependency {dependency_name} "
                f"from {dependency_url} at commit {dependency_commit}:"
            )
            if str(exc).startswith(prefix):
                raise
            raise SunshineCloudError(
                f"{prefix} {exc}"
            ) from exc


def _install_pinned_repository(repositories: Path, repository: dict) -> None:
    target = repositories / repository["name"]
    if target.exists() or target.is_symlink():
        git_dir = target / ".git"
        if target.is_symlink() or git_dir.is_symlink() or not git_dir.is_dir():
            raise SunshineCloudError(
                f"refusing to replace unmanaged repository directory: {target}"
            )
        _assert_repository_has_no_local_files(target)
        remote = run(["git", "remote", "get-url", "origin"], cwd=target).stdout.strip()
        if remote != repository["url"]:
            raise SunshineCloudError(
                f"repository {repository['name']} has unexpected origin {remote!r}; "
                f"manifest requires {repository['url']}"
            )
        current = run(["git", "rev-parse", "HEAD"], cwd=target).stdout.strip()
        if current == repository["commit"]:
            return
        replacement = target.parent / f".{target.name}.new-{uuid.uuid4().hex}"
        backup = target.parent / f".{target.name}.old-{uuid.uuid4().hex}"
        try:
            _clone_at_commit(
                repository["url"],
                repository["commit"],
                replacement,
                repository["name"],
            )
            os.replace(target, backup)
            try:
                os.replace(replacement, target)
            except OSError:
                os.replace(backup, target)
                raise
            shutil.rmtree(backup)
        finally:
            if replacement.exists():
                shutil.rmtree(replacement, ignore_errors=True)
        return
    _clone_at_commit(
        repository["url"],
        repository["commit"],
        target,
        repository["name"],
    )


def _validate_environment(environment: Path, manifest: Manifest, backend: str) -> None:
    spec = manifest.pytorch[backend]
    python = environment / "bin" / "python"
    checks = (
        "import torch, torchvision, torchaudio, gradio, fastapi, pytorch_lightning, clip, open_clip",
        f"assert torch.__version__.split('+')[0] == {spec.torch!r}, torch.__version__",
        f"assert torchvision.__version__.split('+')[0] == {spec.torchvision!r}, torchvision.__version__",
        f"assert torchaudio.__version__.split('+')[0] == {spec.torchaudio!r}, torchaudio.__version__",
    )
    code = "; ".join(checks)
    if backend == "cpu":
        code += "; assert torch.version.cuda is None, torch.version.cuda"
    else:
        # Validate wheel metadata and compile-time SASS flags without requiring
        # a visible GPU. The public get_arch_list() API returns [] headlessly.
        code += f"; assert torch.version.cuda == {spec.cuda!r}, torch.version.cuda"
        required_arch = "sm_" + spec.minimum_compute_capability.replace(".", "")
        code += (
            f"; assert {required_arch!r} in "
            "(torch._C._cuda_getArchFlags() or '').split(), "
            "torch._C._cuda_getArchFlags()"
        )
    run([str(python), "-c", code])


class Automatic1111Adapter(ApplicationAdapter):
    @property
    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            compute_backends=self.manifest.compute_backends,
            default_compute_backend="cpu",
            installation_report=True,
            service_reconfiguration=True,
        )

    def _manifest_for_backend(self, backend: str | None = None) -> Manifest:
        if backend is None:
            record = self._installation_record()
            backend = record.get("backend") if record else None
        command = self.manifest.launch_command
        if backend == "cpu":
            if "--use-cpu" not in command:
                command = (*command, "--use-cpu", "all")
            # A1111 1.10.1 calls torch.cuda.current_device() from
            # devices.cuda_no_autocast() unless inference dtype is FP32.
            # A CPU-only PyTorch wheel raises there even with --use-cpu all.
            # Full precision is also the correct CPU inference mode.
            if "--precision" not in command:
                command = (*command, "--precision", "full")
            if "--no-half" not in command:
                command = (*command, "--no-half")
        return replace(self.manifest, launch_command=command)

    @property
    def launch_command(self) -> tuple[str, ...]:
        return self._manifest_for_backend().launch_command

    def _state_path(self) -> Path:
        return STATE_DIR / f"{self.manifest.id}.json"

    def _installation_record(self) -> dict | None:
        path = self._state_path()
        if not path.is_file():
            return None
        if path.is_symlink():
            raise SunshineCloudError(f"installation record must not be a symbolic link: {path}")
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SunshineCloudError(f"invalid installation record {path}: {exc}") from exc
        if not isinstance(value, dict):
            raise SunshineCloudError(f"invalid installation record {path}: expected a JSON object")
        return value

    def _installation_report(self) -> dict:
        record_path = self._state_path()
        app = Path(self.manifest.application_path)
        environment = Path(self.manifest.environment_path)
        data = Path(self.manifest.data_path)
        supervisor_config = supervisor.CONFIG_DIR / f"{self.manifest.supervisor_program}.conf"

        if record_path.is_symlink():
            return {
                "state": "incomplete",
                "issues": [f"installation record must not be a symbolic link: {record_path}"],
            }
        if not record_path.exists():
            managed_paths = (
                app, environment, supervisor_config,
            )
            leftovers = [str(path) for path in managed_paths if path.exists()]
            if leftovers:
                return {
                    "state": "incomplete",
                    "issues": ["installation record is missing", *[
                        f"orphaned managed component exists: {path}" for path in leftovers
                    ]],
                }
            return {"state": "not-installed", "issues": []}

        try:
            record = self._installation_record()
        except SunshineCloudError as exc:
            return {"state": "incomplete", "issues": [str(exc)]}

        required = (
            "application", "version", "commit", "backend", "python",
            "python_requirement", "pytorch", "dependencies", "conda_packages",
            "application_path", "environment_path", "data_path", "healthcheck",
        )
        issues = [
            f"installation record is missing required field: {key}"
            for key in required if key not in record
        ]
        if not isinstance(record.get("python"), str):
            issues.append("installation record Python version is invalid")
        if not isinstance(record.get("dependencies"), list):
            issues.append("installation record pip dependency inventory is invalid")
        if not isinstance(record.get("conda_packages"), list):
            issues.append("installation record conda package inventory is invalid")
        if not isinstance(record.get("pytorch"), dict):
            issues.append("installation record PyTorch configuration is invalid")
        if record.get("backend") not in self.manifest.compute_backends:
            issues.append("installation record compute backend is invalid")
        if record.get("application") != self.manifest.id:
            issues.append("installation record application id does not match the manifest")
        if record.get("application_path") != str(app):
            issues.append("installation record application path does not match the manifest")
        if record.get("environment_path") != str(environment):
            issues.append("installation record environment path does not match the manifest")
        if record.get("data_path") != str(data):
            issues.append("installation record data path does not match the manifest")
        if not app.is_dir() or app.is_symlink():
            issues.append(f"application source directory is missing or unsafe: {app}")
        else:
            try:
                actual_commit = run(["git", "rev-parse", "HEAD"], cwd=app).stdout.strip()
                if actual_commit != record.get("commit"):
                    issues.append(
                        f"application commit mismatch: expected {record.get('commit')}, got {actual_commit}"
                    )
            except SunshineCloudError as exc:
                issues.append(f"cannot verify application commit: {exc}")

        python = environment / "bin" / "python"
        if not environment.is_dir() or environment.is_symlink() or not python.is_file():
            issues.append(f"Python environment or interpreter is missing: {environment}")
        elif isinstance(record.get("python"), str):
            try:
                actual_python = run([
                    str(python), "-c",
                    "import sys; print('.'.join(map(str, sys.version_info[:3])))",
                ]).stdout.strip()
                if actual_python != record["python"]:
                    issues.append(
                        f"Python version mismatch: expected {record['python']}, got {actual_python}"
                    )
                missing = run([
                    str(python), "-c",
                    "import importlib.util, sys; names=('torch','torchvision','gradio',"
                    "'fastapi','pytorch_lightning','clip','open_clip'); "
                    "missing=[name for name in names if importlib.util.find_spec(name) is None]; "
                    "print('\\n'.join(missing)); sys.exit(bool(missing))",
                ], check=False)
                if missing.returncode:
                    issues.append(
                        "required Python modules are missing: "
                        + (missing.stdout.strip().replace("\n", ", ") or "unknown")
                    )
            except SunshineCloudError as exc:
                issues.append(f"cannot verify Python runtime: {exc}")
        if not data.is_dir() or data.is_symlink():
            issues.append(f"persistent user data directory is missing or unsafe: {data}")
        if not supervisor_config.is_file() or supervisor_config.is_symlink():
            issues.append(f"Supervisor configuration is missing or unsafe: {supervisor_config}")
        if issues:
            return {"state": "incomplete", "issues": issues}

        try:
            service_status = supervisor.control(
                self.manifest.supervisor_program, "status", self.manifest.id
            )
        except SunshineCloudError as exc:
            return {"state": "incomplete", "issues": [f"Supervisor status failed: {exc}"]}
        if "RUNNING" in service_status:
            if self.healthcheck():
                return {"state": "running", "issues": []}
            return {"state": "unhealthy", "issues": ["process is running but HTTP health check failed"]}
        if "STOPPED" in service_status:
            return {
                "state": "installed" if record.get("service_state") == "installed" else "stopped",
                "issues": [],
            }
        return {"state": "unhealthy", "issues": [f"unexpected Supervisor state: {service_status}"]}

    def _installed(self) -> bool:
        return self._installation_report()["state"] in {
            "installed", "stopped", "running", "unhealthy"
        }

    def validate(self, backend: str) -> None:
        pinned_sd = next(
            (
                repository
                for repository in self.manifest.repositories
                if repository["name"] == "stable-diffusion-stability-ai"
            ),
            None,
        )
        launch_environment = dict(self.manifest.launch_environment)
        if pinned_sd is None or (
            launch_environment.get("STABLE_DIFFUSION_REPO") != pinned_sd["url"]
            or launch_environment.get("STABLE_DIFFUSION_COMMIT_HASH") != pinned_sd["commit"]
        ):
            raise SunshineCloudError(
                "AUTOMATIC1111 Stable Diffusion launch repository and commit must match "
                "the pinned dependency manifest"
            )
        if backend not in self.manifest.compute_backends:
            raise SunshineCloudError(
                f"{self.manifest.id} does not support backend {backend}"
            )
        validate_backend(backend)
        if shutil.which("git") is None:
            raise SunshineCloudError("git is required to install AUTOMATIC1111")
        ensure_core_tools()
        if not Path("/usr/bin/supervisorctl").is_file():
            raise SunshineCloudError("Supervisor is required to install AUTOMATIC1111")
        if not supervisor.MAIN_CONFIG.is_file():
            raise SunshineCloudError(
                f"Supervisor main configuration is missing: {supervisor.MAIN_CONFIG}"
            )
        if os.geteuid() != 0:
            require_administrator()

    def install(self, backend: str, *, force: bool = False, defer_start: bool = False) -> None:
        self.validate(backend)
        with _installation_lock(self.manifest.id):
            report = self._installation_report()
            existing = self._installation_record()
            if report["state"] == "incomplete":
                raise SunshineCloudError(
                    f"{self.manifest.id} installation is incomplete: "
                    + "; ".join(report["issues"])
                )
            app_path = Path(self.manifest.application_path)
            environment = Path(self.manifest.environment_path)
            data_path = Path(self.manifest.data_path)
            state_path = self._state_path()
            for managed_path in (app_path, environment, data_path, state_path):
                assert_no_symlink_components(managed_path)
            previous_record = self._record_snapshot(state_path)
            if existing and not force:
                if (
                    report["state"] in ("stopped", "running")
                    and existing.get("commit") == self.manifest.commit
                    and existing.get("backend") == backend
                ):
                    return
                if report["state"] in ("running", "unhealthy"):
                    raise SunshineCloudError(
                        f"{self.manifest.id} is already installed or running; "
                        "use sunshinecloud-admin upgrade to replace its source or environment"
                    )
                if report["state"] != "not-installed":
                    raise SunshineCloudError(
                        f"{self.manifest.id} is already installed; use upgrade to change it"
                    )
            if force and report["state"] not in ("stopped", "running", "unhealthy"):
                raise SunshineCloudError(
                    f"cannot upgrade {self.manifest.id} from state {report['state']}: "
                    + "; ".join(report["issues"])
                )

            logging.getLogger("sunshinecloud.install").info("phase: install native system dependencies")
            install_system_packages(self.manifest.system_packages)

            supervisor_snapshot = supervisor.config_snapshot(self.manifest)
            was_running = False
            previous_service_state = (
                existing.get("service_state", "stopped")
                if existing is not None else "installed"
            )
            if existing is not None:
                try:
                    was_running = "RUNNING" in supervisor.control(
                        self.manifest.supervisor_program, "status", self.manifest.id
                    )
                except SunshineCloudError as exc:
                    if report["state"] != "incomplete":
                        raise SunshineCloudError(
                            f"cannot determine pre-install service state: {exc}"
                        ) from exc
            if was_running:
                supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)

            spec = self.manifest.pytorch[backend]
            service_changes_started = False
            service_rollback_attempted = False
            service_rollback_errors: list[str] = []
            supervisor_config_path = (
                supervisor.CONFIG_DIR / f"{self.manifest.supervisor_program}.conf"
            )

            def restore_service_configs() -> list[str]:
                failures = []
                try:
                    current_status = supervisor.control(
                        self.manifest.supervisor_program, "status", self.manifest.id
                    )
                    if "RUNNING" in current_status:
                        supervisor.control(
                            self.manifest.supervisor_program, "stop", self.manifest.id
                        )
                except SunshineCloudError as exc:
                    if supervisor_snapshot.get(supervisor_config_path) is not None:
                        failures.append(f"Supervisor process state: {exc}")
                for component, restore in (
                    ("Supervisor", lambda: supervisor.restore_config(
                        self.manifest, supervisor_snapshot
                    )),
                ):
                    try:
                        restore()
                    except Exception as exc:
                        failures.append(f"{component}: {exc}")
                return failures

            try:
                logging.getLogger("sunshinecloud.install").info("phase: checkout pinned AUTOMATIC1111 source")
                with _application_source(self.manifest) as application:
                    logging.getLogger("sunshinecloud.install").info("phase: apply managed compatibility patch and install pinned Git dependencies")
                    _patch_torch_load_compatibility(application)
                    _install_pinned_repositories(application, self.manifest)
                    prepare_user_data(
                        application,
                        data_path,
                        self.manifest.user,
                        tracked_paths=_tracked_repository_paths(application),
                    )

                    def configure(staging: Path) -> None:
                        logging.getLogger("sunshinecloud.install").info("phase: install selected PyTorch backend %s", backend)
                        install_pytorch(staging, spec)
                        requirement_files = [
                            application / name for name in self.manifest.requirements
                        ]
                        logging.getLogger("sunshinecloud.install").info("phase: install Python requirements")
                        install_python_requirements(staging, requirement_files)
                        logging.getLogger("sunshinecloud.install").info("phase: install additional pinned Python packages")
                        install_python_packages(staging, self.manifest.python_packages)

                    logging.getLogger("sunshinecloud.install").info("phase: create and validate isolated Python environment")
                    with create_environment(
                        environment,
                        self.manifest.python,
                        configure=configure,
                        validate=lambda staged: _validate_environment(
                            staged, self.manifest, backend
                        ),
                    ) as transaction:
                        secure_tree(environment, group_name="sdwebui", owner_name=self.manifest.user)
                        secure_tree(application)
                        _configure_git_safe_directory(self.manifest)
                        logging.getLogger("sunshinecloud.install").info("phase: configure Git trust and filesystem permissions")
                        verify_application_permissions(
                            application, environment, data_path,
                            environment_user=self.manifest.user,
                        )
                        service_changes_started = True
                        try:
                            logging.getLogger("sunshinecloud.install").info("phase: generate Supervisor configuration and write installation record")
                            supervisor.generate_config(
                                self._manifest_for_backend(backend), autostart=not defer_start
                            )
                            record_install(state_path, {
                                "application": self.manifest.id,
                                "name": self.manifest.name,
                                "version": self.manifest.version,
                                "commit": self.manifest.commit,
                                "backend": backend,
                                "python": transaction.python_version,
                                "python_requirement": self.manifest.python,
                                "pytorch": {
                                    "torch": spec.torch,
                                    "torchvision": spec.torchvision,
                                    "torchaudio": spec.torchaudio,
                                    "index_url": spec.index_url,
                                    "cuda": spec.cuda,
                                    "verification": spec.verification,
                                    "note": spec.note,
                                },
                                "dependencies": list(transaction.packages),
                                "conda_packages": list(transaction.conda_packages),
                                "application_path": str(app_path),
                                "environment_path": str(environment),
                                "data_path": str(data_path),
                                "model_state": "ready" if _has_checkpoint(self.manifest) else "missing",
                                "healthcheck": {
                                    "type": self.manifest.healthcheck_type,
                                    "path": self.manifest.healthcheck_path,
                                },
                            })
                            os.chown(state_path, 0, grp.getgrnam("micromamba").gr_gid)
                            os.chmod(state_path, 0o640)
                            if _has_checkpoint(self.manifest) and not defer_start:
                                self.start()
                                if not self.wait_for_healthcheck():
                                    raise SunshineCloudError(
                                        f"{self.manifest.id} health check failed after activation"
                                    )
                                if not was_running:
                                    self.stop()
                                    self._set_service_state(
                                        previous_service_state if force else "installed"
                                    )
                            else:
                                # The CLI preloads and verifies the selected model
                                # after installation. Keep Supervisor autostart disabled
                                # until that preflight has completed.
                                supervisor.generate_config(self._manifest_for_backend(backend), autostart=False)
                                self._ensure_service_stopped()
                                self._set_service_state("installed")
                                if defer_start:
                                    logging.getLogger("sunshinecloud.install").info(
                                        "AUTOMATIC1111 service start deferred until model preload verification"
                                    )
                                else:
                                    print(
                                        "AUTOMATIC1111 is installed, but no checkpoint was found; "
                                        "the service remains stopped. Add a .safetensors or .ckpt "
                                        "model and run sunshinecloud-start automatic1111."
                                    )
                        except Exception as activation_error:
                            service_rollback_attempted = True
                            failures = restore_service_configs()
                            service_rollback_errors.extend(failures)
                            if failures:
                                raise SunshineCloudError(
                                    f"application activation failed: {activation_error}; "
                                    f"service configuration rollback failed: {'; '.join(failures)}"
                                ) from activation_error
                            raise
            except Exception as installation_error:
                rollback_errors = []
                if service_changes_started and not service_rollback_attempted:
                    rollback_errors.extend(restore_service_configs())
                elif service_rollback_errors:
                    rollback_errors.extend(service_rollback_errors)
                try:
                    self._restore_record(state_path, previous_record)
                except Exception as exc:
                    rollback_errors.append(f"installation record: {exc}")
                try:
                    supervisor_rollback_failed = any(
                        failure.startswith("Supervisor") for failure in rollback_errors
                    )
                    if was_running and not supervisor_rollback_failed:
                        supervisor.control(
                            self.manifest.supervisor_program, "start", self.manifest.id
                        )
                        if not self.wait_for_healthcheck():
                            rollback_errors.append("previous application failed its health check after restart")
                    elif was_running:
                        rollback_errors.append(
                            "previous application was not restarted because Supervisor rollback failed"
                        )
                    elif existing is not None:
                        old_status = supervisor.control(
                            self.manifest.supervisor_program, "status", self.manifest.id
                        )
                        if "RUNNING" in old_status:
                            supervisor.control(
                                self.manifest.supervisor_program, "stop", self.manifest.id
                            )
                    elif supervisor_snapshot and any(
                        item is not None for item in supervisor_snapshot.values()
                    ):
                        rollback_errors.append(
                            "first-install rollback restored an unexpected Supervisor configuration"
                        )
                except Exception as exc:
                    rollback_errors.append(f"previous service state: {exc}")
                rollback_errors.extend(self._verify_restored_state(previous_record, was_running))
                if rollback_errors:
                    raise SunshineCloudError(
                        f"installation/upgrade failed: {installation_error}; "
                        f"rollback failed: {'; '.join(rollback_errors)}"
                    ) from installation_error
                raise

    @staticmethod
    def _record_snapshot(path: Path) -> tuple[bytes, int, int, int] | None:
        if not path.exists():
            return None
        if path.is_symlink() or not path.is_file():
            raise SunshineCloudError(f"installation record is not a regular file: {path}")
        metadata = path.stat()
        return path.read_bytes(), metadata.st_mode & 0o777, metadata.st_uid, metadata.st_gid

    @staticmethod
    def _restore_record(
        path: Path, snapshot: tuple[bytes, int, int, int] | None
    ) -> None:
        if snapshot is None:
            path.unlink(missing_ok=True)
            return
        contents, mode, uid, gid = snapshot
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.rollback-", dir=path.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(contents)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, mode)
            os.chown(temporary, uid, gid)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _verify_restored_state(
        self, previous_record: tuple[bytes, int, int, int] | None, was_running: bool
    ) -> list[str]:
        failures = []
        if previous_record is None:
            if self._state_path().exists():
                failures.append("first-install rollback left an installation record")
            if Path(self.manifest.application_path).exists():
                failures.append("first-install rollback left application source")
            if Path(self.manifest.environment_path).exists():
                failures.append("first-install rollback left an application environment")
            for path in (
                supervisor.CONFIG_DIR / f"{self.manifest.supervisor_program}.conf",
            ):
                if path.exists():
                    failures.append(f"first-install rollback left service configuration: {path}")
            try:
                service_status = supervisor.control(
                    self.manifest.supervisor_program, "status", self.manifest.id
                )
                if "RUNNING" in service_status:
                    failures.append("first-install rollback left the application process running")
            except SunshineCloudError as exc:
                if "no such process" not in str(exc).lower():
                    failures.append(f"could not verify first-install service state: {exc}")
            return failures

        try:
            report = self._installation_report()
            if report["state"] == "incomplete":
                failures.extend(f"restored installation: {issue}" for issue in report["issues"])
            elif was_running and report["state"] != "running":
                failures.append(f"previous running application restored as {report['state']}")
            elif not was_running and report["state"] == "running":
                failures.append("previously stopped application is running after rollback")
            elif not was_running and report["state"] not in ("installed", "stopped"):
                failures.append(f"previously stopped application restored as {report['state']}")
        except Exception as exc:
            failures.append(f"could not verify restored installation: {exc}")
        return failures

    def _ensure_service_stopped(self) -> None:
        """Stop any process spawned by Supervisor autostart and verify STOPPED."""
        program = self.manifest.supervisor_program

        def current_state(output: str) -> str | None:
            for line in output.splitlines():
                fields = line.split()
                if len(fields) >= 2 and fields[0].split(":", 1)[0] == program:
                    return fields[1]
            return None

        status = supervisor.control(program, "status", self.manifest.id)
        if current_state(status) != "STOPPED":
            supervisor.control(program, "stop", self.manifest.id)
            status = supervisor.control(program, "status", self.manifest.id)

        state = current_state(status)
        if state != "STOPPED":
            raise SunshineCloudError(
                f"{self.manifest.id} could not be left stopped without a checkpoint; "
                f"Supervisor reported {status or '(empty status)'}"
            )

    def start(self) -> None:
        if not self._installed():
            raise NotInstalledError(
                f"{self.manifest.id} is not installed; run sunshinecloud-admin install {self.manifest.id}"
            )
        _require_checkpoint(self.manifest)
        supervisor.generate_config_for_lifecycle(self._manifest_for_backend(), autostart=True)
        supervisor.control(
            self.manifest.supervisor_program, "start", self.manifest.id
        )
        self._set_service_state("running")

    def stop(self) -> None:
        if not self._installed():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        supervisor.generate_config_for_lifecycle(self._manifest_for_backend(), autostart=False)
        supervisor.control(
            self.manifest.supervisor_program, "stop", self.manifest.id
        )
        self._set_service_state("stopped")

    def restart(self) -> None:
        if not self._installed():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        _require_checkpoint(self.manifest)
        supervisor.generate_config_for_lifecycle(self._manifest_for_backend(), autostart=True)
        current = supervisor.control(
            self.manifest.supervisor_program, "status", self.manifest.id
        )
        if "STOPPED" in current:
            # Supervisor cannot restart a stopped process group on all supported
            # versions; starting it is the correct restart transition.
            supervisor.control(
                self.manifest.supervisor_program, "start", self.manifest.id
            )
        else:
            supervisor.control(
                self.manifest.supervisor_program, "restart", self.manifest.id
            )
        self._set_service_state("running")

    def _set_service_state(self, state: str) -> None:
        if os.geteuid() != 0:
            return
        record = self._installation_record()
        if record is None:
            return
        record["service_state"] = state
        record["model_state"] = "ready" if _has_checkpoint(self.manifest) else "missing"
        record_install(self._state_path(), record)
        os.chown(
            self._state_path(), 0, grp.getgrnam("micromamba").gr_gid
        )
        os.chmod(self._state_path(), 0o640)

    def status(self) -> str:
        report = self.installation_report()
        details = list(report["issues"])
        if report.get("model_state") == "missing":
            details.append(
                "no Stable Diffusion checkpoint found; add a trusted .safetensors or .ckpt "
                f"file under {Path(self.manifest.data_path) / 'models' / 'Stable-diffusion'}"
            )
        summary = "; ".join(details)
        return f"{report['state']}: {summary}" if summary else report["state"]

    def installation_report(self) -> dict:
        report = self._installation_report()
        if report["state"] not in ("not-installed", "incomplete"):
            report["model_state"] = (
                "ready" if _has_checkpoint(self.manifest) else "missing"
            )
        return report

    def logs(self, lines: int = 200) -> str:
        if lines < 1:
            raise SunshineCloudError("log line count must be positive")
        log_path = Path("/var/log/sunshinecloud") / f"{self.manifest.id}.log"
        if not log_path.is_file():
            raise SunshineCloudError(f"log file not found: {log_path}")
        lines_list = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines_list[-lines:])

    def healthcheck(self) -> bool:
        url = (
            f"http://127.0.0.1:{self.manifest.port}"
            f"{self.manifest.healthcheck_path}"
        )
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                return response.status in self.manifest.healthcheck_statuses
        except (OSError, urllib.error.URLError):
            return False

    def wait_for_healthcheck(self, timeout: float = 180, interval: float = 2) -> bool:
        return supervisor.wait_for_running_healthcheck(
            self.manifest.supervisor_program,
            self.manifest.id,
            self.healthcheck,
            timeout=timeout,
            interval=interval,
        )

    def upgrade(self, backend: str, *, defer_start: bool = False) -> None:
        report = self._installation_report()
        if report["state"] in ("not-installed", "incomplete"):
            raise NotInstalledError(
                f"{self.manifest.id} cannot be upgraded from state {report['state']}: "
                + "; ".join(report["issues"])
            )
        self.install(backend, force=True, defer_start=defer_start)

    def reconfigure_service(self) -> bool:
        """Apply the installed package's manifest without rebuilding user runtimes."""
        require_administrator()
        with _installation_lock(self.manifest.id):
            record = self._installation_record()
            if record is None:
                return False
            if record.get("application") != self.manifest.id:
                raise SunshineCloudError("installation record belongs to a different application")
            expected_paths = {
                "application_path": self.manifest.application_path,
                "environment_path": self.manifest.environment_path,
                "data_path": self.manifest.data_path,
            }
            for key, expected in expected_paths.items():
                if record.get(key) != expected:
                    raise SunshineCloudError(
                        f"installation record {key} does not match the installed manifest"
                    )
                path = Path(expected)
                assert_no_symlink_components(path)
                if not path.is_dir():
                    raise SunshineCloudError(
                        f"cannot reconfigure an incomplete application; directory is missing: {path}"
                    )

            config_path = supervisor.CONFIG_DIR / f"{self.manifest.supervisor_program}.conf"
            was_running = record.get("service_state") == "running"
            manager_running = supervisor.manager_is_running()
            if manager_running and config_path.is_file():
                current = supervisor.control(
                    self.manifest.supervisor_program, "status", self.manifest.id
                )
                # Live Supervisor state is authoritative; the durable record is
                # the fallback when dpkg has already removed the program/config.
                was_running = "RUNNING" in current

            backend_manifest = self._manifest_for_backend()
            selected_backend = record.get("backend")
            if was_running and selected_backend and selected_backend != "cpu":
                try:
                    hardware = validate_cuda_backend_host(
                        selected_backend,
                        nvidia_status(),
                        self.manifest.pytorch.get(selected_backend),
                        self.manifest.multi_gpu_policy,
                    )
                except SunshineCloudError as exc:
                    logging.getLogger("sunshinecloud.adapters.automatic1111").warning(
                        "deferring %s reconfigure start because CUDA hardware is not ready: %s",
                        self.manifest.id,
                        exc,
                    )
                    was_running = False
                else:
                    if hardware.get("status") != "compatible":
                        was_running = False

            expected_config = supervisor.render_config(
                backend_manifest, autostart=was_running
            ).encode("utf-8")
            config_changed = (
                not config_path.is_file()
                or config_path.is_symlink()
                or config_path.read_bytes() != expected_config
            )

            # Existing checkouts are root-owned while AUTOMATIC1111 runs as the
            # service account. Trust only the exact pinned repositories it uses;
            # the upstream assets repository is cloned during native startup.
            # Repair ownership and modes on existing environments as well; this is
            # intentionally limited to the managed venv, never user model/data trees.
            secure_tree(Path(self.manifest.environment_path), group_name="sdwebui", owner_name=self.manifest.user)
            secure_tree(Path(self.manifest.application_path))
            verify_application_permissions(
                Path(self.manifest.application_path),
                Path(self.manifest.environment_path),
                Path(self.manifest.data_path),
                environment_user=self.manifest.user,
            )
            _configure_git_safe_directory(self.manifest)

            # Never call install()/upgrade() here: package upgrades must preserve
            # the existing source, micromamba environment, models and user data.
            # Preserve the pre-upgrade service state across dpkg reconfiguration.
            # A stopped CUDA install must not be auto-started on a host without
            # compatible NVIDIA hardware.
            supervisor.generate_config(
                backend_manifest, allow_inactive=True, autostart=was_running
            )
            if not manager_running:
                return True

            current = supervisor.control(
                self.manifest.supervisor_program, "status", self.manifest.id
            )
            if was_running:
                if "RUNNING" in current:
                    if not config_changed:
                        # The runner reads the new manifest at process start.
                        supervisor.control(
                            self.manifest.supervisor_program, "restart", self.manifest.id
                        )
                else:
                    supervisor.control(
                        self.manifest.supervisor_program, "start", self.manifest.id
                    )
                if not self.wait_for_healthcheck():
                    raise SunshineCloudError(
                        f"{self.manifest.id} failed its health check after package reconfiguration"
                    )
            elif "RUNNING" in current:
                supervisor.control(
                    self.manifest.supervisor_program, "stop", self.manifest.id
                )
            return True

    def uninstall(self, purge_data: bool = False) -> None:
        require_administrator()
        for managed_path in (
            Path(self.manifest.application_path),
            Path(self.manifest.environment_path),
            Path(self.manifest.data_path),
        ):
            assert_no_symlink_components(managed_path)
        if not self._state_path().exists() and not Path(self.manifest.application_path).exists():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        supervisor_config = supervisor.CONFIG_DIR / f"{self.manifest.supervisor_program}.conf"
        if supervisor_config.is_file():
            status = supervisor.control(
                self.manifest.supervisor_program, "status", self.manifest.id
            )
            if "RUNNING" in status:
                supervisor.control(
                    self.manifest.supervisor_program, "stop", self.manifest.id
                )
        supervisor.remove_config(self.manifest)
        app_path = Path(self.manifest.application_path)
        environment = Path(self.manifest.environment_path)
        if app_path.is_symlink():
            raise SunshineCloudError(f"refusing to uninstall application symlink: {app_path}")
        if app_path.exists():
            shutil.rmtree(app_path)
        if environment.exists():
            shutil.rmtree(environment)
        self._state_path().unlink(missing_ok=True)
        data_path = Path(self.manifest.data_path)
        if purge_data and data_path.exists():
            if data_path.is_symlink():
                raise SunshineCloudError(f"refusing to purge persistent data symlink: {data_path}")
            shutil.rmtree(data_path)
