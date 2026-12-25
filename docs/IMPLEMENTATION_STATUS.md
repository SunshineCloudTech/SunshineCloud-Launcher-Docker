# SunshineCloud AI Platform — Implementation Status V1.0

**Audit baseline:** `84ba1f0ec705052d31ba7cc758c604abfd3dc9d5`  
**Audit scope:** tracked source, tests, Debian packaging, CI workflows, and docs.  
**Status:** P0.1 evidence snapshot; update after every accepted stage.

## Repository facts

- Current main baseline: `84ba1f0ec705052d31ba7cc758c604abfd3dc9d5`.
- PRs #13, #14, #15 are merged; P0 audit snapshot found no open PRs.
- Three workflows: application deployment, Debian package/release, install scripts.
- Fourteen test modules are tracked.
- One registered application adapter and one packaged application manifest: AUTOMATIC1111.
- No Forge or ComfyUI adapter/manifest at this baseline.
- Existing core modules include CLI, manifest validation, adapter base, runtime, Python environment, hardware, permissions, logging, operations, and Supervisor service/config transaction support.

## F01-F09 status

| Module | Status | Evidence and gap |
|---|---|---|
| F01 Platform Core | Partial | CLI, manifest, adapter base, operation contracts, permissions, logging exist; registry/orchestration and contracts remain A1111-shaped. |
| F02 Application Management | Partial | A1111 adapter/lifecycle exists; Forge and ComfyUI absent. |
| F03 Runtime Management | Partial | Micromamba and uv/venv primitives exist; full runtime backend ownership/policy and app-specific validation remain incomplete. |
| F04 Model Management | Not implemented | One fixed A1111 model-download command and checkpoint scan only; no shared catalog/provider/task/storage/reference subsystem. |
| F05 Hardware Management | Partial | NVIDIA and CUDA/PyTorch diagnostics exist; complete CPU/RAM/disk/GPU capability model and evidence taxonomy incomplete. |
| F06 Service Management | Partial | Supervisor integration and config transaction exist; backend-neutral service contract and multi-app validation incomplete. |
| F07 User Data Management | Partial | A1111 data separation/preservation and guarded migration primitives exist; generic backup/restore and multi-app data lifecycle incomplete. |
| F08 Logs and Diagnostics | Partial | Structured logs, redaction, doctor/health and operation records exist; unified report completeness and app coverage incomplete. |
| F09 Delivery and Updates | Partial | Debian package build/install and Release workflow exist; idempotent duplicate-release path is defective; lifecycle matrix needs expansion. |

## Path baseline and target

- A1111 source: `/apps/automatic1111` (existing compatibility path).
- A1111 runtime: `/opt/sunshinecloud/runtimes/environments/automatic1111` (preserve).
- A1111 data: `/var/lib/sunshinecloud/automatic1111` (preserve).
- Config: `/etc/sunshinecloud/`, app manifests in `/etc/sunshinecloud/apps/`.
- Service: `/etc/supervisor/conf.d/`.
- Platform code: `/usr/lib/sunshinecloud/`.
- New app source roots: `/app/stable-diffusion-webui/`, `/app/stable-diffusion-webui-forge/`, `/app/stable-diffusion-comfyui/`.
- New app environments: `/opt/sunshinecloud/environments/<app>/`.
- New app data: `/var/lib/sunshinecloud/<app>/`.

## CI evidence at audit time

- Deployment run `51825459259` on baseline SHA completed successfully: CPU, CUDA 12.6, CUDA 12.8 software deployments and real uv integration passed; physical GPU tensor job was skipped because no eligible self-hosted GPU runner was available.
- Debian package run `51825459312`: Debian 12 and 13 build/install jobs passed; Release job failed because an existing tag caused the preparation step to exit successfully without creating release notes, while the later publish step still ran.
- These are historical baseline results, not evidence for future commits. All changed code must be tested again on its latest SHA.

## Known risks

- Debian maintainer scripts still directly name A1111 account/service/config and legacy paths.
- README and older architecture docs contain stale or conflicting product scope.
- The older Phase 2 architecture explicitly excludes model management and is superseded by V1.0 F04.
- No GPU inference evidence from hosted CI.
- New path policy must be introduced additively; do not move the existing A1111 installation.
