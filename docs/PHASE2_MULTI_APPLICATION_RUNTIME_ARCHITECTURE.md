# Phase 2.1 — Multi-Application Runtime Management Architecture

**Product:** SunshineCloud AI Platform  
**Product positioning:** Linux AI Application & Runtime Management Platform  
**Status:** Draft for architecture review  
**Baseline:** `main` at `3d0a73b57c19e23840b9deff3675563c03a9a11d` (2026-12-25)  
**Scope:** Codebase audit and target architecture only. This document does not authorize runtime implementation.

## 1. Purpose and scope

SunshineCloud AI Platform is responsible for deploying and managing AI application software and the environments in which those applications run. The platform provides consistent lifecycle and operational capabilities while allowing each application to retain its own installation and runtime requirements.

The applications in the planned support scope are:

- **AUTOMATIC1111 / Stable Diffusion WebUI** — current implemented application and the reference implementation.
- **ComfyUI** — planned application adapter.
- **Stable Diffusion WebUI Forge** — planned application adapter.
- **Ollama** — planned application/runtime adapter.
- **llama.cpp** — planned application/runtime adapter.

The goal of Phase 2 is to evolve the current A1111-focused implementation into a maintainable multi-application platform without rewriting working functionality or forcing unlike applications into an identical runtime model.

### Explicit exclusions

**Model management is not part of the current SunshineCloud AI Platform scope.** The platform will not introduce a model catalogue, model registry, model download service, shared model storage, model metadata database, model reference lifecycle, or model deletion/garbage-collection subsystem as part of this architecture.

Model files, model discovery, model formats, and model lifecycle remain the responsibility of each deployed application and its own ecosystem. The current CLI contains one narrowly scoped, fixed AUTOMATIC1111 model-download convenience command; this is legacy application-specific behavior, not a platform model service. This architecture does not expand it into a catalogue, provider framework, shared store, or cross-application feature. Its future retention or removal is a separate compatibility decision.

Also out of scope for this phase are a general-purpose container orchestrator, cluster scheduler, multi-host control plane, and a new web-based management console.

## 2. Current codebase audit

This audit is based on the repository tree at the baseline SHA above. The current implementation is A1111-centric; the existence of shared platform modules does not mean that multiple application adapters are already implemented.

| Area | Observed implementation | Architectural implication |
|---|---|---|
| Application adapter boundary | `src/sunshinecloud/adapters/base.py` defines an abstract contract for validate/install/start/stop/restart/status/logs/healthcheck/upgrade/uninstall. `adapters/__init__.py` statically maps only `automatic1111` to an implementation. | Retain the existing contract as the compatibility starting point. P2.2 must decide how to represent optional capabilities and registration without prematurely designing a plugin framework. |
| A1111 adapter | `adapters/automatic1111.py` contains the application-specific deployment and lifecycle implementation. | Treat A1111 as the compatibility baseline; avoid destabilizing its tested installation and service behavior during framework extraction. |
| Application manifests | `manifest.py` currently requires a Python minor version, non-empty compute-backend list, PyTorch specifications for every backend, and an HTTP health check. The current A1111 manifest uses these fields. | The current schema is A1111/Python/PyTorch-specific and cannot directly describe native Ollama/llama.cpp runtimes or non-HTTP health probes. A versioned schema evolution is a prerequisite for native adapters; retain strict validation and backward compatibility for the existing manifest. |
| Runtime orchestration | `runtime.py` provides Python environment transactions and bundled micromamba/uv provisioning, PyTorch installation inputs, and a general subprocess runner. | Reuse proven command-execution and transaction primitives selectively. Do not treat the current Python/PyTorch runtime implementation as a generic native-runtime manager. |
| CLI | `cli.py` exposes lifecycle commands, but adapter resolution uses a static `ADAPTERS` mapping. `launch`, `install`, and `upgrade` expose A1111's CPU/CUDA backend choices universally; diagnostics and launch behavior also call A1111-shaped adapter methods. A fixed `download-model automatic1111 meinamix-v11` special case exists. | P2.2 must separate universal lifecycle commands from optional runtime/backend capabilities, avoid assuming every adapter has A1111-specific report methods, and preserve or explicitly deprecate existing A1111 command compatibility. |
| Persistent data and permissions | `permissions.py` manages application data paths, ownership, permissions, and migration protections. | Make paths and service identities application-scoped; do not assume all applications share A1111's directory or user model. |
| Service management | `services/supervisor.py` manages Supervisor integration; service configuration is generated/managed through platform code. | Reuse the service-management backend, but allow each application to define its own service command, environment, working directory, and lifecycle readiness checks. |
| Configuration transaction | `services/config_transaction.py` provides transactional configuration handling. | Reuse for safe configuration changes where applicable; verify rollback behavior for each adapter's filesystem changes. |
| Logging and operations | `logging.py` provides structured logging/operation output. | Standardize operation context and diagnostics across adapters without hiding application-specific output. |
| Tests | Tests cover adapters, CLI, manifests, runtime, permissions, service management, packaging, and installation scripts. | Expand tests around the shared contract and add independent integration coverage for each supported application. |

