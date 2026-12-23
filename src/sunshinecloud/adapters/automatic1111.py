import json
import grp
import os
import shutil
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ..errors import NotInstalledError, SunshineCloudError
from ..hardware import validate_backend
from ..manifest import Manifest
from ..permissions import (
    prepare_user_data,
    require_administrator,
    secure_tree,
    verify_application_permissions,
)
from ..runtime import (
    create_environment,
    ensure_core_tools,
    install_python_packages,
    install_python_requirements,
    install_pytorch,
    record_install,
    run,
)
from ..services import caddy, supervisor
from .base import ApplicationAdapter


STATE_DIR = Path("/var/lib/sunshinecloud/apps")
LOCK_DIR = Path("/run/lock")


@contextmanager
def _installation_lock(application_id: str) -> Iterator[None]:
    import fcntl

    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = LOCK_DIR / f"sunshinecloud-{application_id}.lock"
    with lock_path.open("a", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        yield


def _clone_at_commit(repository: str, commit: str, target: Path) -> None:
    staging = target.parent / f".{target.name}.clone-{uuid.uuid4().hex}"
    try:
        staging.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", "--no-checkout", repository, str(staging)])
        run(["git", "checkout", "--detach", commit], cwd=staging)
        actual = run(["git", "rev-parse", "HEAD"], cwd=staging).stdout.strip()
        if actual != commit:
            raise SunshineCloudError(
                f"upstream checkout mismatch for {repository}: expected {commit}, got {actual}"
            )
        os.replace(staging, target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


@contextmanager
def _application_source(manifest: Manifest) -> Iterator[Path]:
    application = Path(manifest.application_path)
    application.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    staging = application.parent / f".{application.name}.source-{uuid.uuid4().hex}"

    if application.is_symlink():
        raise SunshineCloudError(f"refusing to replace application symlink: {application}")
    if application.exists():
        if not (application / ".git").is_dir():
            raise SunshineCloudError(f"refusing to replace non-git application path: {application}")
        current = run(["git", "rev-parse", "HEAD"], cwd=application).stdout.strip()
        if current == manifest.commit:
            yield application
            return
        dirty = run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=application,
        ).stdout.strip()
        if dirty:
            raise SunshineCloudError(
                f"application source has tracked local changes: {application}; back them up before upgrading"
            )
        prepare_user_data(application, Path(manifest.data_path), manifest.user)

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
                shutil.rmtree(backup, ignore_errors=True)
                backup = None
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _install_pinned_repositories(application: Path, manifest: Manifest) -> None:
    repositories = application / "repositories"
    repositories.mkdir(parents=True, exist_ok=True)
    for repository in manifest.repositories:
        target = repositories / repository["name"]
        if target.exists():
            if target.is_symlink() or not (target / ".git").is_dir():
                raise SunshineCloudError(f"refusing to replace unmanaged repository directory: {target}")
            current = run(["git", "rev-parse", "HEAD"], cwd=target).stdout.strip()
            if current == repository["commit"]:
                continue
            dirty = run(
                ["git", "status", "--porcelain", "--untracked-files=no"],
                cwd=target,
            ).stdout.strip()
            if dirty:
                raise SunshineCloudError(
                    f"pinned upstream repository has local changes: {target}"
                )
            replacement = target.parent / f".{target.name}.new-{uuid.uuid4().hex}"
            backup = target.parent / f".{target.name}.old-{uuid.uuid4().hex}"
            try:
                _clone_at_commit(repository["url"], repository["commit"], replacement)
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
            continue
        _clone_at_commit(repository["url"], repository["commit"], target)


def _validate_environment(environment: Path, manifest: Manifest, backend: str) -> None:
    spec = manifest.pytorch[backend]
    python = environment / "bin" / "python"
    checks = (
        "import torch, torchvision, gradio, fastapi, pytorch_lightning, clip, open_clip",
        f"assert torch.__version__.split('+')[0] == {spec.torch!r}, torch.__version__",
        f"assert torchvision.__version__.split('+')[0] == {spec.torchvision!r}, torchvision.__version__",
    )
    code = "; ".join(checks)
    if backend == "cpu":
        code += "; assert torch.version.cuda is None, torch.version.cuda"
    else:
        code += (
            f"; assert torch.version.cuda == {spec.cuda!r}, torch.version.cuda"
            "; assert torch.cuda.is_available(), 'CUDA wheel cannot access a GPU'"
        )
    run([str(python), "-c", code])


class Automatic1111Adapter(ApplicationAdapter):
    def _state_path(self) -> Path:
        return STATE_DIR / f"{self.manifest.id}.json"

    def _installation_record(self) -> dict | None:
        path = self._state_path()
        if not path.is_file():
            return None
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SunshineCloudError(f"invalid installation record {path}: {exc}") from exc
        if not isinstance(value, dict):
            raise SunshineCloudError(f"invalid installation record {path}: expected a JSON object")
        return value

    def _installed(self) -> bool:
        return self._installation_record() is not None

    def validate(self, backend: str) -> None:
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
        if not shutil.which("caddy"):
            raise SunshineCloudError("Caddy is required to install AUTOMATIC1111")
        if os.geteuid() != 0:
            require_administrator()

    def install(self, backend: str, *, force: bool = False) -> None:
        self.validate(backend)
        with _installation_lock(self.manifest.id):
            existing = self._installation_record()
            if (existing and not force
                    and existing.get("commit") == self.manifest.commit
                    and existing.get("backend") == backend):
                return

            app_path = Path(self.manifest.application_path)
            environment = Path(self.manifest.environment_path)
            data_path = Path(self.manifest.data_path)
            state_path = self._state_path()
            previous_record = state_path.read_bytes() if state_path.exists() else None
            spec = self.manifest.pytorch[backend]

            try:
                with _application_source(self.manifest) as application:
                    _install_pinned_repositories(application, self.manifest)
                    prepare_user_data(application, data_path, self.manifest.user)

                    def configure(staging: Path) -> None:
                        requirement_files = [
                            application / name for name in self.manifest.requirements
                        ]
                        install_python_requirements(staging, requirement_files)
                        install_python_packages(staging, self.manifest.python_packages)
                        install_pytorch(staging, spec)

                    with create_environment(
                        environment,
                        self.manifest.python,
                        configure=configure,
                        validate=lambda staged: _validate_environment(
                            staged, self.manifest, backend
                        ),
                    ) as transaction:
                        secure_tree(environment)
                        secure_tree(application)
                        verify_application_permissions(application, environment, data_path)
                        supervisor.generate_config(self.manifest)
                        caddy.generate_config(self.manifest)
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
                            "healthcheck": {
                                "type": self.manifest.healthcheck_type,
                                "path": self.manifest.healthcheck_path,
                            },
                        })
                        os.chown(state_path, 0, grp.getgrnam("micromamba").gr_gid)
                        os.chmod(state_path, 0o640)
                        if force:
                            self.start()
                            if not self.healthcheck():
                                try:
                                    self.stop()
                                except SunshineCloudError:
                                    pass
                                raise SunshineCloudError(
                                    f"{self.manifest.id} health check failed after upgrade"
                                )
            except Exception:
                if previous_record is None:
                    state_path.unlink(missing_ok=True)
                else:
                    record_install(state_path, json.loads(previous_record))
                raise

    def start(self) -> None:
        if not self._installed():
            raise NotInstalledError(
                f"{self.manifest.id} is not installed; run sunshinecloud-admin install {self.manifest.id}"
            )
        supervisor.control(
            self.manifest.supervisor_program, "start", self.manifest.id
        )

    def stop(self) -> None:
        if not self._installed():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        supervisor.control(
            self.manifest.supervisor_program, "stop", self.manifest.id
        )

    def restart(self) -> None:
        if not self._installed():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        supervisor.control(
            self.manifest.supervisor_program, "restart", self.manifest.id
        )

    def status(self) -> str:
        if not self._installed():
            return "not installed"
        return supervisor.control(
            self.manifest.supervisor_program, "status", self.manifest.id
        )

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
            f"http://{self.manifest.host}:{self.manifest.port}"
            f"{self.manifest.healthcheck_path}"
        )
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                return response.status in self.manifest.healthcheck_statuses
        except (OSError, urllib.error.URLError):
            return False

    def upgrade(self, backend: str) -> None:
        if not self._installed():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        self.validate(backend)
        previous = self._installation_record()
        was_running = "RUNNING" in self.status()
        if was_running:
            self.stop()
        try:
            self.install(backend, force=True)
        except Exception as exc:
            if was_running and previous and previous.get("backend") in self.manifest.compute_backends:
                try:
                    self.start()
                except Exception as rollback_error:
                    raise SunshineCloudError(
                        f"upgrade failed: {exc}; previous service could not be restarted: {rollback_error}"
                    ) from exc
            raise

    def uninstall(self, purge_data: bool = False) -> None:
        require_administrator()
        if not self._installed() and not Path(self.manifest.application_path).exists():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        if self._installed():
            status = self.status()
            if "RUNNING" in status:
                self.stop()
        supervisor.remove_config(self.manifest)
        caddy.remove_config(self.manifest)
        app_path = Path(self.manifest.application_path)
        environment = Path(self.manifest.environment_path)
        if app_path.exists():
            shutil.rmtree(app_path)
        if environment.exists():
            shutil.rmtree(environment)
        self._state_path().unlink(missing_ok=True)
        credential = Path("/etc/sunshinecloud/caddy") / f"{self.manifest.id}.credentials"
        credential.unlink(missing_ok=True)
        if purge_data and Path(self.manifest.data_path).exists():
            shutil.rmtree(self.manifest.data_path)
