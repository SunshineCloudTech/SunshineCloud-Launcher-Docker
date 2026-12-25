# SunshineCloud AI Platform — System Architecture V1.0

**Status:** P0 target architecture; replaces conflicting legacy architecture assumptions.

## Layers

1. **User interface:** CLI and administrator entry points. No application-specific deployment logic.
2. **Platform business layer:** application registry, lifecycle orchestration, runtime policy, model domain, hardware capability reporting, user-data policy, diagnostics, update orchestration.
3. **Shared foundation:** manifests/schemas, filesystem and permission safety, process execution, locks/transactions, logging/redaction, operation records, configuration, service interface.
4. **Application adapters:** independent AUTOMATIC1111, Forge, and ComfyUI adapters. Each maps platform contracts to upstream-specific install, runtime, model paths, service, health, and upgrade behavior.
5. **System backends:** Supervisor for services; micromamba/venv/uv for Python environments; OS package manager and NVIDIA driver/runtime interfaces.

## Key boundaries

- Core depends on adapter/service/runtime interfaces, not concrete upstream commands.
- An adapter may use shared primitives but owns application-specific procedures.
- Manifest is declarative configuration, not a replacement for procedural adapter logic.
- Supervisor is an implementation backend behind the service interface.
- Model identity/storage/reference metadata is platform-owned; physical model paths are mapped by adapters.
- Application source, runtime, configuration, and user data are separate lifecycles.

## Application adapter contract

Required capabilities: identity and manifest validation; install/upgrade/uninstall; start/stop/restart/status; logs and health/readiness; runtime requirements; service definition; model path mapping; data directories and preservation policy. Optional capabilities must be represented explicitly rather than implemented as fake no-op methods. Contract versioning and backwards compatibility with the current A1111 adapter are required.

## Runtime architecture

Each application declares runtime backend, Python version, environment path, ownership, package/dependency strategy, and accelerator requirements. The existing A1111 micromamba environment remains a legacy compatibility case. New application environments use the V1.0 root. No runtime may be modified unless ownership is verified.

## Service architecture

Platform service manager -> backend interface -> Supervisor adapter. The adapter translates platform operations into Supervisor configuration and control calls. Applications declare process identity, command, working directory, environment, logs, and readiness probe. Configuration changes use transactional write/validate/activate/rollback.

## Model architecture

Model catalog/metadata -> provider/download task -> staging and integrity verification -> storage registry -> adapter path mapping/reference tracking. A failed or unverified download must not become an active model. Removal checks references before deleting bytes. Initial implementation scope and providers are gated by a dedicated design and acceptance tests.

## Security and reliability

Enforce path containment, symlink-safe operations, least-privilege service accounts, credential redaction, checksum verification where available, no execution of downloaded model content, transactional config changes, operation locks, and rollback. Never use broad recursive deletion against shared or user-owned directories.

## Migration

No bulk migration is authorized by this architecture. Existing A1111 paths remain supported. New applications use V1.0 paths. A future migration requires a separate approved plan and backup/rollback evidence.
