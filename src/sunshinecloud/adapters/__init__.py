from .automatic1111 import Automatic1111Adapter
from .base import ApplicationAdapter


# Explicit built-in adapters only. This is an application registry, not a
# dynamic plugin loader; adding an adapter requires an intentional code change.
ADAPTERS: dict[str, type[ApplicationAdapter]] = {
    "automatic1111": Automatic1111Adapter,
}


def adapter_class_for(application_id: str) -> type[ApplicationAdapter] | None:
    """Resolve a registered adapter without importing application policy into the CLI."""
    return ADAPTERS.get(application_id)


def create_adapter(manifest) -> ApplicationAdapter:
    """Create the adapter registered for a validated application manifest."""
    adapter_class = adapter_class_for(manifest.id)
    if adapter_class is None:
        from ..errors import UnsupportedApplicationError

        raise UnsupportedApplicationError(
            f"application {manifest.id} is registered but has no implementation"
        )
    return adapter_class(manifest)
