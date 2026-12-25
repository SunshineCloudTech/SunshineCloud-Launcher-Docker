# SunshineCloud Platform Architecture Audit

**Audit phase:** Phase 1 — repository and implementation audit
**Scope:** Current tracked source, packaging, installer, tests, CI workflows, and user/developer documentation.
**Worktree at audit start:** `main` at `origin/main`, clean.
**Change boundary:** This phase records findings and a staged implementation plan only. No runtime architecture or application code was changed.

## Executive summary

The repository is a compact, manifest-driven Linux platform whose implemented application lifecycle currently supports **AUTOMATIC1111 only**. It already has substantial reusable infrastructure: a generic adapter interface, strict per-application manifests, isolated Python environment creation, transactional install/upgrade rollback, non-root Supervisor services, persistent-data migration and symlink protections, scoped Git trust, package-bundled checksum-pinned framework tools, and detailed deployment diagnostics.

The model feature is not yet a model-management subsystem. The CLI exposes one administrator-only `download-model automatic1111 meinamix-v11` operation with a fixed Hugging Face URL, filename, and SHA256; the model is placed directly in AUTOMATIC1111's data directory. There is no catalog/registry, provider abstraction, resumable task state, model scanner, compatibility database, shared storage, reference tracking, or model lifecycle API. ComfyUI, Forge, and llama.cpp have no manifests or adapters. The repository's current architecture can support these additions incrementally, but the A1111 CLI, state record, paths, Debian maintainer scripts, and CI expectations must remain backward-compatible.

## Existing implementation

| Area | Implemented behavior | Evidence |
| --- | --- | --- |
| CLI | `argparse` lifecycle commands and standalone compatibility entrypoints; list/version/doctor/health; legacy model command constrained to one application and one model. | `src/sunshinecloud/cli.py`, `pyproject.toml` |
| Runtime registration | JSON manifests describe pinned source commit, paths, Python/PyTorch backends, dependencies, service account, command, and HTTP health endpoint. System manifests override package manifests. | `src/sunshinecloud/manifest.py`, `src/sunshinecloud/manifests/automatic1111.json` |
| Runtime adapter | Abstract lifecycle contract covers validate/install/start/stop/restart/status/logs/health/upgrade/uninstall; only `Automatic1111Adapter` is registered. | `src/sunshinecloud/adapters/base.py`, `src/sunshinecloud/adapters/__init__.py`, `src/sunshinecloud/adapters/automatic1111.py` |
| A1111 deployment | Pinned source and dependency commits, isolated Python 3.10 environment, CPU/CUDA PyTorch selection, transactional environment/source replacement, health checks, and rollback. Service runs under non-root `sdwebui`. | `src/sunshinecloud/adapters/automatic1111.py`, A1111 manifest |
| Model handling | Detects `.safetensors`/`.ckpt` checkpoints in the A1111 data/source directories. The legacy CLI downloads one preset using aria2 continuation plus a pinned SHA256. | `src/sunshinecloud/adapters/automatic1111.py`, `src/sunshinecloud/cli.py` |
| Hardware diagnostics | Reads NVIDIA name/driver/memory strings using `nvidia-smi`; CUDA runtime diagnostic performs a small real PyTorch tensor operation when called inside an installed environment. | `src/sunshinecloud/hardware.py`, `src/sunshinecloud/cli.py` |
| Service management | Supervisor configuration is generated per manifest, services run as the manifest's non-root user, and configuration updates are validated/rolled back. HTTP health checks use localhost. OpenRC/SysVinit can start Supervisor; systemd is not supported by the current implementation. | `src/sunshinecloud/services/supervisor.py`, `src/sunshinecloud/services/config_transaction.py` |
| Permissions and persistence | A1111 user data is separated from replaceable source and Python environment. Upgrade migrates a specific allowlist of persistent paths, rejects unsafe links/conflicts, and normal uninstall preserves data unless explicit purge is confirmed. | `src/sunshinecloud/permissions.py`, `src/sunshinecloud/adapters/automatic1111.py` |
| Debian package | One `amd64` `sunshinecloud-platform` package installs framework tools and declares base dependencies. Post-install creates shared admin/runtime groups and the A1111 service account; it does not install an AI application or model. Runtime tools are vendored with checksums and copied to persistent `/opt` paths. | `debian/control`, `debian/postinst`, `debian/rules`, `debian/runtime-tools.lock.json` |
| CI and tests | Unit tests, Debian 12/13 package build/install checks, Ubuntu/Debian installer smoke tests, A1111 CPU/CUDA software-deployment matrix, and an optional self-hosted NVIDIA CUDA tensor test. | `.github/workflows/*.yml`, `tests/`, `docs/TESTING.md` |

