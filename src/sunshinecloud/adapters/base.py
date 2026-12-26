from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..errors import NotInstalledError, SunshineCloudError, UnsupportedApplicationError
from ..manifest import Manifest


@dataclass(frozen=True)
class AdapterCapabilities:
    """Optional behaviors exposed by an application adapter.

    The platform must not assume that every application supports an
    AUTOMATIC1111-specific report, service reconfiguration, or compute backend.
    """

    compute_backends: tuple[str, ...] = ()
    default_compute_backend: str | None = None
    installation_report: bool = False
    service_reconfiguration: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.compute_backends, tuple) or any(
            not isinstance(item, str) or not item for item in self.compute_backends
        ):
            raise TypeError("compute_backends must be a tuple of non-empty strings")
        if len(set(self.compute_backends)) != len(self.compute_backends):
            raise ValueError("compute_backends must contain unique values")
        if self.default_compute_backend is not None and self.default_compute_backend not in self.compute_backends:
            raise ValueError("default_compute_backend must be one of compute_backends")
        for name in ("installation_report", "service_reconfiguration"):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f"{name} must be a boolean")


class ApplicationAdapter(ABC):
    def __init__(self, manifest: Manifest):
        if not isinstance(manifest, Manifest):
            raise TypeError("manifest must be a validated Manifest instance")
        self.manifest = manifest

    @property
    def launch_command(self) -> tuple[str, ...]:
        """Return the application-specific command executed by the shared supervisor runner."""
        return self.manifest.launch_command

    @property
    def capabilities(self) -> AdapterCapabilities:
        """Return optional adapter capabilities; the base contract is conservative."""
        return AdapterCapabilities()

    @abstractmethod
    def validate(self, backend: str | None = None) -> None: ...

    @abstractmethod
    def install(self, backend: str | None = None, *, force: bool = False) -> None: ...

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def restart(self) -> None: ...

    @abstractmethod
    def status(self) -> str: ...

    @abstractmethod
    def logs(self, lines: int = 200) -> str: ...

    @abstractmethod
    def healthcheck(self) -> bool: ...

    @abstractmethod
    def upgrade(self, backend: str | None = None) -> None: ...

    @abstractmethod
    def uninstall(self, purge_data: bool = False) -> None: ...


    def validate_operation(self, operation: str, backend: str | None = None) -> None:
        """Run shared precondition checks before an operation record is opened."""
        if operation in ("install", "launch", "upgrade"):
            self.validate(backend)
        if operation == "reconfigure" and not self.capabilities.service_reconfiguration:
            raise UnsupportedApplicationError(
                f"{self.manifest.id} does not support service reconfiguration"
            )
        if operation in ("start", "stop", "restart", "uninstall"):
            if self.capabilities.installation_report:
                report = self.installation_report()
                if report.get("state") in ("not-installed", "incomplete"):
                    raise NotInstalledError(
                        f"{self.manifest.id} cannot perform {operation} from "
                        f"installation state {report.get('state')!r}"
                    )

    def verify_operation(self, operation: str) -> None:
        """Verify the observable postcondition of a completed lifecycle operation."""
        report_capable = self.capabilities.installation_report
        if report_capable:
            report = self.installation_report()
            state = report.get("state")
            expected = {
                "install": {"installed", "stopped", "running"},
                "upgrade": {"installed", "stopped", "running"},
                "launch": {"installed", "stopped", "running"},
                "start": {"running"},
                "restart": {"running"},
                "stop": {"installed", "stopped"},
                "uninstall": {"not-installed"},
                "reconfigure": {"not-installed", "installed", "stopped", "running"},
            }.get(operation)
            if expected is not None and state not in expected:
                raise SunshineCloudError(
                    f"{self.manifest.id} {operation} postcondition failed: "
                    f"expected {sorted(expected)}, got {state!r}"
                )
            return

        if operation in ("start", "restart") and not self.healthcheck():
            raise SunshineCloudError(
                f"{self.manifest.id} {operation} postcondition failed: health check is not ready"
            )
        if operation == "stop" and "stop" not in self.status().lower():
            raise SunshineCloudError(
                f"{self.manifest.id} stop postcondition failed: service is not stopped"
            )