### Current implementation boundary

The repository currently contains an implemented AUTOMATIC1111 adapter and one application manifest. ComfyUI, Forge, Ollama, and llama.cpp are targets for future support, not capabilities that should be described as already implemented. The current `Manifest` dataclass and validator are not yet runtime-neutral: they require Python/PyTorch fields and HTTP health checks. Native runtime support therefore requires an intentional, versioned manifest-schema change rather than simply adding another JSON file.

The current A1111 implementation includes application-specific source installation, Python environment/dependency setup, persistent data preparation, permissions, service configuration, and startup behavior. Those details must be inspected and separated carefully before extracting shared abstractions.

The existing platform modules provide useful foundations, but this audit does not establish that every operation is already generic, transaction-safe, or reusable by another application. Those properties must be verified through code review and tests as each boundary is extracted.

## 3. Architecture principles

1. **One platform, multiple independently managed applications.** Each application is registered and managed through a common platform interface.
2. **Shared lifecycle, specialized installation.** Install, uninstall, upgrade, status, start, stop, restart, logs, diagnostics, and configuration operations should have consistent platform entry points. The actual steps remain adapter-owned where applications differ.
3. **No lowest-common-denominator runtime.** Do not force every application to use the same Python version, virtual environment layout, dependency lock, CUDA strategy, source checkout method, or startup command.
4. **Manifest plus adapter.** Manifests describe stable declarative properties; adapters implement procedures and conditional behavior.
5. **Application isolation.** Each application has explicit source, runtime, data, configuration, cache, service identity, and service definition boundaries.
6. **Reproducibility.** Pin application source revisions and dependency/runtime inputs where practical. Upgrades must record the selected application version and deployment inputs.
7. **Safe operations.** Destructive or partially completed operations must have preflight checks, operation logs, recoverable state, and rollback/repair behavior where feasible.
8. **Incremental migration.** Preserve existing A1111 behavior and CLI compatibility while introducing shared capabilities in small, testable steps.
9. **Evidence-based support claims.** Package installation, environment creation, service startup, HTTP readiness, and actual inference are separate test levels. CI without a GPU must not claim real GPU inference validation.

## 4. Target logical architecture

```text
                    sunshinecloud CLI / admin CLI
                               |
                    Platform command/API layer
                               |
                 Application Registry / Resolver
                               |
                 Application Lifecycle Manager
                               |
          +--------------------+--------------------+
          |                    |                    |
     A1111 Adapter        ComfyUI Adapter       Forge Adapter
          |                    |                    |
          +--------------------+--------------------+
                               |
                    Shared Platform Services
          +----------+---------+----------+----------+
          |          |                    |          |
      Manifest    Runtime &            Service    Operations,
      Registry    Dependencies         Manager    Logs/Diagnostics
          |          |                    |          |
          +----------+---------+----------+----------+
                               |
                     OS / Debian / Init layer

             Ollama and llama.cpp adapters use the same
             platform lifecycle boundary, but may use
             non-Python runtime implementations.
```

The diagram is a logical responsibility map, not a requirement that every component become a separate process or package.

### 4.1 Platform responsibilities

The platform owns:

- Application registration, discovery, validation, and supported-version metadata.
- A stable lifecycle contract and operation orchestration.
- Common preflight checks, operation state, logging, and error reporting.
- Runtime provisioning primitives (directories, virtual environments, system runtime checks) where genuinely reusable.
- Dependency execution helpers with explicit interpreter/environment selection.
- Service registration and Supervisor integration.
- Application-scoped users, groups, permissions, and persistent directory preparation.
- Configuration backup/transaction helpers and recovery coordination.
- CLI command routing, status reporting, and diagnostics.
- Debian packaging, supported OS detection, and init-system integration.

