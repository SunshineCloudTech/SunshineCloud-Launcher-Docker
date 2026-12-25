# SunshineCloud AI Platform

**SunshineCloud AI Platform** is a Linux AI Application & Runtime Management Platform. **SunshineCloud Platform** is its core runtime and application lifecycle component, providing a unified CLI and managed runtime foundation. AUTOMATIC1111 is the first integrated application; ComfyUI, Ollama, and llama.cpp are planned application modules. The first implementation manages AUTOMATIC1111 v1.10.1 at the fixed upstream commit documented in `src/sunshinecloud/manifests/automatic1111.json`.

## System layout

- `/opt/sunshinecloud/bin/micromamba` and `uv`: persistent shared framework tools, installed from the package-bundled, checksum-pinned payload under `/usr/lib/sunshinecloud/runtime-tools/`.
- `/opt/sunshinecloud/runtimes/environments/<app>`: per-application micromamba environment.
- `/apps/<app>`: replaceable application source.
- `/var/lib/sunshinecloud/<app>`: persistent application data.
- `/etc/supervisor/conf.d/sunshinecloud-<app>.conf`: Supervisor service.
- AUTOMATIC1111 listens directly on `0.0.0.0:7860`; access is controlled by the host firewall and network policy.

The NVIDIA driver is not installed, updated, or modified. Selecting the CUDA backend installs and validates the CUDA-enabled PyTorch software stack without requiring a GPU on the installation host. GPU access is checked separately at runtime; a container must be started with compatible NVIDIA Container Toolkit/device and driver-library injection.

## Official installation scripts

You can install directly from the GitHub repository; a pre-existing local checkout is not required. The commands below clone the official `main` branch into a directory owned by the current user, then run the matching installer. They intentionally do not pipe a remote script directly into `sudo bash`, and the installer itself must be run as a normal user with sudo access.

Install Git if it is not already present, then clone the repository:

```bash
sudo apt-get update
sudo apt-get install -y git
git clone --depth 1 --branch main https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker.git
cd SunshineCloud-Launcher-Docker
```

Ubuntu 24.04/26.04 (amd64):

```bash
# Install/upgrade the core package only:
./scripts/install-ubuntu.sh

# Also install AUTOMATIC1111 with CPU backend:
./scripts/install-ubuntu.sh --with-automatic1111

# Install AUTOMATIC1111 on Pascal GPUs (e.g. GTX 1050 Ti, sm_61):
./scripts/install-ubuntu.sh --backend cuda-12.6

# Install AUTOMATIC1111 with CUDA 12.8 backend on newer GPUs:
./scripts/install-ubuntu.sh --backend cuda-12.8
```

Debian 12/13 (amd64):

```bash
# Install/upgrade the core package only:
./scripts/install-debian.sh

# Also install AUTOMATIC1111 with CPU backend:
./scripts/install-debian.sh --with-automatic1111

# Install AUTOMATIC1111 on Pascal GPUs (e.g. GTX 1050 Ti, sm_61):
./scripts/install-debian.sh --backend cuda-12.6

# Install AUTOMATIC1111 with CUDA 12.8 backend on newer GPUs:
./scripts/install-debian.sh --backend cuda-12.8
```

If you already have a complete source checkout, run the matching `./scripts/install-*.sh` command from its root instead of cloning again. The installer builds the Debian package using the standard `debian/rules` hook, verifies the bundled micromamba/uv assets, and installs or upgrades the package in place. The default is Platform-only; the application is installed only when `--with-automatic1111` or `--backend` is supplied. The installer does not purge the previous package, delete user data, download models, or install/modify NVIDIA drivers. It builds from the checked-out source tree and therefore requires network access for APT and the pinned build-time Runtime assets.

## Platform CLI commands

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