## Missing capabilities against the requested target

### Model management

- Model metadata is embedded in CLI logic rather than a versioned catalog. There is no extensible model type or metadata schema.
- Hugging Face and CivitAI are not providers. The current preset happens to use a Hugging Face URL; there is no CivitAI API/token handling.
- Downloads do not have managed task state, observable progress/speed, pause/cancel semantics, retry policy, provider failover, destination staging, or independent recovery/verification workflow. `aria2 --continue` is used only for this single command.
- A SHA256 is pinned for the one hard-coded preset, but there is no reusable validator, scanner, manifest-vs-file integrity report, or trust/verification-level model.
- There is no shared model root, runtime-specific path mapping, model registry, reference tracking, or safe remove operation.
- Model detection is checkpoint-only and extension-based; LoRA, VAE, ControlNet, embeddings, CLIP/UNet/diffusion weights, and GGUF are not modeled.
- Runtime/model architecture compatibility, quantization, hardware recommendations, RAM/storage estimates, and performance warning levels are absent.

### Runtime management

- ComfyUI, Forge, and llama.cpp are not registered or implemented. Existing docs mention ComfyUI, Ollama, and llama.cpp as planned, but not Forge; those statements are planning notes, not implemented support.
- The current manifest and adapter paths are A1111-oriented: Python/PyTorch requirements are mandatory, app/data/environment locations are fixed to the `automatic1111` namespace, and model checks assume Stable Diffusion checkpoints.
- There is no native non-Python runtime/build backend for llama.cpp, CUDA build orchestration, GGUF shard handling, GPU-offload/context/concurrency parameters, or managed HTTP server.
- Current hardware inspection does not report system RAM, CPU core count, free disk space, per-device structured VRAM values, or CPU/GPU suitability categories.

### Packaging, operations, and verification

- Debian account creation, maintainer-script cleanup, service configuration, and install record reconciliation explicitly name A1111/`sdwebui`; these must become runtime-aware without purging shared model data.
- The core package currently includes `aria2` as a dependency for the one model downloader. Runtime applications are not package dependencies, which is an important invariant to preserve.
- CI does not test a generic model manager, verified model download, interruption/resume, provider authorization, shared-storage references, or runtime-specific ComfyUI/Forge/llama.cpp installation.
- Standard runners validate CUDA-enabled Python wheels and CPU operations, not actual GPU inference. The optional self-hosted job only runs a CUDA tensor smoke test; the GTX 1050 Ti generation result is documented as a local hardware result, not a workflow artifact.
- Existing A1111 integration deliberately does not start the WebUI or generate an image because CI supplies no checkpoint. It does not prove actual model download or image generation.

## Reusable components and change surfaces

### Reuse

- Keep `ApplicationAdapter` as the compatibility boundary while evolving the registry and adding adapters.
- Reuse strict manifest validation and system-over-package manifest precedence for runtime declarations.
- Reuse `runtime.create_environment`, pinned tool installation, operation logging, `record_install`, `FileSnapshot`, and Supervisor transactional activation where their assumptions apply.
- Reuse `assert_no_symlink_components`, installation locks, non-root service identity, and the existing distinction between replaceable runtime files and persistent user data.
- Reuse `hardware.nvidia_status`/`cuda_runtime_status` as starting points, extending their structured output rather than inferring model recommendations from file extensions.
- Preserve the current `download-model` parser/behavior as a legacy shim when a shared model manager is introduced.