### 4.2 Adapter responsibilities

Each application adapter owns:

- Application-specific source repository, release/version selection, revision pinning, and checkout/update policy.
- Required language/runtime version and environment layout.
- Dependency installation order, constraints/lock files, optional extras, and application-specific patches.
- CPU/CUDA/accelerator setup requirements and application-specific validation.
- Application configuration generation and migration.
- Service command, arguments, environment variables, working directory, user, and readiness criteria.
- Application-specific health checks, logs interpretation, and repair operations.
- Upgrade compatibility and rollback details that cannot safely be generalized.

An adapter may call shared platform services, but should not duplicate their generic filesystem, logging, service-registration, or operation-state primitives.

## 5. Application manifest and adapter contract

### 5.1 Manifest role

The current manifest schema is not yet capable of representing all planned applications. P2.2 must introduce a versioned, backward-compatible schema boundary before a native-runtime adapter is implemented. In particular, Python and PyTorch fields must become runtime-family-specific optional sections, and health checks must support application-appropriate probe types (for example HTTP, TCP, process, or command) without requiring every application to expose an HTTP endpoint.

The manifest should hold declarative, schema-validated information such as:

- Stable application ID and display name.
- Application category/type and supported platform/OS constraints.
- Source repository and version-selection policy.
- Runtime family and supported runtime versions.
- Default application, runtime, configuration, and persistent-data paths.
- Service identity and service metadata.
- Supported install modes and backend capabilities.
- Adapter identifier and manifest schema version.

Do not put secrets, executable shell fragments, arbitrary Python code, or unvalidated user-provided commands in manifests. Complex conditional workflows belong in adapter code.

A manifest should not pretend that every application is Python-based. Runtime family should be extensible (for example Python, native binary, or application-managed runtime), with optional runtime-specific fields validated by schema.

### 5.2 Adapter lifecycle contract

The shared contract should converge on a small set of platform operations:

- `validate_environment` / preflight
- `install`
- `uninstall`
- `upgrade`
- `status`
- `start`
- `stop`
- `restart`
- `health_check`
- `collect_diagnostics`

Not every application must implement every operation identically. The contract should distinguish required operations from optional capabilities and return structured results/errors rather than relying on parsing human-readable output.

Avoid adding speculative methods before a second adapter needs them. When ComfyUI or Ollama exposes a genuine difference, decide whether it belongs in the shared contract, an optional capability, or the adapter itself.

### 5.3 Application identity and isolation

Use stable application IDs (for example `automatic1111`, `comfyui`, `forge`, `ollama`, `llama-cpp`). Each installation should have explicit paths and ownership.

A proposed layout, subject to reconciliation with existing A1111 paths and Debian conventions:

```text
/opt/sunshinecloud/apps/<app-id>/       # application source or installed program
/opt/sunshinecloud/runtimes/<app-id>/   # application-specific runtime/venv if applicable
/etc/sunshinecloud/apps/<app-id>/       # application configuration
/var/lib/sunshinecloud/<app-id>/        # persistent application data
/var/cache/sunshinecloud/<app-id>/      # rebuildable cache
/var/log/sunshinecloud/<app-id>/        # application/platform operation logs
```

This is a target pattern, not an instruction to move existing A1111 data immediately. Existing paths must remain compatible until an explicit migration plan, backup, rollback, and upgrade test are approved.

## 6. Runtime and dependency strategy

A shared runtime manager should provide safe primitives, not one universal runtime policy.

### Python applications

For A1111, ComfyUI, and Forge:

- Support an application-selected Python interpreter/version.
- Create and validate an isolated environment per application installation.
- Invoke pip/uv through the selected environment's interpreter/toolchain, never an ambiguous system `pip`.
- Allow adapter-owned dependency constraints, lock inputs, install ordering, and post-install checks.
- Keep application dependencies isolated unless a specific, tested sharing strategy proves safe.
- Record Python version, environment path, dependency input revision, and installation outcome for diagnostics.
- Treat CUDA/PyTorch and other accelerator dependencies as application/runtime-specific compatibility inputs; do not assume a single CUDA package set works for every application.

