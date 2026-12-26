> **Historical document — superseded by V1.0.** This Phase 2 design predates the approved SunshineCloud AI Platform V1.0 scope. It is retained as an audit artifact only. Where it conflicts with the V1.0 product and architecture documents, those documents take precedence. In particular, V1.0 includes F04 Model Management and uses the directory compatibility policy in DIRECTORY_STRUCTURE.md.

# Phase 2.1 — Multi-Application Runtime Management Architecture

**Product:** SunshineCloud AI Platform  
**Product positioning:** Linux AI Application & Runtime Management Platform  
**Status:** Roadmap ready for review  
**Baseline:** `main` at `3d0a73b57c19e23840b9deff3675563c03a9a11d` (2026-12-25)  
**Scope:** Codebase audit, target architecture, implementation roadmap, and acceptance criteria. Runtime implementation is tracked in separate phase-specific changes.

## 1. Purpose and scope

SunshineCloud AI Platform is responsible for deploying and managing AI application software and the environments in which those applications run. The platform provides consistent lifecycle and operational capabilities while allowing each application to retain its own installation and runtime requirements.

The applications in the current support scope are:

- **AUTOMATIC1111 / Stable Diffusion WebUI** — currently implemented application and compatibility baseline.
- **ComfyUI** — planned Python application adapter.
- **Stable Diffusion WebUI Forge** — planned Python application adapter.

The current product scope is limited to Python-based AI applications managed through isolated Python environments. Ollama, llama.cpp, and other native-runtime applications are not included in the current support plan.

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
| Application manifests | `manifest.py` currently requires a Python minor version, non-empty compute-backend list, PyTorch specifications for every backend, and an HTTP health check. The current A1111 manifest uses these fields. | The current schema is A1111/Python/PyTorch-specific. It should be evolved carefully to support the differing requirements of additional Python applications while retaining strict validation and backward compatibility for the existing A1111 manifest. |
| Runtime orchestration | `runtime.py` provides Python environment transactions and bundled micromamba/uv provisioning, PyTorch installation inputs, and a general subprocess runner. | Reuse proven command-execution and transaction primitives selectively. Do not assume the current Python/PyTorch runtime implementation is already generic across applications. |
| CLI | `cli.py` exposes lifecycle commands, but adapter resolution uses a static `ADAPTERS` mapping. `launch`, `install`, and `upgrade` expose A1111's CPU/CUDA backend choices universally; diagnostics and launch behavior also call A1111-shaped adapter methods. A fixed `download-model automatic1111 meinamix-v11` special case exists. | P2.2 must separate universal lifecycle commands from optional runtime/backend capabilities, avoid assuming every adapter has A1111-specific report methods, and preserve or explicitly deprecate existing A1111 command compatibility. |
| Persistent data and permissions | `permissions.py` manages application data paths, ownership, permissions, and migration protections. | Make paths and service identities application-scoped while preserving the existing A1111 directory and service behavior. |
| Service management | `services/supervisor.py` manages Supervisor integration; service configuration is generated/managed through platform code. | Reuse the service-management backend, but allow each application to define its own service command, environment, working directory, and lifecycle readiness checks. |
| Configuration transaction | `services/config_transaction.py` provides transactional configuration handling. | Reuse for safe configuration changes where applicable; verify rollback behavior for each adapter's filesystem changes. |
| Logging and operations | `logging.py` provides structured logging/operation output. | Standardize operation context and diagnostics across adapters without hiding application-specific output. |
| Tests | Tests cover adapters, CLI, manifests, runtime, permissions, service management, packaging, and installation scripts. | Expand tests around the shared contract and add independent integration coverage for each supported application. |

### Current implementation boundary

The P2.3 Micromamba-owned Python environment primitives are now merged and validated. The main branch still contains only the AUTOMATIC1111 adapter; ComfyUI is being added independently in the P2.4 implementation PR, and Forge remains the P2.5 target. Do not describe either new adapter as released until its PR is merged and its deployment acceptance evidence is complete. Manifest evolution is driven by each application's verified requirements.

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

The current manifest schema is tailored to A1111. Any evolution for ComfyUI or Forge must be versioned, backward-compatible, and based on verified Python application requirements. Do not generalize the schema speculatively; retain existing A1111 validation behavior while introducing only fields required by an additional supported application.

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

