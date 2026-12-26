# SunshineCloud AI Platform — Acceptance Criteria V1.0

**Status:** Required evidence and release gates

## Global PR gate

- Scope and non-goals are explicit.
- Code and docs agree; no stale product claims.
- Unit/contract tests cover new logic and failure paths.
- Integration tests exercise real OS/process/filesystem/runtime behavior where applicable.
- Latest PR head SHA has fresh required CI results; stale results are insufficient.
- Debian package build/install and Ubuntu deployment paths pass when packaging/runtime surfaces change.
- Rollback, data preservation, permissions, and credential redaction are tested.
- Unavailable physical hardware is reported as unverified, not passed.

## Directory and compatibility

- A1111 source, environment, and data paths remain unchanged and usable.
- New application source roots are exactly `/app/stable-diffusion-webui/` for AUTOMATIC1111, `/app/stable-diffusion-webui-forge/` for Forge, and `/app/stable-diffusion-comfyui/` for ComfyUI. The existing `/apps/automatic1111` installation remains supported at its current path; introducing the new A1111 target must not silently move or remove the existing installation.
- New app environments reside under `/opt/sunshinecloud/environments/<app>/`.
- New app data is isolated under `/var/lib/sunshinecloud/<app>/`.
- Config remains under `/etc/sunshinecloud/`; Supervisor remains backend config under `/etc/supervisor/conf.d/`.
- Install/upgrade/uninstall never silently relocates or removes existing A1111 data.

## F01/F02

- Each supported app resolves to exactly one adapter and validated manifest.
- Shared lifecycle commands dispatch through the adapter interface.
- Adapter contract tests include unsupported optional capability behavior.
- A1111 CLI and lifecycle regression tests pass.

## F03

- Runtime owner/backend/version/path are explicit and validated.
- Existing unmanaged environments are not overwritten.
- Real environment create, interpreter check, dependency install/import, isolation, metadata refresh, and rollback pass.
- PyTorch/CUDA package compatibility is validated independently from physical GPU access.

## F04

- Model metadata and paths are validated and contained.
- Downloads stage before activation and verify integrity where expected.
- Failure/interruption cannot register partial data as usable.
- References prevent unsafe deletion; runtime path mappings resolve correctly.
- No downloaded model content is executed.

## F05

- Hardware facts and confidence levels are explicit.
- CUDA tensor checks are run in the target application environment.
- Real inference is reported only when an actual model inference has run on suitable hardware.

## F06

- Application services use the platform interface and Supervisor backend.
- Start/stop/restart/status/logs/readiness are verified.
- Invalid config is rejected without losing the previous working config.

## F07

- Backup/restore is tested with representative application data.
- Normal uninstall preserves data; explicit purge is scoped and confirmed.
- Migration tests include rollback and interruption.

## F08

- Diagnostics identify app/runtime/service versions and failure state.
- Secrets/tokens are redacted in logs and reports.
- Failure diagnostics are useful and do not mask original exit status.

## F09

- Debian 12/13 package build and installation pass.
- Supported Ubuntu install/deployment checks pass.
- Release assets include package, installer artifacts, source archive, and checksums.
- Repeated tag/release and stale-main scenarios do not fail or publish incorrect assets.
- Upgrade preserves app source, runtime, state, and user data unless the release explicitly migrates them.

## P1 Platform Core exit criteria

- Manifest schema version is required and unsupported/missing versions fail closed (PR #19).
- Registry resolves explicitly registered adapters; capability declarations are validated and app-specific behavior remains adapter-owned (PR #20).
- Mutating lifecycle operations use shared preconditions, per-application cross-process locks, durable operation records, and postcondition checks (PR #21).
- Platform configuration requires schema version 1, rejects unknown fields/versions and symlinked paths, writes atomically, and exposes typed error codes (PR #22).
- CLI authorization matrix is centralized and fail-closed; V1.0 commands, arguments, authorization and error codes are documented (PR #25).
- AUTOMATIC1111 passes the common adapter method/capability/precondition/postcondition regression contract (PR #26).
- Debian 12/13 package/unit tests pass; installer validation passes on Debian 12/13 and Ubuntu 24.04/26.04; A1111 software deployment integration passes on Ubuntu 24.04 CPU, CUDA 12.6 and CUDA 12.8 configurations.
- Physical GPU inference remains a separate acceptance item and is not claimed without an eligible GPU runner.

## P0.8 exit criteria

All seven authoritative documents exist, use consistent names/paths/scope, and are linked from README. Obsolete documents are explicitly superseded. Implementation status is evidence-based. Release workflow duplicate-tag bug has regression coverage and fresh CI. PR review findings are resolved or documented; merge occurs only after required checks pass.