### Likely change surfaces

- New independent model domain modules under `src/sunshinecloud/` for schema/catalog, storage/reference registry, provider/download tasks, validation/scanning, and compatibility.
- `cli.py` and `pyproject.toml` for additive `models`/`runtime` commands while retaining current aliases and positional syntax.
- `manifest.py`, adapter registration, and runtime manifest schema for capabilities that differ among Python WebUIs and native binaries.
- `automatic1111.py` to consume the shared model interface without changing A1111 installation/service semantics.
- Dedicated ComfyUI, Forge, and llama.cpp adapters/manifests. Forge dependencies and CLI behavior must be checked against its own pinned upstream source; they must not be copied from A1111.
- `permissions.py`, `debian/postinst`, `prerm`, `postrm`, `debian/control`, package install lists, and service configuration for shared directories, per-runtime accounts, and data-preserving uninstall.
- `tests/`, `.github/workflows/`, and docs to distinguish simulated/provider tests, CPU integration, GPU build checks, and real physical-GPU inference.

## Compatibility and migration risks

1. **CLI compatibility:** `download-model automatic1111 meinamix-v11`, `sunshinecloud-*` lifecycle entrypoints, and `sunshinecloud-admin` are documented and tested contracts. Replacing positional commands or removing the preset would break existing users.
2. **Persistent data:** A1111 currently owns `/var/lib/sunshinecloud/automatic1111`, which contains models/configuration. Relocating it to a new shared tree must be an explicit, recoverable migration; runtime uninstall must not remove models by default.
3. **A1111 behavior:** Its checkpoint gate, upstream launch preparation, service state transitions, model-missing installation path, model scan assumptions, and transactional upgrade tests must continue to pass.
4. **Package lifecycle:** One package currently creates the A1111 account, and maintainer scripts are hard-coded to A1111 service config. Broad cleanup or a new dependency graph could stop or erase unrelated services/data.
5. **Trust boundaries:** Model URLs, provider metadata, filenames, archive contents, symlinks, tokens, and model-provided documentation are untrusted. New download/storage code must retain HTTPS, path containment, no-follow handling, credential redaction, and no execution of downloaded scripts.
6. **Shared-file deletion:** A model's stored bytes and references from runtimes must be separate. Removal must resolve references before deleting bytes; path mappings must not silently copy large files per runtime.
7. **Hardware claims:** CUDA wheel metadata, a CUDA tensor smoke test, a running web service, and an actual model inference are different evidence levels. CI/reporting must not conflate them or extrapolate from high-end GPUs to 4 GB devices.
8. **Upstream drift:** ComfyUI, Forge, and llama.cpp change rapidly. Pin audited commits and record verification evidence; do not assume upstream repository layout, default model paths, Python versions, or CUDA build requirements.
9. **Baseline test failures:** Existing tests are not fully green in this checkout; distinguish these before attributing later failures to model/runtime changes.

## Baseline verification

`make test` ran 156 tests and exited nonzero:

- **1 failure:** `test_read_operation_logs_lists_and_reads_latest_transcript` expected `"complete"` in the latest-log result but received only the last configured line (`tests/test_logging.py`).
- **2 errors:** `test_repository_upgrade_guard_detects_ignored_files` and `test_repository_upgrade_guard_detects_untracked_files` failed while creating their temporary Git fixture commits (`tests/test_permissions.py`).

These are pre-existing test-suite findings for this audit; no implementation/test changes were made to address them. Existing test coverage includes A1111 adapter rollback and lifecycle paths, manifest validation, permissions/symlink handling, CLI compatibility, runtime tool verification, and mocked Supervisor behavior. It does not constitute model-manager or non-A1111 runtime acceptance.

## Phase 1 execution log