Within the current product scope, manifests describe Python-based application environments. Avoid adding abstractions for native or application-managed runtimes that are not part of the supported application plan.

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

Avoid adding speculative methods before a second adapter needs them. When ComfyUI or Forge exposes a genuine difference, decide whether it belongs in the shared contract, an optional capability, or the adapter itself.

### 5.3 Application identity and isolation

Use stable application IDs (for example `automatic1111`, `comfyui`, and `forge`). Each installation should have explicit paths and ownership.

A proposed layout for new applications, subject to Debian conventions and without migrating existing A1111 installations:

```text
/opt/sunshinecloud/apps/<app-id>/       # application source or installed program
/opt/sunshinecloud/runtimes/<app-id>/   # application-specific runtime/venv if applicable
/etc/sunshinecloud/apps/<app-id>/       # application configuration
/var/lib/sunshinecloud/<app-id>/        # persistent application data
/var/cache/sunshinecloud/<app-id>/      # rebuildable cache
/var/log/sunshinecloud/<app-id>/        # application/platform operation logs
```

This is a target pattern for new applications only. A1111's existing installation directory, runtime location, and environment layout must remain compatible; no forced migration or path relocation is part of the current plan. Any future migration would require a separate explicit decision, backup, rollback, and upgrade test.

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

## 10. End-to-end implementation roadmap

Phase 1 establishes the current-system baseline. Phase 2 turns that baseline into a multi-application platform in independently reviewable, testable increments. P2.1 is the architecture and delivery plan; P2.2–P2.7 are implementation and release gates.

| Phase | Scope and expected deliverables | Exit criteria / acceptance evidence |
|---|---|---|
| **P1 — Existing architecture audit** | Inspect the current A1111 implementation, package/install flows, adapter and manifest boundaries, runtime, permissions, Supervisor integration, transactions, tests, and known limitations. Record the baseline and risks. | Audit document reviewed; current A1111 behavior and constraints identified; no unsupported claim that ComfyUI or Forge is already implemented. |
| **P2.1 — Architecture and delivery plan** | Define product scope, platform/adapter responsibilities, Python environment isolation, compatibility rules, phase dependencies, test matrix, release gates, and final completion criteria. | This document reviewed and accepted as the Phase 2 source of truth. Scope explicitly excludes model management, Ollama, llama.cpp, and other native-runtime applications. |
| **P2.2 — Shared lifecycle foundation** | Refine the adapter contract and application registry/resolver; define structured operation results, errors, and state; isolate universal lifecycle CLI routing from A1111-only options/reporting; standardize command execution/log context where it is genuinely shared. Preserve existing A1111 commands and behavior. Record decisions for new-app paths, service identities, and optional capabilities before changing their contracts. | A1111 contract/CLI regression tests pass; new contract and registry tests cover success, unsupported optional capabilities, invalid app IDs, and adapter resolution; command execution tests cover argv, cwd, environment, stdout/stderr, exit status, timeout/failure handling and secret redaction; package/install workflows remain green on Debian 12/13; no forced A1111 path, venv, service-user, or data migration. |
| **P2.3 — Python runtime and dependency primitives** | Extract reusable Python interpreter discovery/selection, Micromamba-owned per-application Python prefix creation/validation, uv package installation inside those prefixes, runtime ownership metadata, and failure diagnostics. Keep dependency versions, install order, PyTorch/CUDA decisions, and lock inputs adapter-owned. Migrate A1111 only where existing behavior can be preserved. Standalone `uv venv` is not an environment-management backend. | Tests prove distinct Micromamba prefixes and site-packages for separate apps; explicit interpreter/tool selection; no accidental system-pip use; deterministic command context and logs; failure/partial-install handling; A1111 CPU and CUDA software-stack deployment regressions pass. No claim of GPU inference without GPU-backed execution. |
| **P2.4 — ComfyUI adapter (first additional application)** | Implement ComfyUI as an independent adapter using pinned upstream revision `42fcf290e59d10fc02f0ffeda9a2be8232402b88` (ComfyUI 0.50.0). Use Python 3.13, a Micromamba-owned prefix, uv for non-Torch requirements, an application-scoped `comfyui` service identity, `/system_stats` readiness, and `--base-directory` for persistent data. Add CPU, legacy CUDA 12.6, and modern CUDA 13.0 software backends with explicit PyTorch/torchvision pairs. | Real ComfyUI CPU service lifecycle and HTTP readiness pass on Ubuntu 24.04; CUDA 12.6/CUDA 13.0 software wheels and imports pass on CPU-only hosted runners with service startup explicitly deferred; GPU-backed CUDA service readiness requires a physical GPU runner; Debian 12/13 package builds pass; source, environment, metadata, and data paths remain isolated; service runs as `comfyui`; readiness is verified over HTTP; package reconfiguration preserves source/environment/data and stopped/running state; failure rollback and unmanaged-path protections pass; A1111 regression suite remains green. Physical GPU inference is separate and is not claimed without a GPU runner. |
| **P2.5 — Stable Diffusion WebUI Forge adapter** | Implement Forge as an independent adapter using its own audited upstream revision, Python/Torch compatibility matrix, dependency install plan, launch contract, service identity, and readiness behavior. Reuse only generic platform primitives; do not import A1111 adapter internals or add application-specific branches to Core. | Same install, isolation, service, readiness, upgrade, uninstall, diagnostics, and failure evidence as P2.4; both additional adapters pass their own tests; no dependency/site-packages leakage between any applications. |
| **P2.6 — Cross-application integration and compatibility** | Test A1111, ComfyUI, and Forge both independently and concurrently. Exercise shared CLI behavior, path/user/service isolation, ports and resource conflicts, package upgrade/reinstall, service recovery, configuration preservation, and interrupted operations. | Debian 12/13 end-to-end matrix passes for all supported apps; concurrent installations do not overwrite source, venv, config, data, logs, or service definitions; each app can be independently upgraded/restarted/uninstalled; no cross-app dependency leakage; A1111 legacy paths and behavior remain intact. CPU and CUDA software deployment results are reported separately; GPU inference is marked not run unless a GPU runner actually executes it. |
| **P2.7 — Release qualification and Phase 2 completion** | Finalize support matrix, user/admin documentation, install/upgrade/uninstall guidance, known limitations, release notes, Debian package and installer artifacts, and rollback/recovery instructions. Run the complete release-candidate validation from a clean environment. | All P2.2–P2.6 exit criteria are met; required CI and clean-install/upgrade tests pass; release assets correspond to the tested commit and declared version; documentation matches actual commands/paths; no open blocker or untriaged critical/high-severity regression; support matrix states exact OS/app/runtime/backend/test-level evidence. Phase 2 may be declared complete only after this gate. |

