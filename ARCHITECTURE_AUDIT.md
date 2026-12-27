# SunshineCloud Platform Architecture Audit

**Audit phase:** Phase 1 — repository and implementation audit
**Scope:** Current tracked source, packaging, installer, tests, CI workflows, and user/developer documentation.
**Worktree at audit start:** `main` at `origin/main`, clean.
**Change boundary:** This phase records findings and a staged implementation plan only. No runtime architecture or application code was changed.

## Executive summary

The repository is a compact, manifest-driven Linux platform whose implemented application lifecycle currently supports **AUTOMATIC1111 only**. It already has substantial reusable infrastructure: a generic adapter interface, strict per-application manifests, isolated Python environment creation, transactional install/upgrade rollback, non-root Supervisor services, persistent-data migration and symlink protections, scoped Git trust, package-bundled checksum-pinned framework tools, and detailed deployment diagnostics.

The earlier baseline exposed one administrator-only `download-model automatic1111 meinamix-v11` command and placed the checkpoint directly in A1111's data directory. That command is now removed by the current PR work; Issue #112 integrates a manifest-declared, SHA-256-verified preload into install/first-time launch for A1111, Forge and ComfyUI. The current implementation adds a shared read-only model store and reference registry for the initial MeinaMix V11 preset. This is only the bootstrap slice of F04: a general provider/catalog abstraction, resumable task state, model scanner/registration, compatibility database, richer reference management and safe model lifecycle/deletion APIs remain tracked by #110. ComfyUI and Forge now have independent manifests/adapters; llama.cpp remains outside V1.0. Preserve the legacy A1111 source path in place without silently moving or deleting it.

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
- Do not preserve `download-model` as a legacy shim. The approved product decision is to remove the standalone command and integrate verified model preload into install/first-time launch for all three adapters; see Issue #112. The broader F04 provider/catalog/task subsystem remains tracked by #110.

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

## Verification and acceptance evidence

### Test environment

| Field | Observed value |
| --- | --- |
| OS | Ubuntu 24.04.5 LTS (Noble), `VERSION_ID=24.04` |
| Python / pip | Python 3.12.3 / pip 24.0 |
| Project test dependencies | `pyproject.toml` declares no project dependencies; tests use `PYTHONPATH=src` and the standard library. |
| Installed Python packages observed during acceptance | `dbus-python==1.3.2`, `psutil==5.9.8`, `PyGObject==3.48.2`, `setuptools==68.1.2`, `websockets==10.4`, `wheel==0.42.0` |
| Test command | `make test` (`PYTHONPATH=src python3 -m unittest discover -s tests -v`) |
| Base commit | `cf9c76c758040e6bcdce12a82312ba19387667d4` |
| PR Head commit exercised by Actions #279 | `1026fd6ba604f2aaead2dca0e7853e5119f6fd47` |

The OS/interpreter/package inventory above was collected during this acceptance session, not emitted by the earlier test invocation itself. No dependency installation or environment changes were made between the earlier invocation and this inventory.

### Test baseline comparison

The exact Base commit was tested in a separate, clean worktree:

- Base: `cf9c76c758040e6bcdce12a82312ba19387667d4`
- Worktree: `/tmp/sunshinecloud-base-test`
- `git status --short --branch`: clean before and after the test.
- Command: `make test`
- Result: **156 tests; 153 passed, 1 failed, 2 errors; exit code 2.**

The three failing test cases were investigated without modifying repository code or tests:

| Test | Observed cause | Assessment |
| --- | --- | --- |
| `test_read_operation_logs_lists_and_reads_latest_transcript` | The test creates two operation-log files in quick succession. Their `mtime_ns` values can be identical, so ordering by modification time does not guarantee that the second-created transcript is selected. The agent reports 20 consecutive no-delay reproductions selecting the wrong transcript. | A reproducible test/ordering issue on the Base source. It is not evidence of a production runtime regression by itself; the selection logic and test's assumptions need a separately scoped fix. |
| `test_repository_upgrade_guard_detects_ignored_files` | The fixture's temporary `git commit -qm initial` exited 128. Read-only diagnosis found environment-injected mandatory GPG signing; the signing proxy rejected the commit because the temporary commit message lacked a required `Co-authored-by` trailer. | Environment/configuration interference in the test runner, not evidence that the repository's upgrade guard is defective. |
| `test_repository_upgrade_guard_detects_untracked_files` | Same temporary Git commit setup and same forced-signing failure. | Same environment/configuration issue. |

The two Git fixture errors must not be labeled repository defects: they occur before the assertions under test, during temporary repository setup, and the reported stderr identifies the externally injected signing requirement. Conversely, the logging failure does reproduce against the clean Base source and remains a real baseline test issue until its ordering assumption is corrected.

