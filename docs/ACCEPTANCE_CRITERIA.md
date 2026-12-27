# SunshineCloud AI Platform — Acceptance Criteria V1.0

**Status:** Required pass/fail evidence and release gates.  
**Authority:** This document defines acceptance evidence; stage order is in [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md).

## 1. Global PR gate

- Goal, scope, non-goals, design, risks, rollback, and acceptance are explicit.
- Code and documentation agree; no stale product claims.
- Unit/contract tests cover new logic and failure paths.
- Integration tests exercise real OS/process/filesystem/runtime behavior where applicable.
- Required CI results belong to the exact latest PR head SHA. A new commit invalidates earlier results as final-head evidence.
- Workflow jobs must actually execute. A workflow run with zero jobs, skipped required jobs, or cancelled jobs is not a pass.
- Debian package build/install and Ubuntu deployment paths pass when packaging/runtime surfaces change.
- Rollback, data preservation, permissions, and credential redaction are tested.
- Unavailable physical hardware is reported as unverified, not passed.
- CI success proves only the checks that ran; it does not independently complete an Issue, stage, or product module.

## 2. Product, architecture, and data invariants

- Product name and V1.0 scope match [PRODUCT_VISION.md](PRODUCT_VISION.md).
- Each supported application resolves to exactly one validated manifest and independent adapter.
- Core remains application-agnostic; application-specific behavior remains in its adapter.
- Micromamba is a standalone executable; its root prefix is /opt/sunshinecloud and Base remains intentionally empty (no Python, pip or application packages). Python/pip are installed only in named application environments under /opt/sunshinecloud/envs/<app>. Any legacy Base Python is preserved but never used (#114).
- uv installs packages only through Micromamba's native use_uv integration inside the named managed environment.
- Supervisor is accessed through the platform service interface, not directly from Core application logic.
- Existing A1111 source `/apps/automatic1111` and environment `/opt/sunshinecloud/envs/automatic1111` remain supported and are never silently moved or removed.
- Fresh source roots: `/app/stable-diffusion-webui/`, `/app/stable-diffusion-webui-forge/`, `/app/stable-diffusion-comfyui/`. If only a valid legacy `/apps/automatic1111` Git checkout exists, use it in place; if both A1111 paths exist or the legacy tree is unsafe, fail safely without moving or deleting either.
- New named Micromamba environments: `/opt/sunshinecloud/envs/<app>/`; root prefix `/opt/sunshinecloud` with intentionally empty Base, shared `pkgs/`, and `use_uv: true`; user data: `/var/lib/sunshinecloud/<app>/`; config: `/etc/sunshinecloud/`; Supervisor config: `/etc/supervisor/conf.d/`.
- Ordinary upgrade/uninstall preserves user data. Purge is explicit, scoped, and confirmed.
- Any migration includes preflight, backup, verification, rollback, and compatibility tests.

## 3. Functional module acceptance

### F01 — Platform Core
- Versioned manifests/configuration reject missing or unsupported schema versions.
- Registry resolves explicitly registered adapters and validates capability declarations.
- Mutating operations use shared preconditions, per-application locks, durable operation records, postcondition checks, and typed errors.
- Authorization fails closed; command execution avoids unsafe shell interpolation.

### F02 — AI Application Management
- A1111, Forge, and ComfyUI independently implement the supported adapter contract.
- Install/configure/start/stop/restart/status/logs/readiness/upgrade/uninstall are tested where declared supported.
- Unsupported optional capabilities fail clearly, not as fake success/no-op.
- Each app's upstream source and required auxiliary inputs are pinned and verified.

### F03 — Python and Runtime Management
- Runtime owner/backend/version/path are explicit and validated.
- Existing unmanaged environments are not overwritten.
- Real Micromamba environment creation, interpreter checks, dependency install/import, isolation, metadata, replacement, and rollback pass.
- uv operates through Micromamba's native use_uv integration inside Micromamba-managed named environments only; no uv venv or direct production uv/pip bypass.
- Official PyTorch wheel index is primary and official PyPI is fallback; no mirror or proxy index.
- Every app/backend pins torch, torchvision and non-null torchaudio, exact Python ABI, official wheel index and CUDA metadata. CUDA expected metadata is CPU=None, cu126="12.6", cu128="12.8", cu130="13.0".
- PyTorch/CUDA package compatibility is validated independently from physical GPU access.

### F04 — Model Management
- Provider scope, authentication, supported formats/types, license/terms and trust boundaries are documented.
- Metadata and paths are validated and contained.
- Downloads stage before activation and verify integrity where expected.
- Failure/interruption cannot register partial data as usable.
- References prevent unsafe deletion; adapter path mappings resolve correctly.
- A bootstrap slice (#112) preloads a manifest-declared model during every adapter install, verifies SHA-256 before activation, stores bytes in a root-owned shared store, tracks per-app references, and maps the model into each app's native path. Service start rechecks the managed link and immutable file metadata without rehashing multi-gigabyte weights on every restart. No standalone model-download CLI remains in the target interface.
- Full F04 remains open in #110: provider/catalog/authentication, download task lifecycle, scan/register, broader format support, reference-aware safe deletion and generic model lifecycle.
- No downloaded model content is executed.

### F05 — Hardware Management
- Hardware facts and confidence/evidence levels are explicit.
- Each backend declares NVIDIA minor-compatibility driver floor, recommended/full Toolkit driver and compute-capability policy. CUDA 12.6/12.8 use a 525.60.13 Linux minor-compatibility floor with recommended drivers 560.35.05/570.124.06; PyTorch 2.11 cu126 includes Maxwell (SM 5.0)+, cu128 requires Turing (SM 7.5)+ based on the installed wheel's compiled architecture flags, and cu130 uses a 580+ floor, recommended 580.65.06 and Turing (SM 7.5)+.
- Driver/CUDA stack identification is distinguished from physical GPU access.
- CUDA tensor checks run in the target application environment on a physical GPU.
- Real inference is reported only after a real model inference has run on suitable hardware.

### F06 — Service Management
- Application services use the platform interface and Supervisor backend.
- Start/stop/restart/status/logs/readiness are verified.
- Invalid config is rejected without losing the previous working config.
- Service-user identity, permissions, and process ownership are checked.

### F07 — User Data Management
- Backup/restore is tested with representative application data, checksums, staging and rollback.
- Normal upgrade/uninstall preserves data; explicit purge is separately confirmed.
- Normal uninstall preserves data; explicit purge is scoped and confirmed.
- Migration tests include rollback and interruption.
- Application-owned paths, symlinks, and shared directories are protected.

### F08 — Logs and Diagnostics
- Diagnostics identify app/runtime/service versions and failure state.
- Secrets/tokens are redacted in logs and reports.
- Failure diagnostics are useful and do not mask original exit status.
- Operation records distinguish running, succeeded, failed, and interrupted states.

### F09 — Software Delivery and Updates
- Debian 12/13 package build and installation pass.
- Supported Ubuntu install/deployment checks pass.
- Release assets include package, installer artifacts, source archive, and checksums.
- Repeated tag/release and stale-run scenarios do not publish incorrect assets.
- Upgrade preserves app source, runtime, state, and user data unless the release explicitly migrates them.

## 4. Stage exit gates

### P0 — Product and architecture baseline
All authoritative product, feature, architecture, roadmap, acceptance, status, and README references exist and agree. Historical documents are marked superseded where needed.

### P1 — Platform Core
- Manifest schema version is required and unsupported/missing versions fail closed (PR #19).
- Registry resolves explicitly registered adapters; capability declarations are validated (PR #20).
- Mutating lifecycle operations use shared preconditions, per-application locks, durable operation records, and postcondition checks (PR #21).
- Versioned configuration, typed errors, permission policy, CLI contract, and A1111 adapter regression are accepted (PRs #22, #25, #26).
- Debian 12/13 package tests and relevant Ubuntu installer/deployment matrix passed on the exact final heads.
- Physical GPU inference remains a separate item and is not claimed without suitable hardware.

### P2.1 — Architecture and delivery plan
Approved architecture, explicit dependencies, detailed P2.2–P2.7 plan, and atomic Issue/acceptance map exist.

### P2.2 — Shared lifecycle foundation
Shared adapter/operation/command/permission/logging contracts and failure-path tests pass; real package/deployment checks pass for changed surfaces.

### P2.3 — Python runtime/dependency primitives
Real Micromamba + uv installation, ownership metadata, isolation, dependency/import, rollback and supported OS checks pass. CUDA software setup is not GPU inference.

### P2.4 — ComfyUI adapter
Independent adapter/manifest, pinned inputs, CPU and supported CUDA software setup, service readiness/lifecycle, data safety, package and installer matrix pass on the exact final PR head and merge follow-up.

### P2.5 — Forge adapter
- Forge is independent of A1111/ComfyUI adapter internals.
- Micromamba/uv ownership, pinned source/auxiliary repositories, CLIP and dependency inventory are verified.
- Forge CPU deployment reaches HTTP readiness; service runs as forge; public lifecycle commands and install-record state are checked.
- Data ownership, source-local config_states, rollback, reconfigure, and default-uninstall retention are verified.
- All three adapters pass CPU, CUDA 12.6, CUDA 12.8 and CUDA 13.0 software installation/import and no-GPU deferred-start checks (12 combinations total); complete torch/torchvision/torchaudio family and exact CUDA metadata are verified.
- CUDA13 hardware policy requires compatible Turing-or-newer GPUs; no physical GPU inference claim from hosted CI.
- All adapters install and verify the default model during install; the shared store, registry references, app-native symlinks and safe no-GPU service deferral are checked in deployment tests. A1111 reuses a valid legacy `/apps/automatic1111` checkout only when the new source path is absent; conflicting/unsafe paths fail without destructive movement (#113).
- The exact final PR head's deployment workflow creates and passes all 12 application/backend combinations. Package, installer and PyTorch family/ABI/architecture workflows also pass.
- All required child Issues and final gate have evidence-backed closure. Zero-job deployment workflows are blockers, not passes.

### P2.6 — Cross-application integration
Three applications can operate concurrently with independent environments/accounts/ports/data. Locking, operations, upgrades, reconfigure, rollback, uninstall, package and installer lifecycle pass the full matrix. Issues #47–#51 are closed with evidence.

### P2.7 — V1.0 release gate
All mandatory F01–F09 requirements pass, including F04 Model Management (#110), F05 driver/compute-capability policy (#109), and generic F07 User Data Management (#111). Clean install/upgrade/recovery/uninstall, support matrix, security/data review, docs, versioned artifacts/checksums and release sign-off are complete. Issues #52–#55 and #109–#114 are closed with evidence.

## 5. Hardware evidence taxonomy

| Level | Evidence | What it does not prove |
|---|---|---|
| H1 | CPU/RAM/disk/GPU hardware discovery | Driver usability or application runtime |
| H2 | NVIDIA driver and CUDA software stack identified; correct wheels installed/imported | Physical CUDA tensor execution |
| H3 | PyTorch CUDA tensor operation on a physical GPU succeeds | Application/model inference |
| H4 | Real supported application performs model inference on suitable hardware | General compatibility with every model/GPU |

A CPU-only hosted runner may establish H2 software installation/import evidence. It cannot establish H3 or H4.

## 6. Issue, PR, and CI evidence rules

- Every independently verifiable task has an Issue with goal, scope, non-goals, tests, risks, rollback, and acceptance.
- Close an Issue only when all its acceptance criteria are met and the final evidence is recorded in the Issue.
- Parent Issues summarize child work and blockers; they do not substitute for child acceptance.
- PRs reference the Issues they implement. Required CI must run on the exact final PR head.
- A workflow run with zero jobs, or with required jobs skipped, does not satisfy deployment acceptance.
- Implementation status records merged code separately from open PR work and separately from physical-hardware evidence.
