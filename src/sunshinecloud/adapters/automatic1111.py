import json
import os
import shutil
import urllib.request
from pathlib import Path

from ..errors import NotInstalledError, SunshineCloudError
from ..hardware import validate_backend
from ..runtime import (
    create_environment,
    install_pytorch,
    install_python_requirements,
    record_install,
    run,
)
from ..services.caddy import generate_config as generate_caddy_config
from ..services.supervisor import (
    control,
    generate_config,
    reload_supervisor,
    remove_config,
)
from .base import ApplicationAdapter


STATE_DIR = Path("/var/lib/sunshinecloud")


class Automatic1111Adapter(ApplicationAdapter):
    def _state_path(self) -> Path:
        return STATE_DIR / "apps" / f"{self.manifest.id}.json"

    def _installed(self) -> bool:
        return self._state_path().is_file()

    def validate(self, backend: str) -> None:
        if backend not in self.manifest.compute_backends:
            raise SunshineCloudError(
                f"{self.manifest.id} does not support backend {backend}"
            )
        validate_backend(backend)
        if shutil.which("git") is None:
            raise SunshineCloudError("git is required to install AUTOMATIC1111")
        if not Path("/opt/sunshinecloud/bin/micromamba").is_file():
            raise SunshineCloudError("micromamba is missing; initialize the SunshineCloud runtime")

    def install(self, backend: str, *, force: bool = False) -> None:
        self.validate(backend)
        app_path = Path(self.manifest.application_path)
        environment = Path(self.manifest.environment_path)
        data_path = Path(self.manifest.data_path)
        data_path.mkdir(parents=True, exist_ok=True)

        if app_path.exists():
            if not (app_path / ".git").is_dir():
                raise SunshineCloudError(f"refusing to replace non-git application directory: {app_path}")
            run(["git", "fetch", "--tags", "origin"], cwd=app_path)
            run(["git", "checkout", "--detach", self.manifest.commit], cwd=app_path)
        else:
            app_path.parent.mkdir(parents=True, exist_ok=True)
            run([
                "git", "clone", "--no-checkout",
                self.manifest.repository, str(app_path),
            ])
            run(["git", "checkout", "--detach", self.manifest.commit], cwd=app_path)

        create_environment(environment, self.manifest.python)
        requirements = [
            app_path / "requirements_versions.txt",
            app_path / "requirements.txt",
        ]
        install_python_requirements(environment, requirements)
        install_pytorch(environment, backend)

        python = environment / "bin" / "python"
        run([
            str(python), "-c",
            "import torch, torchvision; "
            "print(torch.__version__); "
            "print(torchvision.__version__); "
            "print(torch.cuda.is_available())",
        ])

        generate_config(self.manifest)
        generate_caddy_config(self.manifest)
        reload_supervisor()
        record_install(self._state_path(), {
            "application": self.manifest.id,
            "name": self.manifest.name,
            "version": self.manifest.version,
            "commit": self.manifest.commit,
            "backend": backend,
            "python": self.manifest.python,
            "torch": "2.10.0",
            "torchvision": "0.25.0",
            "torchaudio": "2.10.0",
            "application_path": str(app_path),
            "environment_path": str(environment),
            "data_path": str(data_path),
        })

    def start(self) -> None:
        if not self._installed():
            raise NotInstalledError(
                f"{self.manifest.id} is not installed; run sunshinecloud-launch {self.manifest.id}"
            )
        control(self.manifest.supervisor_program, "start")

    def stop(self) -> None:
        if not self._installed():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        control(self.manifest.supervisor_program, "stop")

    def restart(self) -> None:
        if not self._installed():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        control(self.manifest.supervisor_program, "restart")

    def status(self) -> str:
        if not self._installed():
            return "not installed"
        try:
            return control(self.manifest.supervisor_program, "status")
        except SunshineCloudError as exc:
            return f"unknown: {exc}"

    def logs(self, lines: int = 200) -> str:
        log_path = Path("/var/log/sunshinecloud") / f"{self.manifest.id}.log"
        if not log_path.is_file():
            raise SunshineCloudError(f"log file not found: {log_path}")
        lines_list = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines_list[-lines:])

    def healthcheck(self) -> bool:
        url = f"http://{self.manifest.host}:{self.manifest.port}/"
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                return 200 <= response.status < 500
        except Exception:
            return False

    def upgrade(self, backend: str) -> None:
        if not self._installed():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        self.stop()
        self.install(backend)

    def uninstall(self, purge_data: bool = False) -> None:
        if not self._installed() and not Path(self.manifest.application_path).exists():
            raise NotInstalledError(f"{self.manifest.id} is not installed")
        try:
            self.stop()
        except (NotInstalledError, SunshineCloudError):
            pass
        remove_config(self.manifest)
        shutil.rmtree(self.manifest.application_path, ignore_errors=True)
        shutil.rmtree(self.manifest.environment_path, ignore_errors=True)
        self._state_path().unlink(missing_ok=True)
        caddy_path = Path("/etc/caddy/conf.d") / f"sunshinecloud-{self.manifest.id}.caddy"
        caddy_path.unlink(missing_ok=True)
        if purge_data:
            shutil.rmtree(self.manifest.data_path, ignore_errors=True)