### 10.1 Dependency and review gates

The intended dependency chain is:

`P1 → P2.1 → P2.2 → P2.3 → P2.4 → P2.5 → P2.6 → P2.7`

- P2.1 is a design/review deliverable, not a runtime implementation.
- P2.2 must establish a stable, backward-compatible foundation before runtime extraction.
- P2.3 must demonstrate that shared Python primitives preserve A1111 behavior before a second adapter depends on them.
- P2.4 and P2.5 may share research or documentation work, but implementation should build on the validated contract and runtime primitives.
- P2.6 is the cross-application integration gate; P2.7 is the release and project-completion gate.
- Each phase is a separate reviewable code/documentation change with its own tests and acceptance evidence. A phase passing does not automatically authorize unrelated scope expansion.
- If an exit criterion fails, fix or explicitly defer it with a documented rationale; do not silently mark the phase complete.

### 10.2 Definition of done for the overall Phase 2

Phase 2 is complete only when all of the following are true:

1. A1111 remains supported without forced migration of its existing installation directory, runtime/venv, service identity, or persistent data.
2. A1111, ComfyUI, and Forge are independently installable and manageable through the platform's documented lifecycle commands.
3. Every Python application has its own Micromamba-managed isolated Python environment by default; uv operates inside that prefix and Python dependencies/site-packages are not shared. A standalone uv-created venv is not an acceptable replacement for Micromamba ownership.
4. Each adapter owns application-specific source/version policy, dependency constraints, configuration, service command, readiness checks, and upgrade behavior.
5. Shared platform lifecycle, diagnostics, permissions, service registration, and operation logging behave consistently without forcing A1111-specific options on every app.
6. Applications can coexist without cross-app filesystem, service, configuration, or Python dependency interference.
7. Install, upgrade, uninstall, failure recovery, and preservation of user data are covered by automated tests and documented operational behavior.
8. Debian 12/13 package and deployment evidence is available for all three applications, with CPU/CUDA software-stack setup and actual GPU inference clearly distinguished.
9. Release artifacts, version metadata, installation instructions, support matrix, and known limitations agree with the tested release candidate.
10. No platform-wide model-management subsystem is introduced; model lifecycle remains application-owned.

