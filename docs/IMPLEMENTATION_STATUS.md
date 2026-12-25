# SunshineCloud AI Platform — Implementation Status V1.0

**Audit baseline:** `84ba1f0ec705052d31ba7cc758c604abfd3dc9d5`  
**Current main after P1.1:** `d3367f0606d0a33fec99055028d3b76d8409ca25`  
**Status:** P0.1–P0.8 complete. P1.1 manifest schema version field introduced; enforcement of mandatory V1.0 schema version is the next alignment change. Update after every accepted stage.

## Repository facts

- P0 baseline audit covered source, tests, Debian packaging, CI workflows, and docs.
- P0.8 authoritative product/architecture/roadmap/acceptance baseline was merged in PR #16.
- PR #17 merged P1.1 initial manifest schema versioning at `d3367f0606d0a33fec99055028d3b76d8409ca25`.
- One registered application adapter and one packaged application manifest: AUTOMATIC1111.
- Forge and ComfyUI adapters/manifests are not implemented yet.
- Existing core modules include CLI, manifest validation, adapter base/registry, runtime, hardware, permissions, logging, operations, and Supervisor service/config transaction support.

## P0 completion evidence

- PR #16 merged after the required latest-head CI passed.
- Main push CI after merge passed: Debian package, deployment integration, and installer validation.
- P0.8 is complete. Physical GPU tensor/inference validation remains unverified because no eligible self-hosted GPU runner was available.

## P1 progress

| Item | Status | Evidence and remaining work |
|---|---|---|
| P1.1 Manifest schema versioning | Partial | PR #17 adds schema_version and explicit v1 in the packaged A1111 manifest. The initial compatibility default for missing versions conflicts with the approved V1.0 clean-break policy; next change makes schema_version mandatory and updates tests. |
| P1.2 Registry and adapter contract | Partial | Adapter base, capability declaration, and explicit registry already exist. Need verify/complete contract boundaries and per-application extension model. |
| P1.3 Operation orchestration | Partial | Structured operation outcome/log records and A1111 installation lock exist. Need a shared orchestration contract covering preconditions, locks, execution, postconditions, and consistent terminal records. |
| P1.4 Configuration and errors | Partial | Manifest validation and platform exceptions exist; versioned configuration and consistent error mapping need completion. |
| P1.5 Permissions and CLI contract | Partial | Permission helpers and CLI exist; common boundaries and V1.0 CLI contract need validation. |
| P1.6 A1111 contract regression | Partial | Real CPU/CUDA software deployment and PyTorch import integration passed in PR #17; physical GPU inference was skipped due to no GPU runner. |

## F01-F09 status

| Module | Status | Evidence and gap |
|---|---|---|
| F01 Platform Core | Partial | CLI, manifest, adapter base/registry, operation records, permissions, logging exist; unified orchestration and contracts remain incomplete. |
| F02 Application Management | Partial | A1111 adapter/lifecycle exists; Forge and ComfyUI adapters/manifests absent. |
| F03 Runtime Management | Partial | Micromamba and uv binaries are bundled; complete required-Micromamba ownership/policy and app-specific runtime validation remain incomplete. |
| F04 Model Management | Not implemented | One fixed A1111 model-download command and checkpoint scan only; no shared catalog/provider/task/storage/reference subsystem. |
| F05 Hardware Management | Partial | NVIDIA and CUDA/PyTorch diagnostics exist; complete CPU/RAM/disk/GPU capability model and evidence taxonomy incomplete. |
| F06 Service Management | Partial | Supervisor integration and config transaction exist; backend-neutral service contract and multi-app validation incomplete. |
| F07 User Data Management | Partial | A1111 data separation and guarded migration primitives exist; generic backup/restore and multi-app data lifecycle incomplete. |
| F08 Logs and Diagnostics | Partial | Structured logs, redaction, doctor/health and operation records exist; unified report completeness and app coverage incomplete. |
| F09 Delivery and Updates | Partial | Debian package build/install and Release workflow exist; lifecycle matrix needs expansion. |

## V1.0 path policy

- Application source, runtime environment, configuration, and user data have separate lifecycles.
- Target source roots: `/app/stable-diffusion-webui/`, `/app/stable-diffusion-webui-forge/`, `/app/stable-diffusion-comfyui/`.
- Target environments: `/opt/sunshinecloud/environments/<app>/`.
- Target user data: `/var/lib/sunshinecloud/<app>/`.
- Configuration: `/etc/sunshinecloud/`; manifests: `/etc/sunshinecloud/apps/`.
- Platform code: `/usr/lib/sunshinecloud/`; Supervisor remains a service backend.

## PR #17 CI evidence

- Debian package run `51829774595`: Debian 12 and Debian 13 build, unit tests, package installation, and runtime-tool verification passed.
- Deployment run `51829774707`: Ubuntu CPU, CUDA 12.6, and CUDA 12.8 software deployment integrations passed, including real uv environment/dependency integration and PyTorch/A1111 checks.
- CUDA 12.8 physical GPU tensor job was skipped because no eligible self-hosted GPU runner was available. This is not GPU inference evidence.

## Known risks and constraints

- Micromamba is approved as a required platform runtime component; uv is used inside managed environments for Python package installation.
- Pre-V1.0 CLI/configuration/manifest compatibility is not a V1.0 requirement. Missing or unsupported schema versions must be rejected.
- A clean-break architecture does not authorize silent deletion of user-owned models, prompts, outputs, credentials, or other data. Destructive changes require explicit scope and tests.
- Debian maintainer scripts still contain A1111-specific assumptions and require later generalization.
