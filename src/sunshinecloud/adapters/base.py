from abc import ABC, abstractmethod

from ..manifest import Manifest


class ApplicationAdapter(ABC):
    def __init__(self, manifest: Manifest):
        self.manifest = manifest

    @abstractmethod
    def validate(self, backend: str) -> None: ...

    @abstractmethod
    def install(self, backend: str, *, force: bool = False) -> None: ...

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
    def upgrade(self, backend: str) -> None: ...

    @abstractmethod
    def uninstall(self, purge_data: bool = False) -> None: ...
