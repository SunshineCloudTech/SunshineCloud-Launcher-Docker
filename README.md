# SunshineCloud AI Platform

**SunshineCloud AI Platform** is a Linux AI Application & Runtime Management Platform. **SunshineCloud Platform** is its core runtime and application lifecycle component, providing a unified CLI and managed runtime foundation. V1.0 targets AUTOMATIC1111, Stable Diffusion WebUI Forge, and ComfyUI through independent application adapters. Product scope does not imply that every adapter is already shipped; consult the implementation status and release assets before assuming an application is available in a stable package. Ollama and llama.cpp are outside the V1.0 scope.

## System layout

- `/opt/sunshinecloud/bin/micromamba` and `uv`: persistent shared framework tools, installed from package-bundled, checksum-pinned payloads.
- Fresh AUTOMATIC1111 source uses `/app/stable-diffusion-webui/`; an existing managed checkout at legacy `/apps/automatic1111` is used in place when the fresh path is absent. If both paths exist or the legacy tree is unsafe, installation fails without moving or deleting either tree. Forge and ComfyUI source roots are `/app/stable-diffusion-webui-forge/` and `/app/stable-diffusion-comfyui/`.
- Micromamba Root Prefix is `/opt/sunshinecloud`; all three named application environments use `/opt/sunshinecloud/envs/<app>/`. No migration to an alternate environment prefix is performed.
- `/var/lib/sunshinecloud/<app>`: persistent application data.
- `/etc/supervisor/conf.d/sunshinecloud-<app>.conf`: Supervisor service configuration.

The NVIDIA driver is not installed, updated, or modified. Selecting a CUDA backend installs and validates a CUDA-enabled PyTorch software stack; actual GPU execution requires compatible hardware, host driver, and device access.

## Install from GitHub Releases (recommended)

The recommended installation method for end users is to download the published Debian package. You do not need Git or a source-code checkout.

1. Open the [GitHub Releases](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/releases) page and select a stable release.
2. Download the `sunshinecloud-platform_<version>_amd64.deb` asset and confirm that the release supports your distribution.
3. Install it with APT:

```bash
cd ~/Downloads
sudo apt-get update
sudo apt-get install ./sunshinecloud-platform_*_amd64.deb
```

Make sure the wildcard matches exactly one package. The package initializes the bundled Micromamba/uv runtime and required system accounts/directories.

Supported platforms:

| Distribution | Versions | Architecture |
|---|---|---|
| Ubuntu | 24.04, 26.04 | amd64 |
| Debian | 12, 13 | amd64 |

### Configure and install an application

Platform package installation does not automatically deploy an AI application. Install an application explicitly using a backend supported by that application's release manifest. See the release notes and current support matrix before selecting CUDA options.

Application examples (each install also preloads the default model; `--model <id>` selects another manifest-declared preset):

```bash
sudo sunshinecloud-admin install automatic1111 --backend cpu
sudo sunshinecloud-admin install forge --backend cuda-12.6
sudo sunshinecloud-admin install comfyui --backend cuda-12.8
sudo sunshinecloud-admin install comfyui --backend cuda-13.0
```

CUDA options install the CUDA-enabled PyTorch software stack; they do not install NVIDIA drivers. Software installation is allowed without a GPU, but service start is deferred until a compatible NVIDIA GPU/driver is visible. See [the installation guide](docs/INSTALL.md) for the official CUDA driver compatibility floors, recommended drivers and GPU compute-capability policy.

Each adapter installation preloads the manifest's default model preset (currently MeinaMix V11, approximately 2.13 GB) for AUTOMATIC1111, Forge and ComfyUI. The model is stored once in the shared model store and mapped into each application's native model directory after SHA-256 verification. The Hugging Face file metadata reports SHA-256 `54ef3e...` and license metadata `other`, matching the manifest; the preset's model page and usage terms are at [CivitAI](https://civitai.com/models/7240?modelVersionId=119057). Review the model page and usage terms before deployment. Model download is part of installation; there is no standalone `download-model` command.

### Source-based installation (advanced)

Source-based installers are retained for developers, CI, and automated deployments. They build a Debian package from the checked-out source tree; they are not the recommended end-user installation path. See [docs/INSTALL.md](docs/INSTALL.md).

## Platform CLI commands

See [docs/CLI_CONTRACT.md](docs/CLI_CONTRACT.md) for the V1.0 command, argument, authorization, and error-code contract.

```bash
sudo sunshinecloud-admin launch automatic1111 --backend cpu
sunshinecloud-start automatic1111
sunshinecloud-stop automatic1111
sunshinecloud-restart automatic1111
sunshinecloud-status automatic1111
sunshinecloud-logs automatic1111
sunshinecloud-doctor
sunshinecloud-list
sunshinecloud-version
```

## V1.0 product, architecture, delivery, and verification

These documents are authoritative for their respective concerns:

### Product requirements
- [Product Vision](docs/PRODUCT_VISION.md) — product outcomes, supported applications, non-goals.
- [Feature Specification](docs/FEATURE_SPECIFICATION.md) — normative F01–F09 requirements.

### Architecture decisions
- [System Architecture](docs/SYSTEM_ARCHITECTURE.md) — Core/Adapter boundaries, runtime, paths, service and data ownership.
- [ADR-001](docs/decisions/ADR-001-V1-PLATFORM-CORE.md) — accepted P1 architecture decisions.
- [Phase 2 architecture history](docs/PHASE2_MULTI_APPLICATION_RUNTIME_ARCHITECTURE.md) — historical audit record, superseded where it conflicts with V1.0.

### Delivery and acceptance
- [Development Roadmap](docs/DEVELOPMENT_ROADMAP.md) — authoritative P0/P1/P2.1–P2.7 execution sequence and mapping to older thematic P2–P7 groups.
- [Acceptance Criteria](docs/ACCEPTANCE_CRITERIA.md) — required pass/fail conditions and evidence gates.
- [Testing](docs/TESTING.md) — test classes, GPU evidence levels, and CI freshness rules.
- [Implementation Status](docs/IMPLEMENTATION_STATUS.md) — dated evidence-backed state of merged work, open PRs, blockers, and remaining scope.
- [Forge Adapter Design](docs/P2.5_FORGE_ADAPTER.md) — P2.5 audited Forge integration contract and acceptance constraints.

### Work tracking and review evidence

GitHub Issues hold atomic tasks and acceptance/closure evidence. Pull requests hold reviewed changes. GitHub Actions provide evidence only for jobs that actually ran on the exact commit. Current project ledger: [Issue #34](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/issues/34); Forge parent: [Issue #35](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/issues/35); current Forge PR: [PR #37](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/pull/37).

The active phase sequence is P2.1–P2.7. Older P2–P7 labels describe capability themes only; see the roadmap mapping to avoid confusing, for example, P2.4 (ComfyUI adapter) with the historical P4 model-management theme.
