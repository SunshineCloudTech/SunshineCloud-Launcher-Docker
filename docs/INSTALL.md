# Installation

For normal end-user installations, **download the published Debian package from GitHub Releases**. The source-based installer scripts are intended for developers, CI, and automated deployments.

## Supported platforms

| Distribution | Supported releases | Architecture |
| --- | --- | --- |
| Ubuntu | 24.04, 26.04 | amd64 |
| Debian | 12, 13 | amd64 |

## 1. Download the release package

Open the [SunshineCloud AI Platform Releases](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/releases) page and select the latest stable release.

Download the asset named:

```text
sunshinecloud-platform_<version>_amd64.deb
```

Use the version shown in the asset filename. Do not download a Debian package from an Actions artifact or use a package from an older release.

## 2. Install the package

For example, after downloading the package to `~/Downloads`:

```bash
cd ~/Downloads
sudo apt-get update
sudo apt-get install ./sunshinecloud-platform_*_amd64.deb
```

Make sure the wildcard matches exactly one downloaded package. Installing the local package through APT resolves and installs its declared dependencies and upgrades an existing compatible installation in place.

The package post-installation process automatically:
- creates the `micromamba` and `micromamba-admin` system groups and the application service account;
- creates the required runtime, application, and log directories;
- initializes the package-bundled micromamba and uv tools;
- synchronizes the service configuration when an existing AUTOMATIC1111 installation is detected.

No source checkout, Git installation, or build toolchain is required for this installation method.

## 3. Verify and configure the Platform

Check the installed version and runtime:

```bash
sunshinecloud-version
sunshinecloud-doctor
```

The bundled runtime is initialized during package installation. If you need to repeat that initialization manually:

```bash
sudo sunshinecloud-admin init-runtime
```

## 4. Install an AI application and preload its model

The V1.0 adapter set is AUTOMATIC1111, Forge, and ComfyUI. Each adapter declares CPU, CUDA 12.6, CUDA 12.8, and CUDA 13.0 backends, subject to the exact release support matrix. Select the backend appropriate for the host GPU and driver:

```bash
# CPU
sudo sunshinecloud-admin install automatic1111 --backend cpu
sudo sunshinecloud-admin install forge --backend cpu
sudo sunshinecloud-admin install comfyui --backend cpu

# CUDA 12.6 / 12.8 / 13.0
sudo sunshinecloud-admin install automatic1111 --backend cuda-12.6
sudo sunshinecloud-admin install forge --backend cuda-12.8
sudo sunshinecloud-admin install comfyui --backend cuda-13.0
```

Every installation also preloads the manifest's default model preset (currently `meinamix-v11`). You may select a different manifest-declared preset with `--model <id>`. The same verified SD 1.5 checkpoint is mapped into each application's native model directory:

- AUTOMATIC1111 and Forge: `models/Stable-diffusion/`
- ComfyUI: `models/checkpoints/`

The model bytes are stored once in `/var/lib/sunshinecloud/models/checkpoints/`; application data contains a controlled link to the shared, read-only file. The download is staged, SHA-256 verified, and atomically promoted. A failed or partial download does not create a usable model entry. Re-running install safely reuses a verified model.

The current preset is MeinaMix V11. Its model page and usage terms are at [CivitAI](https://civitai.com/models/7240?modelVersionId=119057); the download source is the [Hugging Face repository](https://huggingface.co/digiplay/MeinaMix_v11/blob/main/meinamix_meinaV11.safetensors), whose repository metadata labels the license as `other`. Review the model page and terms before deployment; SunshineCloud records the model page/license metadata but does not grant rights to the model.

There is **no standalone `download-model` command**. Model download and preload are part of `install` and first-time `launch`. Starting an already installed app performs a read-only preload integrity check; if the model is missing or invalid, rerun the administrator install command.

CUDA backend selection installs and validates the CUDA-enabled PyTorch software stack. It does not require a GPU during software installation and does not install, update, or modify NVIDIA drivers. If no compatible NVIDIA GPU is visible, service start is deferred; the application and model remain installed. Starting the service requires a compatible driver and GPU device access.

## Source-based installation (advanced)

The official source-based installers are retained for developers, CI, and automated deployment workflows. Unlike the release-package method above, these scripts build a Debian package from the current source checkout and therefore require the source tree and build-time network access.

Run the matching script from the root of a complete source checkout, as a normal user with sudo access:

Ubuntu:

```bash
./scripts/install-ubuntu.sh
```

Debian:

```bash
./scripts/install-debian.sh
```

To include AUTOMATIC1111 deployment, pass `--with-automatic1111` or a backend option such as `--backend cuda-12.6`. The scripts install or upgrade the locally built Platform package; they do not download a published release package.

## Rebuild an existing AUTOMATIC1111 environment

When changing the PyTorch/CUDA backend, do not manually delete only the Python environment directory: the installation record will then correctly classify the application as incomplete. Remove the managed application installation first, without purging persistent data:

```bash
sudo sunshinecloud-admin uninstall automatic1111
```

This removes the managed AUTOMATIC1111 source checkout, Python environment, Supervisor configuration, and installation record. It preserves the persistent data directory at `/var/lib/sunshinecloud/automatic1111`, including user models, outputs, and configuration. Do **not** add `--purge-data`.

Then reinstall the application with the desired backend, for example:

```bash
sudo sunshinecloud-admin install automatic1111 --backend cuda-12.6
```

## Network access and security

AUTOMATIC1111 listens directly on `0.0.0.0:7860` (`--listen`), so other devices on the LAN can connect to `http://<server-lan-ip>:7860` when the host/container network and firewall permit it. There is no Caddy reverse proxy, HTTPS termination, or built-in Basic Auth layer in this deployment. Restrict port 7860 to trusted LAN clients with your firewall; do not expose it directly to the public Internet.

Add human operators to the intended groups through the system's normal account-management process. `micromamba` members may use installed applications; `micromamba-admin` members may invoke the validated `sunshinecloud-admin` management entrypoint through sudo. Neither group has write access to application source or production environments.
