from abc import ABC, abstractmethod
from dataclasses import dataclass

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