### Native or application-managed runtimes

Ollama and llama.cpp may not follow the Python environment model. The platform should support adapters that install/manage native binaries, upstream packages, or source builds without manufacturing an unnecessary Python virtual environment.

### Dependency execution

A common dependency executor should standardize:

- Explicit executable and argument arrays (avoid shell-string composition where possible).
- Working directory and environment variables.
- Timeout/cancellation policy where supported.
- Captured stdout/stderr, exit code, and elapsed time.
- Redaction of secrets.
- Operation correlation IDs and actionable failure context.

The executor should not dictate the dependency graph or package versions; those belong to the application adapter.

## 7. Application lifecycle and operations

The lifecycle manager should coordinate operations through explicit states, for example:

`pending → preflight → preparing → installing → configuring → validating → completed`

Failure states should preserve the failed stage and actionable diagnostics. Upgrade and uninstall flows need application-specific checkpoints.

### Install

1. Resolve the application manifest and adapter.
2. Validate OS, architecture, privileges, disk space, required system packages, and conflicts.
3. Resolve the requested application version/revision and runtime inputs.
4. Prepare isolated directories, ownership, and runtime.
5. Execute adapter installation and dependency steps.
6. Generate configuration and service definitions.
7. Validate installation and service readiness.
8. Persist installed version/state and operation result.

### Upgrade

- Capture current installed version and relevant configuration state.
- Resolve and preflight the target version before changing the active installation.
- Preserve user configuration and persistent application data by default.
- Prefer staged source/runtime preparation and a controlled switch where the application supports it.
- Define rollback or repair behavior for each adapter; do not promise universal rollback if external package changes or data migrations are irreversible.
- Validate the new version before reporting success.

### Uninstall

- Stop and disable the application service.
- Remove only platform-owned program/runtime/configuration paths according to explicit policy.
- Preserve persistent user data by default; data deletion must be a separate explicit operation.
- Never remove files merely because they are located near an application's installation directory.

### Service and health management

The platform service manager should register services consistently with the supported init strategy and Supervisor integration. Each adapter supplies the actual command, environment, working directory, identity, and readiness probe. A process being alive is not equivalent to application readiness; use HTTP/API checks where available, and suitable TCP, process, or command probes for applications that do not expose an HTTP endpoint.

## 8. Security, permissions, and recovery

- Run privileged installation and system configuration operations through explicit administrator authorization.
- Run application services as dedicated non-root identities where supported.
- Keep source, runtime, configuration, persistent data, cache, and logs under explicit ownership and permission policies.
- Never execute untrusted manifest content or interpolate untrusted values into shell commands.
- Validate all application IDs, paths, versions, and user-controlled configuration values.
- Prevent symlink/path traversal in directory creation, migration, cleanup, and rollback.
- Redact credentials, tokens, and signed URLs from logs and operation records.
- Use transactional configuration writes and staged operations where possible.
- Record enough operation state to diagnose interruption and provide a safe repair path.
- Make cleanup ownership-aware; preserve user data and unrelated system files.
- Test failures at each meaningful stage, including partial dependency installation, service registration failure, upgrade interruption, and rollback failure.

## 9. Testing and support evidence

Testing must be layered and application-specific.

| Test layer | Evidence required |
|---|---|
| Static/unit | Manifest schema, adapter contract, CLI routing, path/permission safety, operation state, command execution, configuration transactions. |
| Package/install | Debian 12/13 package build and install, upgrade/uninstall behavior, supported init environments, system dependencies. |
| Runtime provisioning | Correct interpreter/runtime version, isolated environment, dependency installation, version/lock reproducibility. |
| Application deployment | Pinned application source obtained, adapter install completes, configuration and service files are correct. |
| Service validation | Service starts under its intended non-root account and passes application-specific readiness checks. |
| Functional smoke test | Application API/UI responds and a minimal application-level operation succeeds. |
| Accelerator validation | CPU and CUDA software-stack setup tested separately. Actual GPU inference requires a GPU-capable runner or a documented manual test; ordinary GitHub-hosted CI without GPU must report this as not run. |

A successful Debian package build is not proof that an application deploys correctly. A successful service start is not proof that inference works. A CUDA dependency installation on a CPU-only runner is not proof of GPU inference.

