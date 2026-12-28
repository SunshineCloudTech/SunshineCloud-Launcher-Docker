# SunshineCloud AI Platform — Feature Specification V1.0

**Status:** Authoritative functional requirements  
**Scope:** F01–F09; requirements do not imply implementation completion.

## F01 — Platform Core

Own CLI entry points, configuration loading, application registry/resolution, operation contracts, locking, permissions, structured errors, and shared execution primitives. Keep Core independent of A1111/ComfyUI/Forge implementation details. Preserve documented V1.0 interfaces during additive evolution. Every operation must define owner, inputs, outputs, errors, and recovery behavior.

## F02 — AI Application Management

Support install, validate, configure, launch/start, stop, restart, status, logs, health/readiness, upgrade, and uninstall through an adapter contract. V1.0 applications: AUTOMATIC1111, Forge, and ComfyUI. Each adapter owns upstream-specific checkout, dependencies, setup, launch arguments, readiness, and application-specific paths. Pin audited upstream revisions; do not assume identical Python versions or dependency strategies.

## F03 — Python and Runtime Management

Micromamba is mandatory and is the sole lifecycle manager for Base and per-application named environments under /opt/sunshinecloud/envs/<app>; do not create uv venvs or alternate environment owners. Python package installation uses Micromamba's native use_uv integration through YAML pip sections, not direct uv pip/pip bypasses. For PyTorch, the selected official PyTorch wheel index is UV_INDEX (primary) and official PyPI is UV_DEFAULT_INDEX (fallback); no mirrors/proxy indexes. Every adapter declares CPU/cu126/cu128/cu130 with complete torch/torchvision/non-null torchaudio pins, exact Python ABI, wheel index, CUDA metadata, NVIDIA driver compatibility floor/recommended driver, and compute-capability policy. Validate real environment creation, interpreter/ABI, metadata, dependency installation/import, isolation, ownership, replacement/rollback, and supported OS behavior.

## F04 — Model Management

Provide a platform model domain independent of any one application: model metadata/types, source/provider abstraction, download tasks, integrity verification, scanning/registration, storage, runtime-specific path mapping, reference tracking, and safe removal. Initial provider scope, authentication, license/terms handling, and supported model types must be documented before implementation. Treat URLs, filenames, metadata, archives, and downloaded content as untrusted. Never execute model payloads. Required model preload/selection is integrated into each adapter's install/configure flow. PR #37 / Issue #112 implements the initial all-adapter install-time preload slice: one manifest-declared preset, staged SHA-256 verification, a root-owned shared store, reference registry, and application-native symlink mapping. The target interface has no standalone model-download CLI. This bootstrap does not complete F04; provider/catalog/authentication, download task lifecycle, scanning/registration, broader format support, and reference-aware safe deletion remain tracked by Issue #110.

## F05 — Hardware Management

Report CPU, memory, disk, NVIDIA GPU, driver, CUDA runtime/toolkit indicators, and application-relevant capabilities. Declare and validate NVIDIA minor-compatibility driver floors separately from recommended/full Toolkit drivers, plus per-backend compute-capability requirements and the multi-GPU policy. Report evidence levels separately:
1. Hardware discovered.
2. Driver/CUDA software stack identified.
3. PyTorch CUDA tensor operation succeeded on a physical GPU.
4. Real application/model inference succeeded on suitable hardware.

Recommendations must disclose uncertainty and resource requirements. Software wheel installation/imports on a CPU-only runner are not evidence for levels 3 or 4.

## F06 — Service Management

Expose a platform service interface for install/configure/start/stop/restart/status/logs/readiness. Supervisor is the V1.0 backend. Adapters provide service definitions and readiness semantics; Core application logic must not shell out to Supervisor directly. Service configuration changes must be validated and recoverable.

## F07 — User Data Management

Keep application data independent from replaceable source and runtime. Define backup/restore and retention behavior. Ordinary upgrade/uninstall preserves user data. Destructive purge requires explicit confirmation and precise ownership boundaries. Any migration requires preflight, backup, verification, rollback, and tested compatibility.

## F08 — Logs and Diagnostics

Provide structured, timestamped, redacted operation logs and actionable diagnostics across Core, adapters, runtimes, services, and packaging. Diagnostics must distinguish observed facts from recommendations and include relevant versions, paths, service state, and failure context without leaking credentials.

## F09 — Software Delivery and Updates

Publish versioned Debian packages and Release assets. End users use GitHub Releases and documented package installation. CI validates package build/install on Debian 12/13 and supported Ubuntu deployment paths. Release creation must be idempotent and stale runs must not publish. Upgrades preserve applications, runtimes, and user data unless explicitly changed.

## Cross-cutting requirements

- Every operation has a defined owner, inputs, outputs, errors, and recovery behavior.
- Every new path is declared centrally and tested for ownership/permissions.
- Every adapter has contract tests plus real integration coverage appropriate to its upstream.
- Mock tests cannot substitute for real environment, package, service, or download integration tests.
- A passing workflow is evidence only for the checks it actually executed on that exact commit.
- GPU inference is not claimed from CPU-only hosted runners.
- See [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md) for sequencing and [ACCEPTANCE_CRITERIA.md](ACCEPTANCE_CRITERIA.md) for pass/fail gates.
