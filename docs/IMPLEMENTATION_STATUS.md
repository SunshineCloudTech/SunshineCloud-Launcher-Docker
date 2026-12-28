# SunshineCloud AI Platform — Implementation Status

**Status date:** 2026-12-27  
**Product:** SunshineCloud AI Platform — Linux AI Application & Runtime Management Platform  
**Current stage:** P2.5 Forge adapter implementation and exact-head acceptance.  
**Active PR:** [#37](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/pull/37) — Draft/Open, not merged.  
**Authority:** Live GitHub Issues, PR head and Actions supersede this dated status snapshot.

## 1. Executive status

V1.0 is **not complete**. P2.5 remains unaccepted; P2.6 and P2.7 have not started. PR #37 must not be merged without explicit user authorization.

The current branch contains:
- independent A1111, Forge and ComfyUI adapter implementations;
- standalone Micromamba with intentionally empty Base and named application environments;
- native Micromamba uv integration and documented uv environment/config handling;
- complete PyTorch candidate family torch 2.11.0 / torchvision 0.26.0 / torchaudio 2.11.0 across CPU/cu126/cu128/cu130 in all three manifests;
- 12 application/backend deployment combinations;
- manifest-driven model preload for all three adapters, using a root-owned shared store, SHA-256 verification, reference registry and application-native symlinks; the standalone `download-model` command is removed;
- A1111 legacy source-path detection that validates the Git worktree, HEAD and official origin before reusing the old path in place; conflicts fail safely;
- explicit per-backend Python ABI, NVIDIA driver floor/recommended driver, minimum compute capability and all-visible-GPUs policy, with runtime SOABI validation;
- root AGENTS.md and updated architecture/acceptance documentation.

The family pins remain unverified until exact-head CI passes. A prior physical A1111 test with torch 2.7.1+cu126 on GTX 1050 Ti does not validate the new 2.11.0 candidate.

## 2. Stage status

| Stage | Status | Evidence / remaining work |
|---|---|---|
| P2.1 Architecture and delivery plan | Complete | PR #13 and approved architecture/roadmap. |
| P2.2 Shared lifecycle foundation | Complete | PR #14; broader three-app integration remains P2.6. |
| P2.3 Python runtime/dependency primitives | Baseline complete; empty-Base/native-uv correction in PR #37 | PR #32 baseline accepted. PR #37 removes Base Python/pip installation, keeps Base empty, and uses native Micromamba uv for named app environments (#108/#114); exact-head acceptance pending. |
| P2.4 ComfyUI adapter | Complete | PR #33 merged; its exact-head package/installer/deployment evidence remains historical and valid for that accepted head. |
| P2.5 Forge adapter | In progress / not accepted | PR #37 remains Draft/Open. See current live PR head and run statuses. |
| P2.6 Cross-application integration | Not started | Issues #47–#51; requires P2.5 acceptance. |
| P2.7 V1.0 release gate | Not started | Issues #52–#55 plus F04/F05/F07 blockers #109–#111. |

## 3. Current P2.5 implementation and CI

### Implemented on PR #37

- Forge remains an independent adapter; Core has no Forge-specific implementation branch.
- Micromamba root prefix: /opt/sunshinecloud. Base is intentionally empty; named environments /opt/sunshinecloud/envs/automatic1111, /forge, and /comfyui contain each app's Python/pip.
- Each application has a dedicated non-login service identity, home, environment, data, lock and lifecycle state.
- Micromamba Base is intentionally empty: initialization provisions only the standalone Micromamba/uv binaries, writes root-prefix configuration, and verifies Micromamba info; it does not install Python or pip into Base. Existing legacy Base Python is detected and preserved without use (#114). Python exists only in named app environments.
- Native Micromamba `use_uv` is selected in the managed `.condarc` and explicitly with `--use-uv`. YAML pip entries contain requirements only; manifest-declared package build constraints use the documented `UV_BUILD_CONSTRAINT`, package-scoped no-deps uses `UV_CONFIG_FILE` with `[pip] no-deps = true`. Upstream requirements files now reject CLI options instead of forwarding them as package names. Exact-head deployment acceptance is still required.
- PyTorch index priority is UV_INDEX (official PyTorch primary) and UV_DEFAULT_INDEX=https://pypi.org/simple (official PyPI fallback).
- Manifest parser requires non-null torchaudio; runtime installs torch/torchvision/torchaudio; all three adapters validate the complete family.
- A1111, Forge and ComfyUI manifests declare CPU, CUDA 12.6, CUDA 12.8 and CUDA 13.0.
- Deployment workflow has one unique job per application plus an optional physical-GPU job; all 12 app/backend combinations are present.
- CUDA 13.0 installation reported `torch.version.cuda == "13.0"`; the failed deployment comparison incorrectly expected `None`. The expected mapping is now CPU=None, cu126="12.6", cu128="12.8", cu130="13.0", with explicit regression coverage. This was not a Micromamba HOME/config-directory failure.
- Root AGENTS.md requires official documentation before third-party integration, exact-head CI evidence, Issue/PR traceability and explicit merge authorization.

### Last code-validation head and runs

The current code head is `9c2d705d4082431738fa77a5a95eccac900a7a81`. Fresh exact-head runs are pending:
- Debian Package `52062636671`
- Installer validation `52062636738`
- PyTorch family/ABI/compiled architecture `52062636784`
- 12-job Deployment Integration `52062636667`

The latest test correction accounts for the CI-only safetensors fixture: the deployment workflow intentionally replaces the manifest SHA with the fixture's digest, so the manifest unit test validates the 64-character SHA-256 contract instead of hard-coding the production checkpoint digest. The previous cu128 wheel inspection found SM 7.5 minimum; all manifests, host checks, adapter tests and CI expectations now use Turing SM 7.5 for cu128 and cu130. All four current runs are pending/in progress and are not acceptance evidence until every job completes and logs are reviewed. Physical GPU validation remains hardware-dependent and cannot be claimed from hosted runners.

### Remaining P2.5 blockers

- #40–#46: Forge lifecycle, data/config_states, dependency integrity, adversarial rollback and final gate.
- #84–#92: adversarial and public CLI/record acceptance.
- #94: workflow zero-job defect was repaired structurally; fresh exact-head 12-job matrix must pass.
- #97–#103 and #108: CUDA/backend family, Micromamba/uv, installer and exact-head integration.
- #108: exact-head Micromamba native uv option transport and CUDA backend expected-metadata chain.
- #114: Micromamba Base remains empty; Python is installed only in named application environments.
- #109: manifest-driven Python ABI, NVIDIA minor-compatibility floor vs recommended Toolkit driver, compute-capability and all-visible-GPUs policy; exact-head CI pending.
- #112: install-time verified model preload for all adapters, shared store/reference lifecycle, and removal of standalone model command.
- #113: A1111 legacy source-path detection and conflict safety.

Do not close P2.5 or merge PR #37 until all child criteria and current exact-head workflows pass.

## 4. Functional module status F01–F09

| Module | Status | Evidence / gap |
|---|---|---|
| F01 Platform Core | Partial/implemented baseline | Shared CLI, registry, operation contracts, locks, permissions and errors exist; full cross-app integration remains. |
| F02 AI Application Management | Partial | A1111 and ComfyUI accepted; Forge remains unmerged in PR #37; P2.6 lifecycle interactions remain. |
| F03 Python and Runtime Management | Partial implementation in PR #37 | Base remains empty; Python is created only in named app environments. Native uv integration, exact ABI checks, complete four-backend family and exact-head acceptance remain. |
| F04 Model Management | Partial bootstrap slice; full subsystem incomplete | PR #37 adds manifest-driven verified install-time preload, shared read-only store, registry references, and native app path mapping (#112). Provider/catalog/task lifecycle, scanning/registration, broader format compatibility, reference-aware safe deletion and generic model lifecycle remain in #110. |
| F05 Hardware Management | Partial implementation in PR #37 | Hardware detection and manifest-driven ABI/driver/compute policy are implemented; actual SOABI is checked before PyTorch install; all-visible-GPUs policy and no-GPU deferred start are tested. Exact-head CI and physical hardware validation remain. |
| F06 Service Management | Partial | Supervisor-backed service lifecycle exists; three-app concurrency/integration is P2.6. |
| F07 User Data Management | Partial | Per-app data separation and preservation controls exist; generic backup/restore/retention/migration/explicit purge is tracked in #111. |
| F08 Logs and Diagnostics | Partial | Structured logs/redaction exist; complete cross-app diagnostics and release acceptance remain. |
| F09 Software Delivery and Updates | Partial | Debian packaging/installer workflows exist; exact-head supported OS, upgrade/recovery, release assets and sign-off remain. |

## 5. PyTorch/CUDA evidence policy

Required software backends for each adapter:
- CPU
- CUDA 12.6 (cu126)
- CUDA 12.8 (cu128)
- CUDA 13.0 (cu130)

Current official wheel-family candidate:
- torch 2.11.0
- torchvision 0.26.0
- torchaudio 2.11.0

Evidence levels:
1. Hardware discovery.
2. Driver/CUDA software stack and wheel metadata/import validation.
3. CUDA tensor operations and synchronization on physical NVIDIA hardware.
4. Real application/model inference on physical hardware.

Hosted CI can establish wheel availability, Python ABI, import, CUDA build metadata and compiled architecture flags. It cannot establish levels 3 or 4. PyTorch 2.11: cu126 includes Maxwell/Pascal/Volta (minimum SM 5.0); cu128 wheel flags start at Turing (SM 7.5); Pascal/Volta are absent; cu130 requires Turing (SM 7.5+) or newer. Headless CI reads compile-time CUDA flags only for CUDA wheels; CPU wheels skip that CUDA-only symbol. Driver floors/recommended drivers and all-visible-GPUs policy are declared in each adapter manifest and consumed by hardware preflight.

## 6. V1.0 functional blockers outside P2.5

- #110 — F04 Model Management: provider/catalog abstraction, download task lifecycle, scan/register, broader formats, compatibility and reference-aware safe deletion. The initial all-adapter install-time preload slice is tracked separately in #112. No standalone model-download CLI in the target interface.
- #111 — F07 User Data Management: backup/restore, retention, migration, explicit purge, cross-app references, staged restore and rollback.
- #109 — F05 backend hardware metadata and host preflight.

These are mandatory V1.0 release blockers, not optional post-release work. Issues #52–#55 were updated to include them.

## 7. Next actions

1. Check live PR #37 head and complete logs for code-head runs 52053718061/52053717997/52053718046/52053717983 and latest docs-head runs 52053814146/52053814153/52053814096; resolve every failure.
2. Re-run all required workflows on the new exact head after fixes; never reuse stale-head results.
3. Confirm #109 manifest ABI/driver/compute policy and actual interpreter/wheel architecture checks on the exact head.
4. Finish #40–#46 and #84–#114 with scoped evidence, including model preload #112, A1111 path compatibility #113 and empty Base #114.
5. Only after P2.5 acceptance, start P2.6 Issues #47–#51.
6. Complete P2.7 Issues #52–#55, including #110 F04 and #111 F07, before V1.0 release sign-off.
7. Keep PR #37 Draft/Open unless the user explicitly authorizes merge.

## 8. Durable engineering and handoff rules

Read repository-root AGENTS.md, Issue #34, Issue #35, relevant child Issues, live PR head/reviews/comments and latest exact-head Actions at the start of every new session. Official vendor documentation is required before third-party integration work. GitHub Issues/PRs/commits/Actions are the durable project record; chat history is not authoritative.


## 2026-12-27 A1111 reconfigure and Micromamba cache correction submitted

- AUTOMATIC1111 reconfiguration now derives the backend-specific Supervisor manifest and computes the expected config using the pre-upgrade running/stopped state. The generated Supervisor config receives the same `autostart` value, preventing dpkg postinst from starting a service that was stopped before upgrade.
- Debian postinst provisions an owner-only package cache for each service account under `/var/cache/sunshinecloud/<account>/pkgs` and configures it in that account's Micromamba `.condarc` `pkgs_dirs`. The shared `/opt/sunshinecloud` root prefix and named environments remain unchanged; application users no longer need write access to the root-owned shared cache or lockfile.
- Regression tests cover backend-specific A1111 Supervisor commands, stopped-state autostart preservation, per-account package-cache provisioning, and the uninstall operation's installed-backend audit field.
- This correction has not yet been validated by exact-head Actions. All workflows must be reviewed on the new head before acceptance. Physical GPU tensor and model-inference validation remain hardware-dependent.

- Additional safety guard: if an application recorded as running uses CUDA but no compatible NVIDIA device/driver is currently visible, package reconfiguration now writes an autostart-disabled Supervisor configuration and leaves the service stopped instead of provoking a restart loop. A regression test covers the no-GPU upgrade path.

## 2026-12-28 P2.5 Forge lifecycle and rollback acceptance evidence

This section supersedes the earlier pending-validation notes above for the code-bearing PR #37 head c7e80a59120113bd018dd4361932f6b088c1e433.

### Exact-head GitHub Actions

All four required workflows completed successfully on that code head:

| Workflow | Run | Result |
|---|---:|---|
| Debian package | 52308949728 | Success — Debian 12 and 13 |
| Installer validation | 52308949604 | Success — Debian 12/13 and Ubuntu 24.04/26.04 |
| PyTorch complete-family ABI | 52308949568 | Success — CPU/cu126/cu128/cu130, Python 3.10/3.13, and all three application import smoke jobs |
| Application deployment integration | 52308949561 | Success — all 12 application/backend combinations |

The Debian 12 and Debian 13 package jobs each ran **350 unit tests, OK (skipped=1)**. The single skip is the existing environment-dependent test; it is not a failure.

### P2.5 acceptance evidence

- **#40 — Forge lifecycle and readiness:** the Ubuntu 24.04 CPU deployment job 161774363609 installed Forge, checked its service identity and HTTP readiness, exercised start/status/logs/restart, performed an in-place upgrade forge while running, reconfigured while running, stopped the service, and uninstalled it. The test verified that persistent user data and config_states survive the upgrade and default uninstall. The Forge CUDA 12.6/12.8/13.0 software-only jobs also passed their no-GPU deferred-start checks.
- **#41 — data ownership and filesystem safety:** the deployment verifies the root-owned root:micromamba source tree, confirms the forge account cannot write the source or launch.py, and confirms it can write its managed config_states. Tests cover symlinked config-state and data roots, path boundaries, persistent-data preservation, and explicit-purge boundaries.
- **#42 — runtime dependency integrity:** the deployment checks the exact joblib==1.4.2 import version and the same pin in the durable installation dependency inventory. The Forge import smoke validates the upstream soft-inpainting module and its expected callable.
- **#45 — adversarial tests and rollback:** 18 Forge-specific regression/failure-injection tests were added across clone failure, remote/commit verification, symlink boundaries, PyTorch metadata mismatch, dependency installation failure, install-record write failure, start/restart readiness failure, Supervisor stop/snapshot failures, uninstall preparation/removal/record failures, and purge safety. Failed start/restart now disables autostart and records stopped only when process stop is confirmed; otherwise it records unhealthy. Uninstall snapshots Supervisor configuration before stopping the service, restores configuration and prior service state when possible, retains the trusted record until managed removal succeeds, and reports partial cleanup instead of claiming success.

- Final source-transaction hardening: persistent config_states is moved to a hidden recovery copy before the install transaction commits and restored atomically on failure. Post-commit cleanup failures retain a recovery copy and emit a warning instead of falsely rolling back the installation record while leaving the new source in place. Three new tests inject source-backup cleanup failure, persistent config_states cleanup failure, and install-transaction failure during persistent-state migration.

- **#46 — final P2.5 gate:** the exact-head package, installer, PyTorch ABI, and 12-combination deployment workflows all passed. The release gate does not claim physical GPU execution.

### Explicit validation boundary and remaining V1.0 work

The hosted-runner real-GPU tensor/inference job 161774366836 was **skipped** because no physical NVIDIA GPU was available. CUDA wheel metadata, Python ABI, compiled architecture flags, software installation, and no-GPU deferred start passed; real CUDA tensor execution and model inference remain to be validated on physical NVIDIA hardware.

F04 Model Management (#110) and F07 User Data Management (#111) remain separate V1.0 release blockers outside the P2.5 Forge adapter acceptance scope.