## 11. Decisions required before or during implementation

The following decisions must be resolved at the phase where they affect implementation and recorded in the relevant PR/design note. They must not be guessed or allowed to cause an implicit A1111 migration.

1. **Application path policy:** preserve all existing A1111 paths. Before P2.2 changes manifest/path contracts, decide and test the canonical layout for new applications and ensure validation can support both the legacy A1111 layout and the new-app policy without rewriting A1111 state.
2. **Adapter and CLI capabilities:** identify which current A1111 methods are generic and represent CPU/CUDA choices, installation reports, and health checks as optional capabilities where appropriate. Do not require every adapter to implement A1111-specific behavior.
3. **Python environment ownership:** fixed decision — each Python application has its own virtual environment by default. Python dependencies and site-packages are not shared across applications.
4. **Version policy:** define stable-release selection, pinned revisions, and whether explicit development revisions are supported; record the selected revision in deployment state.
5. **Upgrade strategy:** define staged deployment/switch-over or in-place upgrade per application, including backup, data/config preservation, and repair behavior. Do not promise rollback for irreversible upstream/data changes.
6. **Service identity:** preserve A1111's existing service identity and permissions. Decide a dedicated identity policy for new applications based on least privilege and verified filesystem requirements.
7. **First additional adapter — resolved:** ComfyUI is selected for P2.4. Its upstream is actively maintained, supports Python 3.12–3.14 (3.13 is described as very well supported), exposes `/system_stats` for readiness, and supports `--base-directory` for relocating model/custom-node/input/output/user data. Forge remains P2.5. See `docs/P2.4_COMFYUI_ADAPTER.md` for the pinned revision and accelerator compatibility evidence.
8. **Support matrix:** confirm the exact Debian architectures and CPU/CUDA combinations that can be tested in available CI. Mark unavailable GPU inference validation explicitly rather than inferring it from package installation.

## 12. Phase 2 execution rules

- Keep P2.1 architecture documentation separate from runtime implementation PRs.
- Use one focused PR per implementation phase where practical. Each PR must state the phase, scope, compatibility risks, tests run, test results, and unmet acceptance criteria.
- Do not combine unrelated refactoring, naming changes, model-management work, or unsupported application types with a phase.
- Run focused tests during development and the relevant full regression/package/deployment matrix before declaring a phase complete.
- Never report a test as passed unless its result is available; never classify a failure as pre-existing without a controlled comparison.
- Publish Debian packages and installer artifacts to GitHub Releases only after the tested version and artifacts are verified; identify the exact version in release notes.
- Do not claim GPU inference success from CPU-only CI or CUDA package installation.
- P2.2 may begin once the roadmap direction is accepted. Decisions must be recorded before changing the path, service-identity, or optional-capability contracts they affect; work that does not depend on unresolved decisions may proceed independently.

## 13. Conclusion and authority

The repository has a useful foundation for evolving from an A1111-focused deployment tool into SunshineCloud AI Platform: an adapter boundary, application manifest validation, runtime orchestration, permission and persistent-data handling, Supervisor integration, configuration transactions, operation logging, and a growing test suite.

The approved direction is a shared platform lifecycle with specialized adapters for AUTOMATIC1111, ComfyUI, and Stable Diffusion WebUI Forge. Each Python application uses its own isolated virtual environment by default. A1111 remains the compatibility baseline, and its existing installation/runtime layout is not subject to forced migration.

The platform manages applications and their execution environments, not AI models. Ollama, llama.cpp, other native-runtime applications, and platform-wide model management remain outside the current product scope.

This document is the authoritative Phase 2 architecture, roadmap, and acceptance reference. It supersedes model-core/download/shared-storage implementation phases previously listed as a possible roadmap in `ARCHITECTURE_AUDIT.md`.

**P2.1 status: `ROADMAP_READY_FOR_REVIEW`.** This document defines the complete route and exit criteria; it does not itself contain runtime code. P2.2 is a separate implementation change and must be validated against the acceptance criteria above.