1. **Repository state and layout:** Confirmed `main` matched `origin/main` and the worktree was clean before the audit; identified the tracked source, Debian packaging, scripts, tests, docs, and three existing GitHub Actions workflows.
2. **Implementation audit:** Read the CLI, manifest/runtime code, A1111 adapter, permissions, hardware checks, Supervisor integration, Debian lifecycle scripts, installer scripts, and package metadata. Confirmed no runtime/model implementation changes were made.
3. **Coverage audit:** Reviewed existing tests, CI jobs, and user/developer docs. Ran `make test`; recorded the 1 failure and 2 errors above rather than treating the baseline as passing.
4. **Report verification:** Checked the report for trailing whitespace and confirmed the only worktree change is this untracked audit report.

## Phased implementation plan

The plan is intentionally incremental. Each phase should land with focused tests and a reviewable diff; do not begin a broad migration until the preceding gate is met.

| Phase | Scope and deliverable | Exit checks |
| --- | --- | --- |
| 1. Audit and baseline (current) | This report; confirm architecture, compatibility constraints, and a clean, reproducible baseline. | Audit reviewed; baseline failures understood or repaired in a separately scoped change before expanding test coverage. |
| 2. Model core | Add extensible model metadata/catalog and local registry/storage APIs, with verified provenance fields, safe paths, persistent state, and model-reference semantics. Do not ship unverified production catalog entries. | Schema tests; safe storage/reference tests; no deletion of referenced files; old A1111 tests unchanged. |
| 3. Download and validation | Implement shared downloader/task state, progress/cancel/resume/retry, integrity validation, and separate HF/CivitAI providers with credential-safe logs. | Local HTTP fixture tests for redirects, Range/resume, bad digest, interrupted transfer, authorization errors, cancellation, and cleanup; no production-sized downloads. |
| 4. A1111 compatibility migration | Route the existing preset command through Model Manager while preserving its exact CLI signature, output expectations where practical, A1111 path visibility, and service behavior. Add scanner/type support incrementally. | Legacy command regression tests; shared-store mapping; A1111 install/start/stop/status/health and uninstall-preserves-data tests. |
| 5. Runtime contract and ComfyUI | Extend runtime registration/capabilities without forcing Python assumptions on all adapters; add isolated ComfyUI install/config/lifecycle/health implementation and model path mapping. | CPU install/start/stop/API health test in an appropriate integration environment; model directory mapping and rollback checks. |
| 6. Forge | Audit Forge's current pinned repository, dependency and launch requirements separately; implement a dedicated environment/configuration and shared model paths without importing A1111 assumptions. | Independent CPU lifecycle/health integration; tests confirm Forge settings do not mutate A1111 environment or configuration. |
| 7. llama.cpp | Add native build/binary lifecycle, CPU inference/server/API checks, GGUF registry and shard validation, and configurable CUDA build/offload settings. | CPU inference using a small legally distributable fixture/model; binary/server/API tests; CUDA build checks kept distinct from actual GPU execution. |
| 8. Shared storage and Debian integration | Migrate existing A1111 model data safely, set runtime directory ownership, configure runtime-specific path mappings, preserve data on uninstall, and make Debian hooks runtime-aware. Keep the Platform core optional-runtime-only. | Upgrade/remove/reinstall tests with existing A1111 data; package dependency and clean Debian install/uninstall tests; no service-account root execution. |
| 9. CI and hardware acceptance | Add CPU model/runtime feature tests and optional self-hosted GPU tests with truthful labels; document GPU availability and GTX 1050 Ti limits. | CPU functional evidence; GPU test only reported as passed with real hardware/job evidence; no duplicated large model downloads. |
| 10. Docs and release | Update CLI/model/runtime/security/troubleshooting docs, build artifacts, and publish only from a commit whose applicable CPU and real-GPU acceptance results are recorded. | Debian package/release artifacts match tested commit; catalog provenance, licenses, and verification status are explicit. |

**Recommended immediate next work after approval:** resolve or explicitly quarantine the three baseline test failures, then implement the model core as a separate, testable module before changing A1111 or adding runtime adapters. This reduces the risk of combining storage migration, provider download, and service lifecycle changes in one unreviewable step.