Each adapter should have a support matrix listing tested Debian versions, architecture, application revision, runtime version, CPU/CUDA mode, and the highest test layer actually passed.

## 10. Incremental implementation plan

| Phase | Scope | Exit criteria |
|---|---|---|
| **P2.1 — Architecture (this document)** | Audit current A1111 implementation, define platform/adapter responsibilities, runtime isolation, lifecycle, security, and test strategy. | Architecture review; scope and unresolved technical decisions approved. |
| **P2.2 — Shared lifecycle foundation** | Refine adapter contract and registry, operation result/state model, shared command executor, and CLI routing without changing A1111 behavior. | Existing A1111 unit/integration behavior preserved; contract tests; no regression in package/install workflows. |
| **P2.3 — Runtime and dependency primitives** | Extract only proven reusable Python/native runtime provisioning and dependency execution helpers. | A1111 uses the shared primitives; deterministic tests cover interpreter selection, isolation, failure handling, and logs. |
| **P2.4 — First additional Python adapter** | Implement ComfyUI or Forge as the first second application, chosen after version/runtime compatibility research. | Independent install, service, status, upgrade, and failure tests; A1111 remains unaffected. |
| **P2.5 — Additional Python adapter** | Implement the remaining one of ComfyUI/Forge using the validated shared contract. | Same lifecycle evidence and explicit application-specific support matrix. |
| **P2.6 — Native runtime adapters** | Add Ollama and llama.cpp with runtime-specific installation and service behavior. | Native binary/runtime versioning, service lifecycle, health checks, upgrade/uninstall tests. |
| **P2.7 — Cross-application integration** | Validate simultaneous installations, path/user/service isolation, resource conflicts, CLI consistency, and package upgrade behavior. | Debian 12/13 end-to-end matrix; no cross-application data or dependency leakage. |

Phases are review gates, not automatic authorization to implement the next phase. The exact order of ComfyUI and Forge, and the sequencing of Ollama versus llama.cpp, should be finalized after their upstream runtime requirements are audited.

## 11. Decisions required before implementation

1. **Application path layout:** the current manifest validator requires `/apps/<app-id>` for the application path, while the illustrative target layout proposes `/opt/sunshinecloud/apps/<app-id>`. These are not interchangeable. Recommended default: preserve A1111's current paths and do not migrate its installation as part of P2; choose and document a consistent path policy for new applications before changing the manifest schema.
2. **Adapter and CLI capabilities:** which current A1111 methods are truly generic, and how should optional capabilities (such as CPU/CUDA backend selection, HTTP health checks, or installation reports) be exposed without requiring them from every application?
3. **Runtime ownership:** should each application installation own its Python environment independently, with no shared site-packages by default? The recommended default is yes.
4. **Version policy:** define how the CLI selects stable releases versus pinned commits, and whether users may explicitly request development revisions.
5. **Upgrade strategy:** determine which applications support staged deployment/switch-over and which require in-place upgrades with backup and repair.
6. **Service identity:** use one dedicated service account per application by default, subject to upstream requirements and filesystem access needs?
7. **First additional adapter:** implement ComfyUI or Forge first based on the most complete, reproducible upstream installation path and testability.
8. **Native runtime sequencing:** decide whether Ollama or llama.cpp is the first non-Python adapter after reviewing package/source installation and service behavior.

## 12. Conclusion

The repository has a useful foundation for evolving from an A1111-focused deployment tool into SunshineCloud AI Platform: an adapter boundary, application manifest validation, runtime orchestration, permission and persistent-data handling, Supervisor integration, configuration transactions, operation logging, and a growing test suite.

The correct next step is to strengthen the shared application lifecycle contract while preserving application-specific runtime and dependency differences. A1111 remains the compatibility baseline; ComfyUI and Forge require isolated Python deployment strategies; Ollama and llama.cpp require support for native or application-managed runtimes.

**The platform manages applications and their execution environments, not AI models.** No model-management subsystem or model lifecycle feature is proposed in this document. This Phase 2.1 architecture is the authoritative Phase 2 direction and supersedes the model-core/download/shared-storage implementation phases previously listed as a possible roadmap in `ARCHITECTURE_AUDIT.md`.

**P2.1 status: `DRAFT_FOR_REVIEW`.** No runtime code, tests, packaging, dependencies, workflows, release assets, or installed-system state are changed or authorized by this design.
