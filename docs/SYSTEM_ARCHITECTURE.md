# SunshineCloud AI Platform — System Architecture V1.0

**Status:** Authoritative V1.0 architecture, incorporating accepted P1 decisions.  
**Decision record:** [ADR-001](decisions/ADR-001-V1-PLATFORM-CORE.md).

## 1. Layers

1. **User interface:** CLI and administrator entry points. No application-specific deployment logic.
2. **Platform Core:** application registry, common application identity and lifecycle contracts, operation orchestration, runtime policy, common error model, and capability discovery.
3. **Shared foundation:** manifests/schemas, filesystem and permission safety, process execution, OperationManager and application locks, logging/redaction, durable operation records, versioned platform configuration, typed errors, and service interfaces.
4. **Application adapters:** independently implemented AUTOMATIC1111, Forge, and ComfyUI adapters. Each implements the common Core contract and owns upstream-specific installation, configuration, runtime requirements, service behavior, readiness, model path mapping, and application-only features.
5. **System backends:** the standalone Micromamba executable and its root-prefix/cache layout (Base intentionally remains empty; no Base Python/pip); named Micromamba environments with native `use_uv: true` pip-section integration; Supervisor behind the service interface; OS package manager and NVIDIA driver/runtime interfaces.

## 2. Platform Core and adapter boundary

- Core defines shared interfaces and coordinates lifecycle operations. It must not contain upstream-specific shell commands, directory assumptions, dependency lists, or application-specific configuration.
- Every application has its own adapter implementation. Adapters may inherit shared base classes and compose shared helpers, but each owns its application-specific methods and behavior.
- The common contract covers identity/manifest validation, install, upgrade, uninstall, start, stop, restart, status, logs, health/readiness, runtime requirements, service description, and user-data/model path declarations where applicable.
- Optional or application-specific behavior is exposed through explicit capability declarations and adapter-specific methods. Unsupported features must not be represented by fake no-op implementations.
- Adding or changing unique application behavior must not require application-specific branches in Platform Core.
- The registry maps a validated application manifest/id to its explicitly registered adapter implementation. Unknown applications and registered applications without an implementation fail clearly.
- Manifest is declarative configuration; it does not replace procedural adapter logic.
- Forge must not inherit ComfyUIAdapter or import A1111 adapter internals. Sharing is limited to Core contracts and genuinely generic primitives.

## 3. Runtime architecture

- Micromamba is a required standalone platform runtime component and the authoritative creator/manager of platform-owned isolated Python environments. Its Base remains intentionally empty: no Python, pip or application packages are installed there. Python and pip belong exclusively to the per-application named environments.
- uv is bundled and runs inside the target Micromamba-managed environment to install and resolve Python packages. It does not own environment lifecycle.
- Application manifests declare Python version, environment path/ownership, dependency strategy, PyTorch/CUDA requirements, and runtime validation policy.
- Runtime operations verify environment ownership before modifying or replacing an environment. Environment creation, dependency installation, and replacement are transactional where practical.
- A venv may be used as an implementation detail inside a Micromamba-managed prefix only when the runtime contract explicitly defines and tests that arrangement; it is not a substitute for Micromamba.
- P1 defines the contracts and ownership rules. P2.3 and the application-specific runtime stages implement and validate the runtime integrations.

## 4. Configuration, errors, and operations

- Platform configuration lives at `/etc/sunshinecloud/platform.json` and requires `schema_version: 1`.
- Missing configuration uses safe defaults. Unknown schema versions, missing required version fields, invalid types, and unknown fields are rejected rather than silently reinterpreted.
- Configuration contains non-secret platform policy; secret material must not be written to general platform configuration or logs.
- Platform errors expose stable machine-readable error codes. CLI output includes the code and a human-readable message.
- CLI authorization is enforced through a shared command policy. Unknown operations fail closed.
- Every managed operation follows: request validation, precondition checks, per-application lock acquisition, operation record creation, execution with structured progress/logging, postcondition verification, terminal outcome persistence, and lock release.
- Operation records have stable identifiers, application/operation identity, timestamps, terminal state, and redacted error details.
- Duplicate/conflicting operations are rejected or serialized through application-scoped locks.
- Lock lifetime is independent from application user-data directories, including explicit data purge.
- An interrupted operation remains distinguishable from a successful operation; recovery must never be inferred from a log transcript alone. Crash recovery/resume is not implied by P1 operation records.

## 5. Paths, compatibility, and data ownership

- Existing A1111 source `/apps/automatic1111` is a compatibility boundary. Fresh installs use `/app/stable-diffusion-webui`; when only a valid legacy checkout exists, use it in place. If both paths exist or the legacy tree is unsafe, fail without moving/deleting either tree. The Micromamba environment remains `/opt/sunshinecloud/envs/automatic1111`; no environment migration is performed.
- New application source roots: `/app/stable-diffusion-webui/`, `/app/stable-diffusion-webui-forge/`, and `/app/stable-diffusion-comfyui/`.
- New named app environments: `/opt/sunshinecloud/envs/<app>/` under the Micromamba Root Prefix `/opt/sunshinecloud`.
- New app data: `/var/lib/sunshinecloud/<app>/`.
- Platform config: `/etc/sunshinecloud/`; manifests: `/etc/sunshinecloud/apps/`; platform code: `/usr/lib/sunshinecloud/`; Supervisor configuration: `/etc/supervisor/conf.d/`.
- Each application has a dedicated service identity and home under `/home/<account>`; service accounts remain non-login by default. Interactive shell initialization is for controlled administrator sessions only.\n- Source, environment, config, service identity, and user data have separate lifecycles.
- Ordinary upgrade/uninstall preserves user data. Purge is explicit, narrowly scoped, and confirmed.
- Every migration requires preflight, backup, verification, rollback, and compatibility tests.
- V1.0 clean-break schema policy does not authorize destructive user-data changes.

## 6. Service and model architecture

- Service flow: Platform service interface -> backend interface -> Supervisor adapter. Applications declare process identity, command, working directory, environment, logs, and readiness probe. Configuration changes use transactional write/validate/activate/rollback.
- Model flow: model catalog/metadata -> provider/download task -> staging and integrity verification -> storage registry -> adapter path mapping/reference tracking. Failed or unverified downloads must not become active models. Removal checks references before deleting bytes. Provider scope is a design gate before F04 implementation.

## 7. Security and reliability

Enforce path containment, symlink-safe operations, least-privilege service accounts, credential redaction, checksum verification where available, no execution of downloaded model content, transactional config changes, operation locks, and rollback. Never use broad recursive deletion against shared or user-owned directories.

## 8. Validation and documentation governance

- Contract tests exercise both the common adapter contract and application-specific capability behavior.
- Real Debian package and Ubuntu deployment workflows remain required for relevant changes.
- Unit/mocked tests do not replace real environment, service, download, or application integration tests.
- Hosted CI without a physical GPU cannot claim CUDA tensor execution or model inference.
- Product scope is defined in [PRODUCT_VISION.md](PRODUCT_VISION.md); F01–F09 requirements in [FEATURE_SPECIFICATION.md](FEATURE_SPECIFICATION.md); sequencing in [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md); pass/fail evidence in [ACCEPTANCE_CRITERIA.md](ACCEPTANCE_CRITERIA.md); live delivery status in [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).
- Accepted architecture decisions are recorded in `docs/decisions/ADR-*.md`. Do not silently rewrite an accepted decision through a roadmap or status edit; propose a superseding ADR when a decision genuinely changes.
- Issues define atomic executable work. PRs contain reviewed changes. CI results are evidence only for the exact commit and checks that ran.
