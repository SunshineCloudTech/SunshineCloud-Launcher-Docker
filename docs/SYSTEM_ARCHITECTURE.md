# SunshineCloud AI Platform — System Architecture V1.0

**Status:** Authoritative V1.0 architecture, incorporating the approved P1 architecture decisions.

## Layers

1. **User interface:** CLI and administrator entry points. No application-specific deployment logic.
2. **Platform Core:** application registry, common application identity and lifecycle contracts, operation orchestration, runtime policy, common error model, and capability discovery.
3. **Shared foundation:** manifests/schemas, filesystem and permission safety, process execution, the OperationManager and application locks, logging/redaction, durable operation records, versioned platform configuration, typed errors, and service interfaces.
4. **Application adapters:** independently implemented AUTOMATIC1111, Forge, and ComfyUI adapters. Each implements the common Core contract and owns its upstream-specific installation, configuration, runtime requirements, service behavior, readiness, model path mapping, and application-only features.
5. **System backends:** Micromamba for managed Python environment creation and lifecycle; uv inside the selected environment for fast Python package installation; Supervisor behind the service interface; OS package manager and NVIDIA driver/runtime interfaces.

## Platform Core and adapter boundary

- Core defines shared interfaces and coordinates lifecycle operations. It must not contain upstream-specific shell commands, directory assumptions, dependency lists, or application-specific configuration.
- Every application has its own adapter implementation. Adapters may inherit shared base classes and compose shared helpers, but each owns its own application-specific methods and behavior.
- The common contract covers identity/manifest validation, install, upgrade, uninstall, start, stop, restart, status, logs, health/readiness, runtime requirements, service description, and user-data/model path declarations where applicable.
- Optional or application-specific behavior is exposed through explicit capability declarations and adapter-specific methods. Unsupported features must not be represented by fake no-op implementations.
- Adding or changing an application's unique behavior must not require adding application-specific branches to Platform Core.
- The registry maps a validated application manifest/id to its explicitly registered adapter implementation. Unknown applications and registered applications without an implementation fail clearly.
- Manifest is declarative configuration; it does not replace procedural adapter logic.

## Runtime architecture

- Micromamba is a required platform runtime component and the authoritative creator/manager of platform-owned isolated Python environments.
- uv is bundled as a required package-management tool and runs inside the target environment to accelerate Python dependency installation and resolution. It does not replace Micromamba's environment ownership.
- Application manifests declare Python version, environment path/ownership, dependency strategy, PyTorch/CUDA requirements, and runtime validation policy.
- Runtime operations must verify environment ownership before modifying or replacing an environment. Environment creation, dependency installation, and replacement are transactional where practical.
- A venv may be used as an implementation detail inside a Micromamba-managed prefix only when the runtime contract explicitly defines and tests that arrangement; it is not a substitute for the required Micromamba platform component.
- P1 defines the contracts and ownership rules. Runtime backend lifecycle and full Python/PyTorch/CUDA matrix acceptance are delivered in P2.

## Platform configuration and error model

- Platform configuration lives at `/etc/sunshinecloud/platform.json` and requires `schema_version: 1`.
- Missing configuration uses safe defaults. Unknown schema versions, missing required version fields, invalid types, and unknown fields are rejected rather than silently reinterpreted.
- Configuration contains non-secret platform policy (log level and per-application enable/backend settings); the file is installed with read access for application service users.
- Platform errors expose stable machine-readable error codes. CLI output includes the code while retaining a human-readable message.
- CLI authorization is enforced through a shared command policy: administrator-only operations, application-access operations, read-only operations, and launch's install-or-start decision. Unknown operations fail closed.

## Operation execution model

Every platform-managed operation follows one shared lifecycle: request validation, precondition checks, per-application lock acquisition, operation record creation, execution with structured progress/logging, postcondition verification, terminal outcome persistence, and lock release.

- Operation records have stable identifiers, application/operation identity, timestamps, terminal state, and redacted error details.
- Duplicate/conflicting operations must be rejected or serialized through application-scoped locks.\n- Linux lock files live under `/run/lock/sunshinecloud/<application-id>.lock`. Debian postinst and systemd-tmpfiles provision a root:micromamba directory with sticky+setgid mode `3770`; lock files are group-shared mode `0660`. A re-entrant in-process guard composes with cross-process `flock`. Lock lifetime is independent from application user-data directories, including explicit data purge.
- P1 implements the common execution contract and reliable records. Automatic crash recovery, resumable checkpoints, and generalized rollback orchestration are deferred to a later stage.
- An interrupted operation must remain distinguishable from a successful operation; recovery must never be inferred from a log transcript alone.

## Compatibility and configuration policy

- V1.0 is a clean contract baseline. Backwards compatibility with pre-V1.0 CLI behavior, unversioned manifests, legacy configuration schemas, and legacy internal architecture is not a design requirement.
- Every V1.0 manifest/configuration format must declare its schema version. Missing or unsupported versions are rejected with actionable errors.
- Existing A1111-specific code and data may be replaced or reorganized as part of the V1.0 implementation when explicitly covered by a reviewed change. No compatibility shim is required solely to preserve obsolete internal paths.
- This policy does not authorize silent deletion of user models, prompts, outputs, credentials, or other user-owned data. Destructive data removal must be explicit, scoped, and tested. Any data transformation must have a documented backup/rollback strategy.
- New application source, environment, configuration, and user data remain separate lifecycles under the V1.0 directory policy.

## Service architecture

Platform service manager -> backend interface -> Supervisor adapter. The adapter translates platform operations into Supervisor configuration and control calls. Applications declare process identity, command, working directory, environment, logs, and readiness probe. Configuration changes use transactional write/validate/activate/rollback.

## Model architecture

Model catalog/metadata -> provider/download task -> staging and integrity verification -> storage registry -> adapter path mapping/reference tracking. A failed or unverified download must not become an active model. Removal checks references before deleting bytes. Initial implementation scope and providers are gated by a dedicated design and acceptance tests.

## Security and reliability

Enforce path containment, symlink-safe operations, least-privilege service accounts, credential redaction, checksum verification where available, no execution of downloaded model content, transactional config changes, operation locks, and rollback. Never use broad recursive deletion against shared or user-owned directories.

## Validation principles

- Contract tests must exercise both the common adapter contract and application-specific capability behavior.
- Real Debian package and Ubuntu deployment workflows remain required for relevant changes.
- Unit/mocked tests do not replace real environment, service, or application integration tests.
- Hosted CI without a physical GPU cannot claim real GPU inference validation.
