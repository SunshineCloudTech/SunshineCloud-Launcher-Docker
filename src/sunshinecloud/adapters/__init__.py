import inspect
import re

from ..errors import UnsupportedApplicationError
from ..manifest import Manifest
from .automatic1111 import Automatic1111Adapter
from .comfyui import ComfyUIAdapter
from .forge import ForgeAdapter
from .base import ApplicationAdapter


_APPLICATION_ID = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")


class AdapterRegistry:
    """Explicit registry of application IDs and their independent adapters.

    This is an in-process registration API, not a dynamic plugin loader. Each
    application adapter is registered deliberately by platform code.
    """

    def __init__(self) -> None:
        self._adapters: dict[str, type[ApplicationAdapter]] = {}

    def register(
        self,
        application_id: str,
        adapter_class: type[ApplicationAdapter],
    ) -> None:
        if not isinstance(application_id, str) or not _APPLICATION_ID.fullmatch(application_id):
            raise ValueError("application_id must be a valid lowercase application identifier")
        if (
            not isinstance(adapter_class, type)
            or not issubclass(adapter_class, ApplicationAdapter)
            or inspect.isabstract(adapter_class)
        ):
            raise TypeError("adapter_class must be a concrete ApplicationAdapter subclass")
        if application_id in self._adapters:
            raise ValueError(f"an adapter is already registered for application {application_id}")
        self._adapters[application_id] = adapter_class

    def adapter_class_for(
        self,
        application_id: str,
    ) -> type[ApplicationAdapter] | None:
        return self._adapters.get(application_id)

    @property
    def application_ids(self) -> tuple[str, ...]:
        """Return registered application IDs in deterministic order."""
        return tuple(sorted(self._adapters))

    def create(self, manifest: Manifest) -> ApplicationAdapter:
        if not isinstance(manifest, Manifest):
            raise TypeError("manifest must be a validated Manifest instance")
        adapter_class = self.adapter_class_for(manifest.id)
        if adapter_class is None:
            raise UnsupportedApplicationError(
                f"no adapter implementation is registered for application {manifest.id}"
            )
        return adapter_class(manifest)


# Built-in adapters are explicit and application-owned. Adding an adapter
# requires importing and registering its implementation here; Core does not
# branch on application IDs.
ADAPTER_REGISTRY = AdapterRegistry()
ADAPTER_REGISTRY.register("automatic1111", Automatic1111Adapter)
ADAPTER_REGISTRY.register("comfyui", ComfyUIAdapter)
ADAPTER_REGISTRY.register("forge", ForgeAdapter)


def adapter_class_for(application_id: str) -> type[ApplicationAdapter] | None:
    """Resolve a built-in adapter without importing application policy into the CLI."""
    return ADAPTER_REGISTRY.adapter_class_for(application_id)


def create_adapter(manifest: Manifest) -> ApplicationAdapter:
    """Create the adapter registered for a validated application manifest."""
    return ADAPTER_REGISTRY.create(manifest)