The PR Head differs from Base only by the addition of `ARCHITECTURE_AUDIT.md`; no runtime source, test, or workflow files changed. More importantly, the exact PR Head was exercised by GitHub Actions run [#279](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/actions/runs/51736692993): the Debian 12 and Debian 13 jobs each ran all **156 tests successfully**. This is a successful Head CI result, not a claim that the Base test suite is entirely green.

| Test item | Base commit (clean worktree) | PR Head (Actions #279) |
| --- | --- | --- |
| Tests | 156 | 156 |
| Passed | 153 | 156 |
| Failed | 1 | 0 |
| Errors | 2 | 0 |
| Exit status | 2 | 0 |
| Environment | Ubuntu 24.04.5 LTS, Python 3.12.3 (agent-recorded) | Debian 12 and Debian 13 CI jobs |

The Head result does not prove the Base failures were introduced by this documentation-only PR. The two Git fixture errors are attributable to the Base test environment's forced signing configuration; the logging test failure remains a Base test issue and is not present in the Head CI execution.

### GitHub Actions verification

The earlier `action_required` runs documented in the first audit pass are superseded by the successful run below. Repository Actions permissions were subsequently opened by the repository owner, and the workflow executed normally.

| Field | Observed result |
| --- | --- |
| Workflow | `SunshineCloud Platform Debian package` (`.github/workflows/debian-package.yml`; workflow ID `464905766`) |
| Run | [Run 51736692993](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/actions/runs/51736692993), run number 279 |
| Event / Head | `pull_request`; `docs/phase-1-architecture-audit` at `1026fd6ba604f2aaead2dca0e7853e5119f6fd47` |
| Overall result | `completed`, conclusion `success` |
| Debian 12 job | Completed successfully; all 156 unit tests passed; Debian package built and installed; runtime-tool verification passed. |
| Debian 13 job | Completed successfully; all 156 unit tests passed; Debian package built and installed; runtime-tool verification passed. |
| Release job | Skipped, as expected for a `pull_request` event. |
| GPU inference | Not run; these hosted Debian package jobs do not provide evidence of physical-GPU inference. |

Both job logs explicitly report `Ran 156 tests` followed by `OK`. Both build `sunshinecloud-platform_0.1.8-4_amd64.deb`; both complete the current-checkout package installation/runtime-tool verification step successfully. This validates the PR Head's unit tests and Debian package build/install path on Debian 12 and 13. It does not validate model download, application image generation, or real GPU inference.

### Known issues and status

- **Base test baseline:** one reproducible logging-test failure remains on the clean Base commit. Its reported cause is an `mtime_ns` tie between rapidly created log files, making the test's "latest" assumption nondeterministic.
- **Base test environment:** two permission-test errors occur during temporary Git fixture commits because the runner injects mandatory GPG signing and the signing proxy rejects the fixture commit message. These are environment-induced setup errors, not confirmed repository defects.
- **PR Head tests:** all 156 tests passed on both Debian 12 and Debian 13 in Actions run #279.
- **PR-introduced runtime regression:** none indicated; the PR changes only this audit document.
- **Unverified:** real physical-GPU inference and all planned future model-manager/non-A1111 runtime functionality. These are outside this documentation-only Phase 1 change.
- **Current acceptance status: `READY_FOR_REVIEW`.** Phase 1 audit findings and the Base/Head test evidence are now recorded, and the PR Head CI is green. This status means the PR is ready for human review only; it is not approval to merge and does not authorize Phase 2 implementation.

### Complete preliminary test transcript

The following is the complete saved command output (352 lines, 39,228 bytes; excluding the outer progress-marker line) of the earlier `make test` invocation. It is labeled preliminary because it came from the non-clean primary checkout described above; it is not a clean Base/Head comparison.

<details>
<summary>Show full make test output</summary>

```text
PYTHONPATH=src python3 -m unittest discover -s tests -v
test_application_source_reports_unavailable_pinned_commit_and_preserves_old_source (test_adapter.AdapterLifecycleTest.test_application_source_reports_unavailable_pinned_commit_and_preserves_old_source) ... ok
test_backend_pytorch_installs_before_requirements_can_pull_transitive_torch (test_adapter.AdapterLifecycleTest.test_backend_pytorch_installs_before_requirements_can_pull_transitive_torch) ... ok
test_clip_build_failure_rolls_back_staging_without_success_record_or_data_loss (test_adapter.AdapterLifecycleTest.test_clip_build_failure_rolls_back_staging_without_success_record_or_data_loss) ... ok
test_cuda_environment_validation_does_not_require_a_visible_gpu (test_adapter.AdapterLifecycleTest.test_cuda_environment_validation_does_not_require_a_visible_gpu) ... ok
test_dependency_install_failure_rolls_back_install_before_service_setup (test_adapter.AdapterLifecycleTest.test_dependency_install_failure_rolls_back_install_before_service_setup) ... ok
test_dirty_checker_allows_only_explicitly_managed_paths (test_adapter.AdapterLifecycleTest.test_dirty_checker_allows_only_explicitly_managed_paths) ... ok
test_environment_switch_failure_does_not_leave_service_configuration (test_adapter.AdapterLifecycleTest.test_environment_switch_failure_does_not_leave_service_configuration) ... ok
test_failed_health_check_rolls_back_application_and_supervisor (test_adapter.AdapterLifecycleTest.test_failed_health_check_rolls_back_application_and_supervisor) ... ok
test_failed_install_does_not_replace_previous_success_record (test_adapter.AdapterLifecycleTest.test_failed_install_does_not_replace_previous_success_record) ... ok
test_failed_source_staging_rolls_back_without_creating_services (test_adapter.AdapterLifecycleTest.test_failed_source_staging_rolls_back_without_creating_services) ... ok
test_git_safe_directory_is_added_for_service_user (test_adapter.AdapterLifecycleTest.test_git_safe_directory_is_added_for_service_user) ... ok
test_git_safe_directory_is_idempotent_and_preserves_other_entries (test_adapter.AdapterLifecycleTest.test_git_safe_directory_is_idempotent_and_preserves_other_entries) ... ok
test_git_safe_directory_rejects_symlinked_gitconfig (test_adapter.AdapterLifecycleTest.test_git_safe_directory_rejects_symlinked_gitconfig) ... ok
test_install_record_without_environment_is_reported_incomplete (test_adapter.AdapterLifecycleTest.test_install_record_without_environment_is_reported_incomplete) ... ok
test_install_running_application_is_idempotent_without_source_replacement (test_adapter.AdapterLifecycleTest.test_install_running_application_is_idempotent_without_source_replacement) ... ok
test_install_running_application_requires_upgrade_before_replacement (test_adapter.AdapterLifecycleTest.test_install_running_application_requires_upgrade_before_replacement) ... ok
test_install_without_checkpoint_succeeds_and_leaves_service_stopped (test_adapter.AdapterLifecycleTest.test_install_without_checkpoint_succeeds_and_leaves_service_stopped) ... ok
test_managed_torch_patch_is_recognized_only_when_exactly_based_on_git_head (test_adapter.AdapterLifecycleTest.test_managed_torch_patch_is_recognized_only_when_exactly_based_on_git_head) ... ok
test_manifest_launch_repository_must_match_installed_dependency_pin (test_adapter.AdapterLifecycleTest.test_manifest_launch_repository_must_match_installed_dependency_pin) ... ok
test_missing_dependency_commit_fails_with_dependency_context_and_cleans_staging (test_adapter.AdapterLifecycleTest.test_missing_dependency_commit_fails_with_dependency_context_and_cleans_staging) ... ok
test_package_reconfigure_does_not_touch_uninstalled_application (test_adapter.AdapterLifecycleTest.test_package_reconfigure_does_not_touch_uninstalled_application) ... ok
test_package_reconfigure_preserves_environment_data_and_stopped_state (test_adapter.AdapterLifecycleTest.test_package_reconfigure_preserves_environment_data_and_stopped_state) ... ok
test_package_reconfigure_restarts_running_service_to_apply_manifest (test_adapter.AdapterLifecycleTest.test_package_reconfigure_restarts_running_service_to_apply_manifest) ... ok
test_pascal_cuda_environment_validation_checks_wheel_architecture_without_gpu (test_adapter.AdapterLifecycleTest.test_pascal_cuda_environment_validation_checks_wheel_architecture_without_gpu) ... ok
test_pinned_dependency_clone_failure_names_repository_url_commit_and_cleans_staging (test_adapter.AdapterLifecycleTest.test_pinned_dependency_clone_failure_names_repository_url_commit_and_cleans_staging) ... ok
test_restart_of_running_application_uses_supervisor_restart (test_adapter.AdapterLifecycleTest.test_restart_of_running_application_uses_supervisor_restart) ... ok
test_restart_of_stopped_application_uses_start_transition (test_adapter.AdapterLifecycleTest.test_restart_of_stopped_application_uses_start_transition) ... ok
test_retry_keeps_existing_pinned_dependency_directory (test_adapter.AdapterLifecycleTest.test_retry_keeps_existing_pinned_dependency_directory) ... ok
test_running_upgrade_failure_restarts_the_previous_service (test_adapter.AdapterLifecycleTest.test_running_upgrade_failure_restarts_the_previous_service) ... ok
test_source_switch_failure_restores_previous_checkout (test_adapter.AdapterLifecycleTest.test_source_switch_failure_restores_previous_checkout) ... ok
test_start_accepts_installed_application_in_stopped_state (test_adapter.AdapterLifecycleTest.test_start_accepts_installed_application_in_stopped_state) ... ok
test_start_requires_a_user_provided_checkpoint (test_adapter.AdapterLifecycleTest.test_start_requires_a_user_provided_checkpoint) ... ok
test_status_reports_missing_checkpoint_without_marking_install_incomplete (test_adapter.AdapterLifecycleTest.test_status_reports_missing_checkpoint_without_marking_install_incomplete) ... ok
test_supervisor_activation_failure_restores_service_and_application_files (test_adapter.AdapterLifecycleTest.test_supervisor_activation_failure_restores_service_and_application_files) ... ok
test_supervisor_rollback_error_names_component_and_reason (test_adapter.AdapterLifecycleTest.test_supervisor_rollback_error_names_component_and_reason) ... ok
test_torch_load_compatibility_patch_is_idempotent (test_adapter.AdapterLifecycleTest.test_torch_load_compatibility_patch_is_idempotent) ... ok
test_torch_load_compatibility_patch_refuses_unknown_upstream_source (test_adapter.AdapterLifecycleTest.test_torch_load_compatibility_patch_refuses_unknown_upstream_source) ... ok
test_uninstall_preserves_models_outputs_and_user_configuration (test_adapter.AdapterLifecycleTest.test_uninstall_preserves_models_outputs_and_user_configuration) ... ok
test_uninstall_requires_administrator_before_removing_managed_files (test_adapter.AdapterLifecycleTest.test_uninstall_requires_administrator_before_removing_managed_files) ... ok
test_upgrade_uses_transactional_install_path (test_adapter.AdapterLifecycleTest.test_upgrade_uses_transactional_install_path) ... ok
test_admin_entry_accepts_reconfigure_subcommand (test_cli.CliTest.test_admin_entry_accepts_reconfigure_subcommand) ... ok
test_doctor_accepts_installed_application_without_model (test_cli.CliTest.test_doctor_accepts_installed_application_without_model) ... ok
test_doctor_returns_nonzero_for_unhealthy_application (test_cli.CliTest.test_doctor_returns_nonzero_for_unhealthy_application) ... ok
test_doctor_skips_cuda_kernel_execution_without_visible_gpu (test_cli.CliTest.test_doctor_skips_cuda_kernel_execution_without_visible_gpu) ... ok
test_download_model_command_is_registered (test_cli.CliTest.test_download_model_command_is_registered) ... ok
test_internal_runner_accepts_manifest_command_without_second_file_argument (test_cli.CliTest.test_internal_runner_accepts_manifest_command_without_second_file_argument) ... exec sentinel
ok
test_launch_completes_installation_without_starting_when_checkpoint_missing (test_cli.CliTest.test_launch_completes_installation_without_starting_when_checkpoint_missing) ... Deployment log: /tmp/operation.log
ok
test_list_outputs_manifest (test_cli.CliTest.test_list_outputs_manifest) ... ok
test_python_package_version_matches_cli_version (test_cli.CliTest.test_python_package_version_matches_cli_version) ... ok
test_reconfigure_command_requires_admin_and_calls_adapter (test_cli.CliTest.test_reconfigure_command_requires_admin_and_calls_adapter) ... Reconfiguration log: /tmp/operation.log
ok
test_unknown_application_returns_error (test_cli.CliTest.test_unknown_application_returns_error) ... ok
test_package_install_manifest_and_sudoers_targets_are_scoped (test_debian_scripts.DebianMaintainerScriptTest.test_package_install_manifest_and_sudoers_targets_are_scoped) ... ok
test_package_upgrade_does_not_stop_or_remove_running_application (test_debian_scripts.DebianMaintainerScriptTest.test_package_upgrade_does_not_stop_or_remove_running_application) ... ok
test_postinst_is_valid_shell (test_debian_scripts.DebianMaintainerScriptTest.test_postinst_is_valid_shell) ... ok
test_postinst_reconfigures_existing_application_after_install_or_upgrade (test_debian_scripts.DebianMaintainerScriptTest.test_postinst_reconfigures_existing_application_after_install_or_upgrade) ... ok
test_purge_removes_only_framework_owned_configuration_and_credentials (test_debian_scripts.DebianMaintainerScriptTest.test_purge_removes_only_framework_owned_configuration_and_credentials) ... ok
test_remove_does_not_apply_unrelated_supervisor_changes (test_debian_scripts.DebianMaintainerScriptTest.test_remove_does_not_apply_unrelated_supervisor_changes) ... ok
test_remove_stops_only_its_supervisor_program_and_preserves_user_data (test_debian_scripts.DebianMaintainerScriptTest.test_remove_stops_only_its_supervisor_program_and_preserves_user_data) ... ok
test_cpu_selection_does_not_require_nvidia_tools (test_hardware.HardwareTest.test_cpu_selection_does_not_require_nvidia_tools) ... ok
test_cuda_runtime_status_converts_missing_interpreter_to_diagnostic (test_hardware.HardwareTest.test_cuda_runtime_status_converts_missing_interpreter_to_diagnostic) ... ok
test_cuda_runtime_status_converts_timeout_to_diagnostic (test_hardware.HardwareTest.test_cuda_runtime_status_converts_timeout_to_diagnostic) ... ok
test_cuda_runtime_status_preserves_unavailable_diagnostic (test_hardware.HardwareTest.test_cuda_runtime_status_preserves_unavailable_diagnostic) ... ok
test_cuda_runtime_status_reports_successful_tensor_smoke_test (test_hardware.HardwareTest.test_cuda_runtime_status_reports_successful_tensor_smoke_test) ... ok
test_cuda_selection_succeeds_without_host_gpu_or_driver (test_hardware.HardwareTest.test_cuda_selection_succeeds_without_host_gpu_or_driver) ... ok
test_pascal_cuda_selection_does_not_require_gpu_on_ci (test_hardware.HardwareTest.test_pascal_cuda_selection_does_not_require_gpu_on_ci) ... ok
test_unknown_backend_is_rejected (test_hardware.HardwareTest.test_unknown_backend_is_rejected) ... ok
test_application_install_is_explicit_and_uses_admin_cli (test_install_scripts.OfficialInstallerScriptsTest.test_application_install_is_explicit_and_uses_admin_cli) ... ok
test_installer_requires_supported_checkout_and_amd64 (test_install_scripts.OfficialInstallerScriptsTest.test_installer_requires_supported_checkout_and_amd64) ... ok
test_installer_upgrades_in_place_without_removing_or_purging (test_install_scripts.OfficialInstallerScriptsTest.test_installer_upgrades_in_place_without_removing_or_purging) ... ok
test_no_nvidia_driver_mutation_or_tls_bypass (test_install_scripts.OfficialInstallerScriptsTest.test_no_nvidia_driver_mutation_or_tls_bypass) ... ok
test_platform_declares_base_runtime_dependencies_without_caddy (test_install_scripts.OfficialInstallerScriptsTest.test_platform_declares_base_runtime_dependencies_without_caddy) ... ok
test_platform_wrappers_are_separate_and_pin_supported_releases (test_install_scripts.OfficialInstallerScriptsTest.test_platform_wrappers_are_separate_and_pin_supported_releases) ... ok
test_runtime_manifest_is_checked_before_install (test_install_scripts.OfficialInstallerScriptsTest.test_runtime_manifest_is_checked_before_install) ... ok
test_standard_debian_build_hook_is_used (test_install_scripts.OfficialInstallerScriptsTest.test_standard_debian_build_hook_is_used) ... ok
test_operation_log_persists_successful_operation_and_command_details (test_logging.OperationLoggingTest.test_operation_log_persists_successful_operation_and_command_details) ... 2026-12-25 05:50:33,801 INFO ===== SunshineCloud operation started =====
2026-12-25 05:50:33,802 INFO application=automatic1111 operation=install backend=cuda-12.6
2026-12-25 05:50:33,802 INFO argv=install automatic1111 --backend cuda-12.6
2026-12-25 05:50:33,802 INFO log_file=/tmp/tmprpwv5ezs/automatic1111-install-20261225T055033Z-1286-044e4215.log
2026-12-25 05:50:33,802 INFO $ uv pip install torch
2026-12-25 05:50:33,802 INFO command exit code: 0
2026-12-25 05:50:33,802 INFO operation completed successfully
2026-12-25 05:50:33,802 INFO ===== SunshineCloud operation finished =====
ok
test_operation_log_records_failure_before_propagating (test_logging.OperationLoggingTest.test_operation_log_records_failure_before_propagating) ... 2026-12-25 05:50:33,804 INFO ===== SunshineCloud operation started =====
2026-12-25 05:50:33,804 INFO application=automatic1111 operation=install backend=cpu
2026-12-25 05:50:33,804 INFO argv=install automatic1111
2026-12-25 05:50:33,804 INFO log_file=/tmp/tmpdqrhp4wz/automatic1111-install-20261225T055033Z-1286-aa313845.log
2026-12-25 05:50:33,804 ERROR operation failed
Traceback (most recent call last):
  File "/workspaces/SunshineCloud-Launcher-Docker/SunshineCloudTech/SunshineCloud-Launcher-Docker/src/sunshinecloud/logging.py", line 84, in operation_log
    yield path
  File "/workspaces/SunshineCloud-Launcher-Docker/SunshineCloudTech/SunshineCloud-Launcher-Docker/tests/test_logging.py", line 49, in test_operation_log_records_failure_before_propagating
    raise RuntimeError("simulated failure")
RuntimeError: simulated failure
2026-12-25 05:50:33,804 INFO ===== SunshineCloud operation finished =====
ok
test_read_operation_logs_lists_and_reads_latest_transcript (test_logging.OperationLoggingTest.test_read_operation_logs_lists_and_reads_latest_transcript) ... FAIL
test_redact_command_hides_passwords_and_url_credentials (test_logging.OperationLoggingTest.test_redact_command_hides_passwords_and_url_credentials) ... ok
test_runtime_run_records_command_output_and_exit_status (test_logging.OperationLoggingTest.test_runtime_run_records_command_output_and_exit_status) ... ok
test_automatic1111_manifest_is_registered_with_fixed_commit (test_manifest.ManifestTest.test_automatic1111_manifest_is_registered_with_fixed_commit) ... ok
test_external_manifest_overrides_package_manifest_for_load_and_list (test_manifest.ManifestTest.test_external_manifest_overrides_package_manifest_for_load_and_list) ... ok
test_invalid_external_manifest_fails_instead_of_falling_back (test_manifest.ManifestTest.test_invalid_external_manifest_fails_instead_of_falling_back) ... ok
test_manifest_allows_all_interface_service_binding (test_manifest.ManifestTest.test_manifest_allows_all_interface_service_binding) ... ok
test_manifest_declares_pascal_cuda_backend_and_native_libraries (test_manifest.ManifestTest.test_manifest_declares_pascal_cuda_backend_and_native_libraries) ... ok
test_manifest_list_is_deterministic (test_manifest.ManifestTest.test_manifest_list_is_deterministic) ... ok
test_manifest_listing_discovers_distinct_external_application (test_manifest.ManifestTest.test_manifest_listing_discovers_distinct_external_application) ... ok
test_manifest_rejects_arbitrary_service_bind_address (test_manifest.ManifestTest.test_manifest_rejects_arbitrary_service_bind_address) ... ok
test_manifest_rejects_duplicate_dependency_repository_names (test_manifest.ManifestTest.test_manifest_rejects_duplicate_dependency_repository_names) ... ok
test_manifest_rejects_invalid_dependency_git_url_and_commit (test_manifest.ManifestTest.test_manifest_rejects_invalid_dependency_git_url_and_commit) ... ok
test_manifest_rejects_root_service_user (test_manifest.ManifestTest.test_manifest_rejects_root_service_user) ... ok
test_manifest_rejects_undeclared_launch_placeholder (test_manifest.ManifestTest.test_manifest_rejects_undeclared_launch_placeholder) ... ok
test_manifest_rejects_unsafe_data_path (test_manifest.ManifestTest.test_manifest_rejects_unsafe_data_path) ... ok
test_manifest_requires_exact_backend_wheel_configuration (test_manifest.ManifestTest.test_manifest_requires_exact_backend_wheel_configuration) ... ok
test_manifest_requires_exact_build_dependency_constraints (test_manifest.ManifestTest.test_manifest_requires_exact_build_dependency_constraints) ... ok
test_package_manifest_loader_preserves_clip_build_constraints (test_manifest.ManifestTest.test_package_manifest_loader_preserves_clip_build_constraints) ... ok
test_admin_operations_require_root (test_permissions.PermissionTest.test_admin_operations_require_root) ... ok
test_application_access_requires_a_management_group (test_permissions.PermissionTest.test_application_access_requires_a_management_group) ... ok
test_failed_data_migration_restores_source_file_and_removes_link (test_permissions.PermissionTest.test_failed_data_migration_restores_source_file_and_removes_link) ... ok
test_failed_merge_restores_source_directory_mode (test_permissions.PermissionTest.test_failed_merge_restores_source_directory_mode) ... ok
test_identical_tracked_template_is_deduplicated_during_reinstall (test_permissions.PermissionTest.test_identical_tracked_template_is_deduplicated_during_reinstall) ... ok
test_prepare_user_data_moves_existing_files_and_is_idempotent (test_permissions.PermissionTest.test_prepare_user_data_moves_existing_files_and_is_idempotent) ... ok
test_prepare_user_data_refuses_colliding_user_data (test_permissions.PermissionTest.test_prepare_user_data_refuses_colliding_user_data) ... ok
test_prepare_user_data_rejects_nested_symlink_escape (test_permissions.PermissionTest.test_prepare_user_data_rejects_nested_symlink_escape) ... ok
test_prepare_user_data_rejects_symlink_that_escapes_data_root (test_permissions.PermissionTest.test_prepare_user_data_rejects_symlink_that_escapes_data_root) ... ok
test_repository_upgrade_guard_detects_ignored_files (test_permissions.PermissionTest.test_repository_upgrade_guard_detects_ignored_files) ... error: gpg failed to sign the data:
?[2m2026-12-25T05:50:33.862617Z?[0m ?[32m INFO?[0m initialized OS cryptography and TLS ?[3mprovider?[0m?[2m=?[0m"OpenSSL 3.0.13 30 Jan 2024"
[GNUPG:] BEGIN_SIGNING
?[2m2026-12-25T05:50:34.083097Z?[0m ?[31mERROR?[0m supervisor failed ?[3merror?[0m?[2m=?[0mcommit signing request failed with status 422: {"code":"missing_coauthor","documentation_url":"https://docs.github.com/rest","message":"commits in this environment must credit the agent as co-author. Add this line to the final paragraph of the commit message, after a blank line, and retry the same git command: Co-authored-by: copilot-swe-agent[bot] \u003c198982749+Copilot@users.noreply.github.com\u003e"}
 ?[3mexit_status?[0m?[2m=?[0m1

fatal: failed to write commit object
ERROR
test_repository_upgrade_guard_detects_untracked_files (test_permissions.PermissionTest.test_repository_upgrade_guard_detects_untracked_files) ... error: gpg failed to sign the data:
?[2m2026-12-25T05:50:34.112993Z?[0m ?[32m INFO?[0m initialized OS cryptography and TLS ?[3mprovider?[0m?[2m=?[0m"OpenSSL 3.0.13 30 Jan 2024"
[GNUPG:] BEGIN_SIGNING
?[2m2026-12-25T05:50:34.209799Z?[0m ?[31mERROR?[0m supervisor failed ?[3merror?[0m?[2m=?[0mcommit signing request failed with status 422: {"code":"missing_coauthor","documentation_url":"https://docs.github.com/rest","message":"commits in this environment must credit the agent as co-author. Add this line to the final paragraph of the commit message, after a blank line, and retry the same git command: Co-authored-by: copilot-swe-agent[bot] \u003c198982749+Copilot@users.noreply.github.com\u003e"}
 ?[3mexit_status?[0m?[2m=?[0m1

fatal: failed to write commit object
ERROR
test_secure_tree_can_be_owned_by_service_user_for_mutable_venv (test_permissions.PermissionTest.test_secure_tree_can_be_owned_by_service_user_for_mutable_venv) ... ok
test_secure_tree_removes_access_and_default_acls (test_permissions.PermissionTest.test_secure_tree_removes_access_and_default_acls) ... ok
test_secure_tree_removes_write_access_from_group_and_others (test_permissions.PermissionTest.test_secure_tree_removes_write_access_from_group_and_others) ... ok
test_secure_tree_uses_setgid_service_group_for_mutable_venv (test_permissions.PermissionTest.test_secure_tree_uses_setgid_service_group_for_mutable_venv) ... ok
test_tracked_file_conflicting_with_user_data_aborts_without_mutation (test_permissions.PermissionTest.test_tracked_file_conflicting_with_user_data_aborts_without_mutation) ... ok
test_verify_accepts_service_owned_environment_but_root_owned_source (test_permissions.PermissionTest.test_verify_accepts_service_owned_environment_but_root_owned_source) ... ok
test_verify_rejects_group_writable_production_files (test_permissions.PermissionTest.test_verify_rejects_group_writable_production_files) ... ok
test_verify_rejects_non_root_owned_production_directory (test_permissions.PermissionTest.test_verify_rejects_non_root_owned_production_directory) ... ok
test_verify_rejects_world_writable_production_directory (test_permissions.PermissionTest.test_verify_rejects_world_writable_production_directory) ... ok
test_native_package_alternatives_are_resolved_without_network_or_gpu (test_runtime.NativeSystemPackageInstallTest.test_native_package_alternatives_are_resolved_without_network_or_gpu) ... ok
test_native_package_resolution_uses_t64_alternative_when_legacy_name_is_absent (test_runtime.NativeSystemPackageInstallTest.test_native_package_resolution_uses_t64_alternative_when_legacy_name_is_absent) ... ok
test_exception_after_swap_restores_previous_environment (test_runtime.RuntimeTest.test_exception_after_swap_restores_previous_environment) ... ok
test_failed_create_keeps_existing_environment (test_runtime.RuntimeTest.test_failed_create_keeps_existing_environment) ... ok
test_failed_package_configuration_cleans_stage_and_retry_replaces_atomically (test_runtime.RuntimeTest.test_failed_package_configuration_cleans_stage_and_retry_replaces_atomically) ... ok
test_init_runtime_installs_verified_package_bundled_tools_without_downloads (test_runtime.RuntimeTest.test_init_runtime_installs_verified_package_bundled_tools_without_downloads) ... ok
test_init_runtime_preserves_known_old_tools_until_bundle_is_verified_and_replaces_them (test_runtime.RuntimeTest.test_init_runtime_preserves_known_old_tools_until_bundle_is_verified_and_replaces_them) ... ok
test_init_runtime_refuses_to_overwrite_unrecorded_existing_tool (test_runtime.RuntimeTest.test_init_runtime_refuses_to_overwrite_unrecorded_existing_tool) ... ok
test_init_runtime_rejects_corrupt_package_bundled_tool (test_runtime.RuntimeTest.test_init_runtime_rejects_corrupt_package_bundled_tool) ... ok
test_init_runtime_retains_recovery_backup_when_rollback_fails (test_runtime.RuntimeTest.test_init_runtime_retains_recovery_backup_when_rollback_fails) ... ok
test_python_package_build_constraints_use_scoped_uv_option (test_runtime.RuntimeTest.test_python_package_build_constraints_use_scoped_uv_option) ... ok
test_python_package_build_failure_cleans_constraints_and_preserves_error (test_runtime.RuntimeTest.test_python_package_build_failure_cleans_constraints_and_preserves_error) ... ok
test_pytorch_backend_configuration_comes_from_manifest (test_runtime.RuntimeTest.test_pytorch_backend_configuration_comes_from_manifest) ... ok
test_requirements_failure_preserves_full_command_output (test_runtime.RuntimeTest.test_requirements_failure_preserves_full_command_output) ... 2026-12-25 05:50:34,251 INFO $ uv pip install --python /tmp/tmp_i0vd0gx/bin/python --requirements /tmp/tmp_i0vd0gx/.requirements.txt.mc8nny9c.filtered
2026-12-25 05:50:34,251 INFO working directory: /tmp/tmp_i0vd0gx
2026-12-25 05:50:34,251 ERROR command exit code: 2
2026-12-25 05:50:34,251 ERROR command output:
resolver output
first error
last line
ok
test_requirements_install_in_declared_order_and_exclude_torch (test_runtime.RuntimeTest.test_requirements_install_in_declared_order_and_exclude_torch) ... ok
test_successful_create_replaces_environment_and_records_freeze (test_runtime.RuntimeTest.test_successful_create_replaces_environment_and_records_freeze) ... ok
test_config_has_non_root_user_and_process_group_cleanup (test_services.SupervisorTest.test_config_has_non_root_user_and_process_group_cleanup) ... ok
test_detects_openrc_pid_one (test_services.SupervisorTest.test_detects_openrc_pid_one) ... ok
test_detects_sysvinit_only_with_init_pid_one_and_script (test_services.SupervisorTest.test_detects_sysvinit_only_with_init_pid_one_and_script) ... ok
test_does_not_detect_sysvinit_from_service_wrapper_alone (test_services.SupervisorTest.test_does_not_detect_sysvinit_from_service_wrapper_alone) ... ok
test_does_not_start_supervisor_without_supported_init (test_services.SupervisorTest.test_does_not_start_supervisor_without_supported_init) ... 2026-12-25 05:50:34,256 INFO no supported init system detected; leaving Supervisor lifecycle to the container entrypoint
ok
test_explicit_stopped_status_exit_three_is_accepted (test_services.SupervisorTest.test_explicit_stopped_status_exit_three_is_accepted) ... ok
test_generate_config_can_validate_and_write_when_supervisor_is_inactive (test_services.SupervisorTest.test_generate_config_can_validate_and_write_when_supervisor_is_inactive) ... 2026-12-25 05:50:34,261 INFO no supported init system detected; leaving Supervisor lifecycle to the container entrypoint
ok
test_no_supervisor_changes_accepts_stopped_program_exit_three (test_services.SupervisorTest.test_no_supervisor_changes_accepts_stopped_program_exit_three) ... 2026-12-25 05:50:34,263 INFO $ /tmp/tmpuvzfebfa/bin/supervisorctl -c /tmp/tmpuvzfebfa/etc/supervisor/supervisord.conf pid
2026-12-25 05:50:34,263 INFO service command output:
7121
2026-12-25 05:50:34,263 INFO service command exit code: 0
2026-12-25 05:50:34,263 INFO $ /tmp/tmpuvzfebfa/bin/supervisorctl -c /tmp/tmpuvzfebfa/etc/supervisor/supervisord.conf reread
2026-12-25 05:50:34,263 INFO service command output:
No config updates to processes
2026-12-25 05:50:34,263 INFO service command exit code: 0
2026-12-25 05:50:34,263 INFO $ /tmp/tmpuvzfebfa/bin/supervisorctl -c /tmp/tmpuvzfebfa/etc/supervisor/supervisord.conf status sunshinecloud-automatic1111
2026-12-25 05:50:34,263 INFO service command output:
sunshinecloud-automatic1111 STOPPED Not started
2026-12-25 05:50:34,263 INFO service command exit code: 3
ok
test_no_supervisor_changes_does_not_hide_a_missing_program (test_services.SupervisorTest.test_no_supervisor_changes_does_not_hide_a_missing_program) ... 2026-12-25 05:50:34,264 INFO $ /tmp/tmpxw4bsy8p/bin/supervisorctl -c /tmp/tmpxw4bsy8p/etc/supervisor/supervisord.conf pid
2026-12-25 05:50:34,265 INFO service command output:
7121
2026-12-25 05:50:34,265 INFO service command exit code: 0
2026-12-25 05:50:34,265 INFO $ /tmp/tmpxw4bsy8p/bin/supervisorctl -c /tmp/tmpxw4bsy8p/etc/supervisor/supervisord.conf reread
2026-12-25 05:50:34,265 INFO service command output:
No config updates to processes
2026-12-25 05:50:34,265 INFO service command exit code: 0
2026-12-25 05:50:34,265 INFO $ /tmp/tmpxw4bsy8p/bin/supervisorctl -c /tmp/tmpxw4bsy8p/etc/supervisor/supervisord.conf status sunshinecloud-automatic1111
2026-12-25 05:50:34,265 INFO service command output:
ERROR (no such process)
2026-12-25 05:50:34,265 INFO service command exit code: 3
ok
test_no_supervisor_changes_is_success_if_program_is_already_loaded (test_services.SupervisorTest.test_no_supervisor_changes_is_success_if_program_is_already_loaded) ... 2026-12-25 05:50:34,266 INFO $ /tmp/tmpu8jxux68/bin/supervisorctl -c /tmp/tmpu8jxux68/etc/supervisor/supervisord.conf pid
2026-12-25 05:50:34,267 INFO service command output:
7121
2026-12-25 05:50:34,267 INFO service command exit code: 0
2026-12-25 05:50:34,267 INFO $ /tmp/tmpu8jxux68/bin/supervisorctl -c /tmp/tmpu8jxux68/etc/supervisor/supervisord.conf reread
2026-12-25 05:50:34,267 INFO service command output:
No config updates to processes
2026-12-25 05:50:34,267 INFO service command exit code: 0
2026-12-25 05:50:34,267 INFO $ /tmp/tmpu8jxux68/bin/supervisorctl -c /tmp/tmpu8jxux68/etc/supervisor/supervisord.conf status sunshinecloud-automatic1111
2026-12-25 05:50:34,267 INFO service command output:
sunshinecloud-automatic1111 STOPPED Not started
2026-12-25 05:50:34,267 INFO service command exit code: 0
ok
test_non_root_cannot_manage_supervisor_socket_directly (test_services.SupervisorTest.test_non_root_cannot_manage_supervisor_socket_directly) ... ok
test_reread_failure_keeps_exit_code_and_stderr_and_rolls_back_file (test_services.SupervisorTest.test_reread_failure_keeps_exit_code_and_stderr_and_rolls_back_file) ... 2026-12-25 05:50:34,273 INFO $ /tmp/tmpx8ap7_r2/bin/supervisorctl -c /tmp/tmpx8ap7_r2/etc/supervisor/supervisord.conf pid
2026-12-25 05:50:34,273 INFO service command output:
7121
2026-12-25 05:50:34,273 INFO service command exit code: 0
2026-12-25 05:50:34,273 INFO $ /tmp/tmpx8ap7_r2/bin/supervisorctl -c /tmp/tmpx8ap7_r2/etc/supervisor/supervisord.conf reread
2026-12-25 05:50:34,273 INFO service command output:
SyntaxError: invalid program definition
2026-12-25 05:50:34,273 INFO service command exit code: 7
2026-12-25 05:50:34,273 INFO $ /tmp/tmpx8ap7_r2/bin/supervisorctl -c /tmp/tmpx8ap7_r2/etc/supervisor/supervisord.conf pid
2026-12-25 05:50:34,273 INFO service command output:
7121
2026-12-25 05:50:34,273 INFO service command exit code: 0
2026-12-25 05:50:34,273 INFO $ /tmp/tmpx8ap7_r2/bin/supervisorctl -c /tmp/tmpx8ap7_r2/etc/supervisor/supervisord.conf reread
2026-12-25 05:50:34,274 INFO service command output:
No config updates to processes
2026-12-25 05:50:34,274 INFO service command exit code: 0
2026-12-25 05:50:34,274 INFO $ /tmp/tmpx8ap7_r2/bin/supervisorctl -c /tmp/tmpx8ap7_r2/etc/supervisor/supervisord.conf status sunshinecloud-automatic1111
2026-12-25 05:50:34,274 INFO service command output:
ERROR (no such process)
2026-12-25 05:50:34,274 INFO service command exit code: 3
ok
test_running_supervisor_rereads_and_updates_only_sunshinecloud_group (test_services.SupervisorTest.test_running_supervisor_rereads_and_updates_only_sunshinecloud_group) ... 2026-12-25 05:50:34,278 INFO $ /tmp/tmp61urpeds/bin/supervisorctl -c /tmp/tmp61urpeds/etc/supervisor/supervisord.conf pid
2026-12-25 05:50:34,278 INFO service command output:
7121
2026-12-25 05:50:34,278 INFO service command exit code: 0
2026-12-25 05:50:34,278 INFO $ /tmp/tmp61urpeds/bin/supervisorctl -c /tmp/tmp61urpeds/etc/supervisor/supervisord.conf reread
2026-12-25 05:50:34,278 INFO service command output:
sunshinecloud-automatic1111: available
unrelated-program: changed
2026-12-25 05:50:34,278 INFO service command exit code: 0
2026-12-25 05:50:34,278 INFO $ /tmp/tmp61urpeds/bin/supervisorctl -c /tmp/tmp61urpeds/etc/supervisor/supervisord.conf update sunshinecloud-automatic1111
2026-12-25 05:50:34,278 INFO service command output:
sunshinecloud-automatic1111: added process group
2026-12-25 05:50:34,278 INFO service command exit code: 0
2026-12-25 05:50:34,278 INFO $ /tmp/tmp61urpeds/bin/supervisorctl -c /tmp/tmp61urpeds/etc/supervisor/supervisord.conf status sunshinecloud-automatic1111
2026-12-25 05:50:34,278 INFO service command output:
sunshinecloud-automatic1111 RUNNING pid 8123
2026-12-25 05:50:34,278 INFO service command exit code: 0
ok
test_running_supervisor_rpc_permission_failure_is_not_misclassified_as_stopped (test_services.SupervisorTest.test_running_supervisor_rpc_permission_failure_is_not_misclassified_as_stopped) ... 2026-12-25 05:50:34,281 INFO $ /tmp/tmpnhjxbyl8/bin/supervisorctl -c /tmp/tmpnhjxbyl8/etc/supervisor/supervisord.conf pid
2026-12-25 05:50:34,281 INFO service command output:
Permission denied
2026-12-25 05:50:34,281 INFO service command exit code: 1
ok
test_starts_supervisor_with_openrc (test_services.SupervisorTest.test_starts_supervisor_with_openrc) ... 2026-12-25 05:50:34,282 INFO starting Supervisor through openrc
2026-12-25 05:50:34,282 INFO Supervisor RPC became available after 1 startup check(s)
ok
test_starts_supervisor_with_sysvinit (test_services.SupervisorTest.test_starts_supervisor_with_sysvinit) ... 2026-12-25 05:50:34,283 INFO starting Supervisor through sysvinit
2026-12-25 05:50:34,283 INFO Supervisor RPC became available after 1 startup check(s)
ok
test_stopped_status_does_not_mask_missing_program_or_rpc_errors (test_services.SupervisorTest.test_stopped_status_does_not_mask_missing_program_or_rpc_errors) ... ok
test_stopped_supervisor_uses_isolated_temporary_paths_and_cleans_them (test_services.SupervisorTest.test_stopped_supervisor_uses_isolated_temporary_paths_and_cleans_them) ... 2026-12-25 05:50:34,285 INFO $ /tmp/tmpn1o0qsqe/bin/supervisorctl -c /tmp/tmpn1o0qsqe/etc/supervisor/supervisord.conf pid
2026-12-25 05:50:34,285 INFO service command output:
Connection refused
2026-12-25 05:50:34,285 INFO service command exit code: 1
2026-12-25 05:50:34,285 INFO no supported init system detected; leaving Supervisor lifecycle to the container entrypoint
2026-12-25 05:50:34,286 INFO $ /tmp/tmpn1o0qsqe/bin/supervisord -t -c /tmp/sunshinecloud-supervisor-check-dmad1_r6/supervisord.conf
2026-12-25 05:50:34,286 INFO service command exit code: 0
ok
test_update_failure_rolls_back_config_and_removes_new_process_group (test_services.SupervisorTest.test_update_failure_rolls_back_config_and_removes_new_process_group) ... 2026-12-25 05:50:34,290 INFO $ /tmp/tmp6_ypwk_z/bin/supervisorctl -c /tmp/tmp6_ypwk_z/etc/supervisor/supervisord.conf pid
2026-12-25 05:50:34,290 INFO service command output:
7121
2026-12-25 05:50:34,290 INFO service command exit code: 0
2026-12-25 05:50:34,290 INFO $ /tmp/tmp6_ypwk_z/bin/supervisorctl -c /tmp/tmp6_ypwk_z/etc/supervisor/supervisord.conf reread
2026-12-25 05:50:34,290 INFO service command output:
sunshinecloud-automatic1111: available
2026-12-25 05:50:34,290 INFO service command exit code: 0
2026-12-25 05:50:34,290 INFO $ /tmp/tmp6_ypwk_z/bin/supervisorctl -c /tmp/tmp6_ypwk_z/etc/supervisor/supervisord.conf update sunshinecloud-automatic1111
2026-12-25 05:50:34,290 INFO service command output:
injected update failure
2026-12-25 05:50:34,290 INFO service command exit code: 1
2026-12-25 05:50:34,290 INFO $ /tmp/tmp6_ypwk_z/bin/supervisorctl -c /tmp/tmp6_ypwk_z/etc/supervisor/supervisord.conf pid
2026-12-25 05:50:34,290 INFO service command output:
7121
2026-12-25 05:50:34,290 INFO service command exit code: 0
2026-12-25 05:50:34,290 INFO $ /tmp/tmp6_ypwk_z/bin/supervisorctl -c /tmp/tmp6_ypwk_z/etc/supervisor/supervisord.conf reread
2026-12-25 05:50:34,290 INFO service command output:
sunshinecloud-automatic1111: disappeared
2026-12-25 05:50:34,290 INFO service command exit code: 0
2026-12-25 05:50:34,290 INFO $ /tmp/tmp6_ypwk_z/bin/supervisorctl -c /tmp/tmp6_ypwk_z/etc/supervisor/supervisord.conf update sunshinecloud-automatic1111
2026-12-25 05:50:34,290 INFO service command exit code: 0
2026-12-25 05:50:34,290 INFO $ /tmp/tmp6_ypwk_z/bin/supervisorctl -c /tmp/tmp6_ypwk_z/etc/supervisor/supervisord.conf status sunshinecloud-automatic1111
2026-12-25 05:50:34,290 INFO service command output:
ERROR (no such process)
2026-12-25 05:50:34,290 INFO service command exit code: 3
ok
test_atomic_build_staging_keeps_previous_payload_on_failure (test_vendor_runtime_tools.VendorRuntimeToolsTest.test_atomic_build_staging_keeps_previous_payload_on_failure) ... ok
test_debian_rules_vendor_runtime_assets_during_standard_build (test_vendor_runtime_tools.VendorRuntimeToolsTest.test_debian_rules_vendor_runtime_assets_during_standard_build) ... ok
test_lock_pins_amd64_release_assets_and_sha256 (test_vendor_runtime_tools.VendorRuntimeToolsTest.test_lock_pins_amd64_release_assets_and_sha256) ... ok
test_stage_micromamba_verifies_and_executes_exact_pinned_version (test_vendor_runtime_tools.VendorRuntimeToolsTest.test_stage_micromamba_verifies_and_executes_exact_pinned_version) ... ok
test_stage_uv_extracts_only_expected_regular_member_and_accepts_build_suffix (test_vendor_runtime_tools.VendorRuntimeToolsTest.test_stage_uv_extracts_only_expected_regular_member_and_accepts_build_suffix) ... ok
test_verify_accepts_correct_digest_and_rejects_tampering (test_vendor_runtime_tools.VendorRuntimeToolsTest.test_verify_accepts_correct_digest_and_rejects_tampering) ... ok

======================================================================
ERROR: test_repository_upgrade_guard_detects_ignored_files (test_permissions.PermissionTest.test_repository_upgrade_guard_detects_ignored_files)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/workspaces/SunshineCloud-Launcher-Docker/SunshineCloudTech/SunshineCloud-Launcher-Docker/tests/test_permissions.py", line 334, in test_repository_upgrade_guard_detects_ignored_files
    subprocess.run(
  File "/usr/lib/python3.12/subprocess.py", line 571, in run
    raise CalledProcessError(retcode, process.args,
subprocess.CalledProcessError: Command '['git', '-C', '/tmp/tmprfsmibil', 'commit', '-qm', 'initial']' returned non-zero exit status 128.

======================================================================
ERROR: test_repository_upgrade_guard_detects_untracked_files (test_permissions.PermissionTest.test_repository_upgrade_guard_detects_untracked_files)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/workspaces/SunshineCloud-Launcher-Docker/SunshineCloudTech/SunshineCloud-Launcher-Docker/tests/test_permissions.py", line 310, in test_repository_upgrade_guard_detects_untracked_files
    subprocess.run(
  File "/usr/lib/python3.12/subprocess.py", line 571, in run
    raise CalledProcessError(retcode, process.args,
subprocess.CalledProcessError: Command '['git', '-C', '/tmp/tmp8ro66qxo', 'commit', '-qm', 'initial']' returned non-zero exit status 128.

======================================================================
FAIL: test_read_operation_logs_lists_and_reads_latest_transcript (test_logging.OperationLoggingTest.test_read_operation_logs_lists_and_reads_latest_transcript)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/workspaces/SunshineCloud-Launcher-Docker/SunshineCloudTech/SunshineCloud-Launcher-Docker/tests/test_logging.py", line 91, in test_read_operation_logs_lists_and_reads_latest_transcript
    self.assertIn("complete", latest)
AssertionError: 'complete' not found in 'Latest operation log: /tmp/tmpa20ikdv_/automatic1111-install-1.log\nsecond'

----------------------------------------------------------------------
Ran 156 tests in 0.638s

FAILED (failures=1, errors=2)
AUTOMATIC1111 is installed, but no checkpoint was found; the service remains stopped. Add a .safetensors or .ckpt model and run sunshinecloud-start automatic1111.
make: *** [Makefile:4: test] Error 1
```
</details>

Existing test coverage includes A1111 adapter rollback and lifecycle paths, manifest validation, permissions/symlink handling, CLI compatibility, runtime tool verification, and mocked Supervisor behavior. It does not constitute model-manager or non-A1111 runtime acceptance.

## Phase 1 execution log

1. **Repository state and layout:** Confirmed `main` matched `origin/main` and the worktree was clean before the audit; identified the tracked source, Debian packaging, scripts, tests, docs, and three existing GitHub Actions workflows.
2. **Implementation audit:** Read the CLI, manifest/runtime code, A1111 adapter, permissions, hardware checks, Supervisor integration, Debian lifecycle scripts, installer scripts, and package metadata. Confirmed no runtime/model implementation changes were made.
3. **Coverage audit:** Reviewed existing tests, CI jobs, and user/developer docs. An earlier `make test` run reported 153 pass, 1 failure, and 2 errors; its commit SHA was not captured.
4. **Acceptance follow-up:** Verified the PR's exact Base/Head SHAs, workflow run metadata, zero Jobs/check runs, and inability to read Actions policy settings. Created two clean worktrees, but execution of tests in those worktrees was denied; no paired result is claimed. Normal report-only PR updates produced new runs, but they completed with `action_required` before creating Jobs.
5. **Base baseline follow-up:** Re-ran `make test` in a clean worktree at the exact Base SHA; recorded 153 pass, 1 logging failure, and 2 temporary Git fixture errors. Read-only diagnosis identified an mtime tie for the logging case and environment-injected mandatory GPG signing for the fixture commits.\n6. **Head CI verification:** Inspected Actions run #279 and both Debian job logs; each ran all 156 tests successfully, built the Debian package, and completed package installation/runtime-tool checks.\n7. **Report verification:** Updated the test baseline, Actions evidence, known-issues status, and execution log. No runtime source, tests, or workflows were changed.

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

**Recommended immediate next work after approval:** establish the paired test baseline and investigate the three observed failure signatures before implementing the model core as a separate, testable module. This reduces the risk of misclassifying existing test debt or combining storage migration, provider download, and service lifecycle changes in one unreviewable step.
