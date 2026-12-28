import grp
import json
import logging
import os
import pwd
import shutil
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
    install_python_requirements,
    install_pytorch,
    install_system_packages,
    record_install,
    run,
)
from ..services import supervisor
from .base import AdapterCapabilities, ApplicationAdapter


STATE_DIR = Path("/var/lib/sunshinecloud/apps")


def _clone_at_commit(repository: str, commit: str, target: Path) -> None:
    staging = target.parent / f".{target.name}.clone-{uuid.uuid4().hex}"
    try:
        if target.exists() or target.is_symlink():
            raise SunshineCloudError(f"refusing to replace existing clone path: {target}")
        staging.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", "--no-checkout", repository, str(staging)])
        run(["git", "checkout", "--detach", commit], cwd=staging)
        actual = run(["git", "rev-parse", "HEAD"], cwd=staging).stdout.strip()
        if actual != commit:
            raise SunshineCloudError(
                f"upstream checkout mismatch: expected {commit}, got {actual}"
            )
        os.replace(staging, target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


@contextmanager
def _application_source(manifest: Manifest) -> Iterator[Path]:
    application = Path(manifest.application_path)
    assert_no_symlink_components(application.parent)
    application.parent.mkdir(parents=True, exist_ok=True)
    if application.is_symlink():
        raise SunshineCloudError(f"refusing to replace application symlink: {application}")

    if application.exists():
        git_dir = application / ".git"
        if git_dir.is_symlink() or not git_dir.is_dir():
            raise SunshineCloudError(
                f"refusing to replace non-git application path: {application}"
            )
        status = run(
            ["git", "status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching"],
            cwd=application,
        ).stdout.strip()
        if status:
            raise SunshineCloudError(
                f"ComfyUI source contains local or ignored files; refusing upgrade: {application}"
            )

    staging = application.parent / f".{application.name}.source-{uuid.uuid4().hex}"
    backup: Path | None = None
    try:
        _clone_at_commit(manifest.repository, manifest.commit, staging)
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
                try:
                    shutil.rmtree(backup)
                except Exception as cleanup_error:
                    logging.getLogger("sunshinecloud.comfyui").warning(
                        "ComfyUI source transaction committed, but previous-source backup "
                        "cleanup failed; leaving recovery copy at %s: %s",
                        backup,
                        cleanup_error,
                    )
                else:
                    backup = None
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _service_is_active(status: str) -> bool:
    return "RUNNING" in status or "STARTING" in status


class ComfyUIAdapter(ApplicationAdapter):
    def _backend_gpu_available(
        self, backend: str, *, allow_missing_gpu: bool = False
    ) -> bool:
        if not backend.startswith("cuda-"):
            return True
        status = nvidia_status()
        if not status.get("gpu_present"):
            if allow_missing_gpu:
                return False
            raise SunshineCloudError(
                f"ComfyUI backend {backend} requires a visible NVIDIA GPU; "
                "install/enable the NVIDIA driver or select the CPU backend"
            )
        try:
            validate_cuda_backend_host(
                backend, status, self.manifest.pytorch.get(backend), self.manifest.multi_gpu_policy
            )
        except SunshineCloudError as exc:
            if allow_missing_gpu:
                logging.getLogger("sunshinecloud.comfyui").warning(
                    "ComfyUI CUDA backend %s is incompatible with this host; leaving service stopped: %s",
                    backend,
                    exc,
                )
                return False
            raise
        return True

    @property
    def launch_command(self) -> tuple[str, ...]:
        record = self._installation_record()
        if record is None:
            raise SunshineCloudError("ComfyUI cannot launch without a trusted installation record")
        backend = record.get("backend")
        if not isinstance(backend, str) or backend not in self.manifest.compute_backends:
            raise SunshineCloudError("ComfyUI installation record has an unsupported backend")
        self._backend_gpu_available(backend)
        command = list(self.manifest.launch_command)
        if backend == "cpu":
            command.append("--cpu")
        return tuple(command)

    @property
    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            compute_backends=self.manifest.compute_backends,
            default_compute_backend="cpu",
            installation_report=True,
            service_reconfiguration=True,
        )

    def _state_path(self) -> Path:
        return STATE_DIR / f"{self.manifest.id}.json"

    def _installation_record(self) -> dict | None:
        path = self._state_path()
        if path.is_symlink():
            raise SunshineCloudError(f"installation record must not be a symlink: {path}")
        if not path.is_file():
            return None
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SunshineCloudError(f"invalid installation record {path}: {exc}") from exc
        if not isinstance(value, dict):
            raise SunshineCloudError(f"invalid installation record {path}: expected an object")
        return value

    def _write_record(self, record: dict) -> None:
        path = self._state_path()
        record_install(path, record)
        os.chown(path, 0, grp.getgrnam("micromamba").gr_gid)
        os.chmod(path, 0o640)

    def _data_root(self, *, create: bool = False) -> Path:
        path = Path(self.manifest.data_path)
        assert_no_symlink_components(path)
        if path.is_symlink():
            raise SunshineCloudError(f"ComfyUI data path cannot be a symlink: {path}")
        if create and not path.exists():
            account = pwd.getpwnam(self.manifest.user)
            path.mkdir(parents=True, mode=0o750)
            os.chown(path, account.pw_uid, account.pw_gid)
            os.chmod(path, 0o750)
        if path.exists() and not path.is_dir():
            raise SunshineCloudError(f"ComfyUI data path is not a directory: {path}")
        return path

    def _ensure_data_directories(self, data_path: Path) -> None:
        service_uid = pwd.getpwnam(self.manifest.user).pw_uid
        service_gid = grp.getgrnam(self.manifest.user).gr_gid
        for name in ("models", "custom_nodes", "input", "output", "user", "temp"):
            directory = data_path / name
            assert_no_symlink_components(directory)
            if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
                raise SunshineCloudError(
                    f"ComfyUI persistent data path is not a safe directory: {directory}"
                )
            if not directory.exists():
                directory.mkdir(mode=0o750)
                os.chown(directory, service_uid, service_gid)
                os.chmod(directory, 0o750)
                continue
            metadata = directory.stat()
            if metadata.st_uid != service_uid or metadata.st_gid != service_gid:
                raise SunshineCloudError(
                    f"refusing to change ownership of existing ComfyUI user data: {directory}"
                )
            os.chmod(directory, 0o750)

    def _validate_data_root(self) -> None:
        path = self._data_root()
        if not path.is_dir():
            raise SunshineCloudError(f"ComfyUI persistent data directory is missing: {path}")
        account = pwd.getpwnam(self.manifest.user)
        metadata = path.stat()
        if metadata.st_uid != account.pw_uid or metadata.st_gid != account.pw_gid:
            raise SunshineCloudError(
                f"ComfyUI data root must be owned by {self.manifest.user}:{self.manifest.user}: {path}"
            )
        if metadata.st_mode & 0o002:
            raise SunshineCloudError(f"ComfyUI data root must not be world-writable: {path}")

    def _validate_torch(self, backend: str, python: Path) -> None:
        spec = self.manifest.pytorch[backend]
        script = (
            "import json, torch, torchvision, torchaudio; "
            "print(json.dumps({'torch':torch.__version__.split('+')[0], "
            "'torchvision':torchvision.__version__.split('+')[0], "
            "'torchaudio':torchaudio.__version__.split('+')[0], "
            "'cuda':torch.version.cuda}))"
        )
        result = run([str(python), "-c", script])
        try:
            actual = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise SunshineCloudError("ComfyUI PyTorch validation returned invalid JSON") from exc
        expected = {
            "torch": spec.torch,
            "torchvision": spec.torchvision,
            "torchaudio": spec.torchaudio,
            "cuda": spec.cuda,
        }
        if actual != expected:
            raise SunshineCloudError(
                f"ComfyUI PyTorch runtime mismatch: expected {expected}, got {actual}"
            )
        run([
            str(python), "-B", "-c",
            "import comfyui_version; "
            "assert isinstance(comfyui_version.__version__, str)",
        ], cwd=Path(self.manifest.application_path))

    def validate(self, backend: str | None = None) -> None:
        if backend is None or backend not in self.manifest.compute_backends:
            raise SunshineCloudError(
                f"ComfyUI requires one of these compute backends: {', '.join(self.manifest.compute_backends)}"
            )
        validate_backend(backend)
        self._backend_gpu_available(backend, allow_missing_gpu=True)
        if shutil.which("git") is None:
            raise SunshineCloudError("git is required to install ComfyUI")
        ensure_core_tools()
        if not Path("/usr/bin/supervisorctl").is_file() or not supervisor.MAIN_CONFIG.is_file():
            raise SunshineCloudError("Supervisor is required to install ComfyUI")
        if not Path(self.manifest.application_path).parent.is_dir():
            Path(self.manifest.application_path).parent.mkdir(parents=True, exist_ok=True)
        assert_no_symlink_components(Path(self.manifest.application_path).parent)
        try:
            pwd.getpwnam(self.manifest.user)
            grp.getgrnam(self.manifest.user)
            grp.getgrnam("micromamba")
        except KeyError as exc:
            raise SunshineCloudError(
                f"ComfyUI service account or group is missing: {self.manifest.user}"
            ) from exc

    def _installation_report(self) -> dict:
        record_path = self._state_path()
        application = Path(self.manifest.application_path)
        environment = Path(self.manifest.environment_path)
        data = Path(self.manifest.data_path)
        config = supervisor.CONFIG_DIR / f"{self.manifest.supervisor_program}.conf"

        if record_path.is_symlink():
            return {"state": "incomplete", "issues": [f"installation record is a symlink: {record_path}"]}
        if not record_path.exists():
            leftovers = [path for path in (application, environment, config) if path.exists()]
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
            f"installation record is missing required field: {name}"
            for name in required if name not in record
        ]
        if record.get("application") != self.manifest.id:
            issues.append("installation record application ID does not match the manifest")
        if record.get("version") != self.manifest.version or record.get("commit") != self.manifest.commit:
            issues.append("installed ComfyUI source does not match the pinned manifest revision")
        if record.get("backend") not in self.manifest.compute_backends:
            issues.append("installation record compute backend is invalid")
        for key, expected in (
            ("application_path", str(application)),
            ("environment_path", str(environment)),
            ("data_path", str(data)),
        ):
            if record.get(key) != expected:
                issues.append(f"installation record {key} does not match the manifest")
        if not isinstance(record.get("dependencies"), list) or not isinstance(record.get("conda_packages"), list):
            issues.append("installation record package inventories are invalid")
        if not isinstance(record.get("pytorch"), dict):
            issues.append("installation record PyTorch configuration is invalid")

        if application.is_symlink() or not application.is_dir():
            issues.append(f"ComfyUI source directory is missing or unsafe: {application}")
        else:
            try:
                actual_commit = run(["git", "rev-parse", "HEAD"], cwd=application).stdout.strip()
                if actual_commit != self.manifest.commit:
                    issues.append(f"ComfyUI source commit mismatch: {actual_commit}")
                status = run(
                    ["git", "status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching"],
                    cwd=application,
                ).stdout.strip()
                if status:
                    issues.append("ComfyUI source contains local or ignored files")
            except SunshineCloudError as exc:
                issues.append(f"cannot verify ComfyUI source checkout: {exc}")

        try:
            environment_record = validate_python_environment(
                environment,
                self.manifest.python,
                application_id=self.manifest.id,
                require_root_owned_metadata=True,
            )
            if record.get("python") != environment_record.python_version:
                issues.append("installation record Python version does not match the managed prefix")
            if record.get("python_requirement") != self.manifest.python:
                issues.append("installation record Python requirement does not match the manifest")
            if record.get("dependencies") != list(environment_record.packages):
                issues.append("installation record uv inventory does not match the managed prefix")
            if record.get("conda_packages") != list(environment_record.conda_packages):
                issues.append("installation record Micromamba inventory does not match the managed prefix")
            backend = record.get("backend")
            if backend in self.manifest.compute_backends:
                spec = self.manifest.pytorch[backend]
                expected_pytorch = {
                    "torch": spec.torch,
                    "torchvision": spec.torchvision,
                    "torchaudio": spec.torchaudio,
                    "index_url": spec.index_url,
                    "cuda": spec.cuda,
                    "verification": spec.verification,
                    "note": spec.note,
                }
                if record.get("pytorch") != expected_pytorch:
                    issues.append("installation record PyTorch plan does not match the manifest")
                self._validate_torch(backend, environment_record.python)
        except (SunshineCloudError, OSError) as exc:
            issues.append(f"Python environment validation failed: {exc}")

        try:
            self._validate_data_root()
        except (SunshineCloudError, KeyError) as exc:
            issues.append(str(exc))
        if config.is_symlink() or not config.is_file():
            issues.append(f"Supervisor configuration is missing or unsafe: {config}")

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
            return {"state": "unhealthy", "issues": ["ComfyUI process is running but /api/system_stats is not ready"]}
        if "STOPPED" in service_status:
            state = "installed" if record.get("service_state") == "installed" else "stopped"
            return {"state": state, "issues": []}
        return {"state": "unhealthy", "issues": [f"unexpected Supervisor state: {service_status}"]}

    def installation_report(self) -> dict:
        return self._installation_report()

    def _set_service_state(self, state: str) -> None:
        if os.geteuid() != 0:
            return
        record = self._installation_record()
        if record is None:
            return
        record["service_state"] = state
        self._write_record(record)

    def install(self, backend: str | None = None, *, force: bool = False, defer_start: bool = False) -> None:
        require_administrator()
        self.validate(backend)
        with application_lock(self.manifest.id):
            report = self._installation_report()
            previous_record = self._installation_record()
            if previous_record is not None and not force:
                raise SunshineCloudError(
                    "ComfyUI is already installed; use sunshinecloud-admin upgrade comfyui"
                )
            if force and report["state"] not in ("running", "stopped", "installed", "unhealthy"):
                raise SunshineCloudError(
                    f"cannot upgrade ComfyUI from state {report['state']}: "
                    + "; ".join(report["issues"])
                )
            if previous_record is None and report["state"] != "not-installed":
                raise SunshineCloudError(
                    "ComfyUI has orphaned managed components; inspect and recover them before installing"
                )

            previous_state_bytes = (
                self._state_path().read_bytes() if self._state_path().is_file() else None
            )
            was_running = False
            if previous_record is not None:
                prior_status = supervisor.control(
                    self.manifest.supervisor_program, "status", self.manifest.id
                )
                was_running = _service_is_active(prior_status)
            config_snapshot = supervisor.config_snapshot(self.manifest)
            try:
                if was_running:
                    supervisor.control(
                        self.manifest.supervisor_program, "stop", self.manifest.id
                    )
                install_system_packages(self.manifest.system_packages)
                data_path = self._data_root(create=True)
                self._validate_data_root()
                self._ensure_data_directories(data_path)
                spec = self.manifest.pytorch[backend]
                with _application_source(self.manifest) as application:
                    requirements = [application / name for name in self.manifest.requirements]

                    def configure(staging: Path) -> None:
                        logging.getLogger("sunshinecloud.install").info(
                            "installing ComfyUI PyTorch backend %s", backend
                        )
                        install_pytorch(staging, spec)
                        install_python_requirements(staging, requirements)

                    with create_python_environment(
                        self.manifest.environment_path,
                        self.manifest.python,
                        application_id=self.manifest.id,
                        dependency_input=self.manifest.commit,
                        configure=configure,
                    ) as transaction:
                        environment = Path(self.manifest.environment_path)
                        secure_tree(environment, group_name=self.manifest.user, owner_name=self.manifest.user)
                        secure_runtime_metadata(environment)
                        secure_tree(application)
                        verify_application_permissions(
                            application,
                            environment,
                            data_path,
                            environment_user=self.manifest.user,
                            environment_group=self.manifest.user,
                        )
                        validated = validate_python_environment(
                            environment,
                            self.manifest.python,
                            application_id=self.manifest.id,
                            require_root_owned_metadata=True,
                        )
                        self._validate_torch(backend, validated.python)
                        gpu_available = self._backend_gpu_available(
                            backend, allow_missing_gpu=True
                        )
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
                                "torch": spec.torch,
                                "torchvision": spec.torchvision,
                                "torchaudio": spec.torchaudio,
                                "index_url": spec.index_url,
                                "cuda": spec.cuda,
                                "verification": spec.verification,
                                "note": spec.note,
                            },
                            "dependencies": list(validated.packages),
                            "conda_packages": list(validated.conda_packages),
                            "application_path": str(application),
                            "environment_path": str(environment),
                            "data_path": str(data_path),
                            "healthcheck": {
                                "type": self.manifest.healthcheck_type,
                                "path": self.manifest.healthcheck_path,
                            },
                            "service_state": (
                                "installed" if defer_start else
                                "running" if was_running else "installed"
                            ),
                        })
                        supervisor.generate_config(
                            self.manifest, autostart=not defer_start
                        )
                        current = supervisor.control(
                            self.manifest.supervisor_program, "status", self.manifest.id
                        )
                        if defer_start:
                            if _service_is_active(current):
                                supervisor.control(
                                    self.manifest.supervisor_program, "stop", self.manifest.id
                                )
                            self._set_service_state("installed")
                            logging.getLogger("sunshinecloud.install").info(
                                "ComfyUI %s software environment installed; service start deferred "
                                "until model preload verification or compatible GPU availability",
                                backend,
                            )
                            return
                        if not _service_is_active(current):
                            supervisor.control(
                                self.manifest.supervisor_program, "start", self.manifest.id
                            )
                        if not self.wait_for_healthcheck():
                            raise SunshineCloudError(
                                "ComfyUI did not become ready at /api/system_stats after installation"
                            )
                        if not was_running:
                            supervisor.control(
                                self.manifest.supervisor_program, "stop", self.manifest.id
                            )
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
                    if previous_state_bytes is None:
                        self._state_path().unlink(missing_ok=True)
                    else:
                        temporary = self._state_path().with_suffix(".rollback")
                        temporary.write_bytes(previous_state_bytes)
                        os.chmod(temporary, 0o640)
                        os.chown(temporary, 0, grp.getgrnam("micromamba").gr_gid)
                        os.replace(temporary, self._state_path())
                except Exception as rollback_error:
                    rollback_errors.append(f"installation record: {rollback_error}")
                if was_running and not rollback_errors:
                    try:
                        supervisor.control(
                            self.manifest.supervisor_program, "start", self.manifest.id
                        )
                        if not self.wait_for_healthcheck():
                            rollback_errors.append("previous ComfyUI instance did not recover health")
                    except Exception as rollback_error:
                        rollback_errors.append(f"previous service state: {rollback_error}")
                if rollback_errors:
                    raise SunshineCloudError(
                        f"ComfyUI installation failed: {exc}; rollback failed: "
                        + "; ".join(rollback_errors)
                    ) from exc
                raise

    def start(self) -> None:
        report = self._installation_report()
        if report["state"] not in ("installed", "stopped", "running", "unhealthy"):
            raise NotInstalledError(
                f"ComfyUI is not ready to start: {report['state']}: "
                + "; ".join(report["issues"])
            )
        record = self._installation_record()
        if record is None:
            raise NotInstalledError("ComfyUI installation record is missing")
        self._backend_gpu_available(record.get("backend"))
        supervisor.generate_config(self.manifest, autostart=True)
        current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
        if not _service_is_active(current):
            supervisor.control(self.manifest.supervisor_program, "start", self.manifest.id)
        if not self.wait_for_healthcheck():
            try:
                supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)
            except SunshineCloudError:
                pass
            raise SunshineCloudError("ComfyUI failed its /api/system_stats health check")
        self._set_service_state("running")

    def stop(self) -> None:
        report = self._installation_report()
        if report["state"] not in ("installed", "stopped", "running", "unhealthy"):
            raise NotInstalledError(f"ComfyUI is not installed: {report['state']}")
        supervisor.generate_config(self.manifest, autostart=False)
        current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
        if _service_is_active(current):
            supervisor.control(self.manifest.supervisor_program, "stop", self.manifest.id)
        self._set_service_state("stopped")

    def restart(self) -> None:
        report = self._installation_report()
        if report["state"] not in ("installed", "stopped", "running", "unhealthy"):
            raise NotInstalledError(f"ComfyUI is not installed: {report['state']}")
        record = self._installation_record()
        if record is None:
            raise NotInstalledError("ComfyUI installation record is missing")
        self._backend_gpu_available(record.get("backend"))
        supervisor.generate_config(self.manifest, autostart=True)
        current = supervisor.control(self.manifest.supervisor_program, "status", self.manifest.id)
        if "RUNNING" in current:
            supervisor.control(self.manifest.supervisor_program, "restart", self.manifest.id)
        elif not _service_is_active(current):
            supervisor.control(self.manifest.supervisor_program, "start", self.manifest.id)
        if not self.wait_for_healthcheck():
            raise SunshineCloudError("ComfyUI failed its /api/system_stats health check after restart")
        self._set_service_state("running")

    def status(self) -> str:
        report = self._installation_report()
        details = "; ".join(report["issues"])
        return f"{report['state']}: {details}" if details else report["state"]

    def logs(self, lines: int = 200) -> str:
        if lines < 1:
            raise SunshineCloudError("log line count must be positive")
        path = Path("/var/log/sunshinecloud") / f"{self.manifest.id}.log"
        if not path.is_file() or path.is_symlink():
            raise SunshineCloudError(f"ComfyUI log file is missing or unsafe: {path}")
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])

    def healthcheck(self) -> bool:
        url = f"http://127.0.0.1:{self.manifest.port}{self.manifest.healthcheck_path}"
        try:
            with urllib.request.urlopen(url, timeout=4) as response:
                if response.status not in self.manifest.healthcheck_statuses:
                    return False
                payload = json.loads(response.read().decode("utf-8"))
                return (
                    isinstance(payload, dict)
                    and isinstance(payload.get("system"), dict)
                    and isinstance(payload.get("devices"), list)
                )
        except (OSError, urllib.error.URLError, UnicodeDecodeError, json.JSONDecodeError):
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
            raise NotInstalledError(
                f"ComfyUI cannot be upgraded from {report['state']}: "
                + "; ".join(report["issues"])
            )
        self.install(backend or self._installation_record().get("backend"), force=True, defer_start=defer_start)

    def reconfigure_service(self) -> bool:
        require_administrator()
        with application_lock(self.manifest.id):
            record = self._installation_record()
            if record is None:
                return False
            environment = Path(self.manifest.environment_path)
            application = Path(self.manifest.application_path)
            data = self._data_root()
            self._validate_data_root()
            self._ensure_data_directories(data)
            assert_no_symlink_components(environment)
            assert_no_symlink_components(application)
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
            validate_python_environment(
                environment,
                self.manifest.python,
                application_id=self.manifest.id,
                require_root_owned_metadata=True,
            )
            record = self._installation_record()
            if record is None:
                raise NotInstalledError("ComfyUI installation record is missing")
            backend = record.get("backend")
            gpu_available = self._backend_gpu_available(
                backend, allow_missing_gpu=True
            )
            manager_running = supervisor.manager_is_running()
            if manager_running:
                try:
                    current = supervisor.control(
                        self.manifest.supervisor_program, "status", self.manifest.id
                    )
                    was_running = _service_is_active(current)
                except SunshineCloudError:
                    was_running = False
            else:
                was_running = False
            should_run = was_running and gpu_available
            supervisor.generate_config(
                self.manifest, allow_inactive=True, autostart=should_run
            )
            if not manager_running:
                if backend.startswith("cuda-") and not gpu_available:
                    self._set_service_state("installed")
                return True
            report = self._installation_report()
            if report["state"] in ("not-installed", "incomplete"):
                raise SunshineCloudError(
                    f"cannot reconfigure incomplete ComfyUI installation: {report['state']}: "
                    + "; ".join(report["issues"])
                )
            current = supervisor.control(
                self.manifest.supervisor_program, "status", self.manifest.id
            )
            if should_run:
                if "RUNNING" in current:
                    supervisor.control(self.manifest.supervisor_program, "restart", self.manifest.id)
                elif not _service_is_active(current):
                    supervisor.control(self.manifest.supervisor_program, "start", self.manifest.id)
                if not self.wait_for_healthcheck():
                    raise SunshineCloudError("ComfyUI failed health check after service reconfiguration")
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
        if state_path.is_symlink():
            raise SunshineCloudError(f"refusing to uninstall from a symlink installation record: {state_path}")
        state_stat = state_path.stat()
        expected_group = grp.getgrnam("micromamba").gr_gid
        if (
            state_stat.st_uid != 0
            or state_stat.st_gid != expected_group
            or (state_stat.st_mode & 0o777) != 0o640
            or (state_stat.st_mode & 0o022)
        ):
            raise SunshineCloudError(
                f"refusing to uninstall from an untrusted installation record: {state_path}"
            )

        expected_fields = {
            "application": self.manifest.id,
            "version": self.manifest.version,
            "commit": self.manifest.commit,
            "application_path": str(self.manifest.application_path),
            "environment_path": str(self.manifest.environment_path),
            "data_path": str(self.manifest.data_path),
        }
        for key, expected in expected_fields.items():
            if record.get(key) != expected:
                raise SunshineCloudError(
                    f"refusing to uninstall: installation record {key} does not match the manifest"
                )

        application = Path(self.manifest.application_path)
        if application.exists():
            git_dir = application / ".git"
            if git_dir.is_symlink() or not git_dir.is_dir():
                raise SunshineCloudError(
                    f"refusing to remove a source directory without Git ownership metadata: {application}"
                )
            remote = run(["git", "remote", "get-url", "origin"], cwd=application).stdout.strip()
            if remote != self.manifest.repository:
                raise SunshineCloudError(
                    f"refusing to remove a source checkout from an unexpected remote: {remote}"
                )
            commit = run(["git", "rev-parse", "HEAD"], cwd=application).stdout.strip()
            if commit != record["commit"]:
                raise SunshineCloudError(
                    f"refusing to remove a source checkout at unexpected revision: {commit}"
                )
            status = run(
                ["git", "status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching"],
                cwd=application,
            ).stdout.strip()
            if status:
                raise SunshineCloudError(
                    f"refusing to delete ComfyUI source containing local or ignored files: {application}"
                )

        environment = Path(self.manifest.environment_path)
        if environment.exists():
            validate_python_environment_ownership(
                environment,
                application_id=self.manifest.id,
                require_root_owned_metadata=True,
            )

        if purge_data and Path(self.manifest.data_path).exists():
            self._validate_data_root()

    def validate_operation(self, operation: str, backend: str | None = None) -> None:
        if operation == "uninstall":
            record = self._installation_record()
            if record is None:
                report = self._installation_report()
                if report["state"] == "not-installed":
                    raise NotInstalledError("ComfyUI is not installed")
                raise SunshineCloudError(
                    "refusing to uninstall orphaned ComfyUI paths without a trusted installation record"
                )
            self._assert_uninstall_ownership(record, purge_data=False)
            return
        super().validate_operation(operation, backend)

    def uninstall(self, purge_data: bool = False) -> None:
        require_administrator()
        with application_lock(self.manifest.id):
            record = self._installation_record()
            if record is None:
                report = self._installation_report()
                if report["state"] == "not-installed":
                    raise NotInstalledError("ComfyUI is not installed")
                raise SunshineCloudError(
                    "refusing to delete orphaned ComfyUI paths without a trusted installation record"
                )
            paths = (
                Path(self.manifest.application_path),
                Path(self.manifest.environment_path),
                Path(self.manifest.data_path),
            )
            for path in paths:
                assert_no_symlink_components(path)
                if path.is_symlink():
                    raise SunshineCloudError(f"refusing to uninstall a symlink path: {path}")
            self._assert_uninstall_ownership(record, purge_data=purge_data)
            config_path = supervisor.CONFIG_DIR / f"{self.manifest.supervisor_program}.conf"
            if config_path.is_symlink() or (config_path.exists() and not config_path.is_file()):
                raise SunshineCloudError(f"refusing to remove unsafe Supervisor configuration: {config_path}")
            if config_path.is_file():
                config_text = config_path.read_text(encoding="utf-8")
                if (
                    f"[program:{self.manifest.supervisor_program}]" not in config_text
                    or f"sunshinecloud-internal-run {self.manifest.id}" not in config_text
                ):
                    raise SunshineCloudError(
                        f"refusing to remove a Supervisor configuration not owned by ComfyUI: {config_path}"
                    )
            if supervisor.manager_is_running():
                current = supervisor.control(
                    self.manifest.supervisor_program, "status", self.manifest.id
                )
                if _service_is_active(current):
                    supervisor.control(
                        self.manifest.supervisor_program, "stop", self.manifest.id
                    )
                    current = supervisor.control(
                        self.manifest.supervisor_program, "status", self.manifest.id
                    )
                if "STOPPED" not in current:
                    raise SunshineCloudError(
                        "refusing to remove ComfyUI files while its Supervisor service "
                        f"is not confirmed stopped: {current}"
                    )
            supervisor.remove_config(self.manifest)
            for path in (Path(self.manifest.application_path), Path(self.manifest.environment_path)):
                if path.exists():
                    shutil.rmtree(path)
            self._state_path().unlink(missing_ok=True)
            if purge_data:
                data = Path(self.manifest.data_path)
                if data.exists():
                    shutil.rmtree(data)
