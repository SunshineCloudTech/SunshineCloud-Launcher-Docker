# SunshineCloud AI Platform

**SunshineCloud AI Platform** is a Linux AI Application & Runtime Management Platform. **SunshineCloud Platform** is its core runtime and application lifecycle component, providing a unified CLI and managed runtime foundation. AUTOMATIC1111 is the first integrated application. V1.0 adds independent adapters for Stable Diffusion WebUI Forge and ComfyUI. ComfyUI is the first additional adapter under P2.4 implementation; it is not part of the current stable release until its PR and deployment acceptance are complete. Ollama and llama.cpp are explicitly outside the V1.0 scope. The first implementation manages AUTOMATIC1111 v1.10.1 at the fixed upstream commit documented in `src/sunshinecloud/manifests/automatic1111.json`.

## System layout

- `/opt/sunshinecloud/bin/micromamba` and `uv`: persistent shared framework tools, installed from the package-bundled, checksum-pinned payload under `/usr/lib/sunshinecloud/runtime-tools/`.
- Existing AUTOMATIC1111 source remains at `/apps/automatic1111`; new application source roots follow `/app/stable-diffusion-webui/`, `/app/stable-diffusion-webui-forge/`, and `/app/stable-diffusion-comfyui/`.
- Existing AUTOMATIC1111 environment remains at `/opt/sunshinecloud/runtimes/environments/automatic1111`; new application environments use `/opt/sunshinecloud/environments/<app>/`.
- `/var/lib/sunshinecloud/<app>`: persistent application data.
- `/etc/supervisor/conf.d/sunshinecloud-<app>.conf`: Supervisor service.
- AUTOMATIC1111 listens directly on `0.0.0.0:7860`; access is controlled by the host firewall and network policy.

The NVIDIA driver is not installed, updated, or modified. Selecting the CUDA backend installs and validates the CUDA-enabled PyTorch software stack without requiring a GPU on the installation host. GPU access is checked separately at runtime; a container must be started with compatible NVIDIA Container Toolkit/device and driver-library injection.

## Install from GitHub Releases (recommended)

The recommended installation method for end users is to download the published Debian package. You do not need Git or a source-code checkout.

1. Open the [GitHub Releases](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/releases) page and select the latest stable release.
2. Download `sunshinecloud-platform_<version>_amd64.deb` from that release. Confirm that the release supports your distribution version.
3. Install the downloaded package with APT:

```bash
cd ~/Downloads
sudo apt-get update
sudo apt-get install ./sunshinecloud-platform_*_amd64.deb
```

Make sure the wildcard matches exactly one downloaded package. APT installs the package and its dependencies. The package post-installation step initializes the bundled micromamba/uv runtime and creates the required system accounts and directories.

Supported platforms:

| Distribution | Versions | Architecture |
| --- | --- | --- |
| Ubuntu | 24.04, 26.04 | amd64 |
| Debian | 12, 13 | amd64 |

### Configure and install an application

The Platform package installation does not automatically deploy AUTOMATIC1111. Choose a backend and install the application explicitly:

```bash
# CPU backend
sudo sunshinecloud-admin install automatic1111 --backend cpu

# Pascal GPUs (for example GTX 1050 Ti): CUDA 12.6 software stack
sudo sunshinecloud-admin install automatic1111 --backend cuda-12.6

# Turing and newer GPUs: CUDA 12.8 software stack
sudo sunshinecloud-admin install automatic1111 --backend cuda-12.8
```

The CUDA options install the CUDA-enabled PyTorch software stack; they do not install NVIDIA drivers. A compatible host driver and GPU access are required for actual GPU inference.

**ComfyUI support status:** the independent adapter is under development in P2.4 and is not yet available in the stable Release package. Its planned application-specific installation command will be:

```bash
sudo sunshinecloud-admin install comfyui --backend cpu
# Legacy Pascal-class NVIDIA GPUs: CUDA 12.6
sudo sunshinecloud-admin install comfyui --backend cuda-12.6
# Turing and newer NVIDIA GPUs: CUDA 13.0 (driver 580.65.06+)
sudo sunshinecloud-admin install comfyui --backend cuda-13.0
```

The CUDA 13.0 path is restricted to Turing (compute capability 7.5) or newer GPUs with NVIDIA driver 580.65.06 or newer. CUDA 12.6 remains available for older supported GPU architectures. See [P2.4 ComfyUI adapter design](docs/P2.4_COMFYUI_ADAPTER.md); do not use these commands with a stable package until the P2.4 release is published.
If a CUDA backend is installed on a host where no compatible NVIDIA GPU is visible, SunshineCloud validates the software environment but deliberately leaves the ComfyUI service stopped. Start it after the GPU and driver are available. CPU mode is explicitly launched with ComfyUI's `--cpu` option.

AUTOMATIC1111 does not bundle a Stable Diffusion checkpoint. To download the preset MeinaMix V11 model and then start the service:

```bash
sudo sunshinecloud download-model automatic1111 meinamix-v11
sudo sunshinecloud-start automatic1111
```

If you use another trusted checkpoint, place it in `/var/lib/sunshinecloud/automatic1111/models/Stable-diffusion/` before starting the service.

### Source-based installation (advanced)

The source-based installers are retained for developers, CI, and automated deployments. They build a Debian package from the checked-out source tree; they are not the recommended end-user installation path. See [docs/INSTALL.md](docs/INSTALL.md) for details.
 
## Platform CLI commands

See [docs/CLI_CONTRACT.md](docs/CLI_CONTRACT.md) for the complete V1.0 command, argument, authorization, and error-code contract.


```bash
sudo sunshinecloud-admin launch automatic1111 --backend cpu
# or, after installing a preconfigured NVIDIA driver:
sudo sunshinecloud-admin launch automatic1111 --backend cuda-12.8
sunshinecloud-start automatic1111
sunshinecloud-stop automatic1111
sunshinecloud-restart automatic1111
sunshinecloud-status automatic1111
sunshinecloud-logs automatic1111
sunshinecloud-doctor
sunshinecloud-list
sunshinecloud-version
```

`sunshinecloud-admin launch` installs and initializes the application when needed. Regular `sunshinecloud-launch` only starts an already installed application; `start` never resolves or installs dependencies. Users who need lifecycle commands belong to `micromamba` or `micromamba-admin`; application installation and upgrades are restricted to root or the controlled administrator entrypoint.


## V1.0 product and engineering baseline

The authoritative product scope, feature requirements, architecture, directory policy, roadmap, acceptance criteria, and implementation status are maintained in:

- [Product Vision](docs/PRODUCT_VISION.md)
- [Feature Specification](docs/FEATURE_SPECIFICATION.md)
- [System Architecture](docs/SYSTEM_ARCHITECTURE.md)
- [Directory Structure](docs/DIRECTORY_STRUCTURE.md)
- [Development Roadmap](docs/DEVELOPMENT_ROADMAP.md)
- [Acceptance Criteria](docs/ACCEPTANCE_CRITERIA.md)
- [Implementation Status](docs/IMPLEMENTATION_STATUS.md)

These V1.0 documents supersede conflicting historical roadmap statements. Existing AUTOMATIC1111 source, runtime, and data paths remain compatibility commitments; no automatic migration is implied.
