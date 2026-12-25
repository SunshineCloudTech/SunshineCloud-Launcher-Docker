# Installation

SunshineCloud provides separate official installer entrypoints for Ubuntu and Debian. Run the matching script from the root of a complete source checkout located under a user-writable parent directory, as a normal user with sudo access.

## Supported platforms

| Installer | Supported releases | Architecture |
| --- | --- | --- |
| `scripts/install-ubuntu.sh` | Ubuntu 24.04, 26.04 | amd64 |
| `scripts/install-debian.sh` | Debian 12, 13 | amd64 |

## Install the Platform

Ubuntu:

```bash
./scripts/install-ubuntu.sh
```

Debian:

```bash
./scripts/install-debian.sh
```

The default operation installs or upgrades only `sunshinecloud-platform`. The script installs build dependencies, checks the declared Debian build dependencies, and runs the standard `dpkg-buildpackage -us -uc -b` flow. The `debian/rules` build hook stages the pinned micromamba and uv binaries into the package. Before installing the package, the script verifies the package payload manifest, executable bits, versions, and SHA-256 digests.

The local package is installed with APT, which performs an in-place install/upgrade. The Platform package explicitly depends on `curl`, `wget`, and `python3` in addition to its framework dependencies. It does not install or manage a reverse proxy. The installer does not run `apt remove`, `apt purge`, or `dpkg --purge`. It does not delete `/opt/sunshinecloud/bin`, application environments, models, outputs, or configuration. The post-install Runtime check is idempotent and uses the binaries bundled in the installed package; it does not download moving upstream releases.

## Rebuild an existing AUTOMATIC1111 environment

When changing the PyTorch/CUDA backend, do not manually delete only the Python environment directory: the installation record will then correctly classify the application as incomplete. Remove the managed application installation first, without purging persistent data:

```bash
sudo sunshinecloud-admin uninstall automatic1111
```

This removes the managed AUTOMATIC1111 source checkout, Python environment, Supervisor configuration, and installation record. It preserves the persistent data directory at `/var/lib/sunshinecloud/automatic1111`, including user models, outputs, and configuration. Do **not** add `--purge-data`.

Then install the new package and recreate the application environment using the desired backend, for example:

```bash
./scripts/install-ubuntu.sh --backend cuda-12.6
```

## Install AUTOMATIC1111

Install with the CPU backend:

```bash
./scripts/install-ubuntu.sh --with-automatic1111
# or
./scripts/install-debian.sh --backend cpu
```

For Pascal GPUs such as the GTX 1050 Ti (compute capability 6.1 / `sm_61`), use the CUDA 12.6 PyTorch wheel build:

```bash
./scripts/install-ubuntu.sh --backend cuda-12.6
# or
./scripts/install-debian.sh --backend cuda-12.6
```

For Turing and newer GPUs, the CUDA 12.8 backend remains available:

```bash
./scripts/install-ubuntu.sh --backend cuda-12.8
# or
./scripts/install-debian.sh --backend cuda-12.8
```

This installs the CUDA-enabled software stack and deliberately does **not** require a GPU, NVIDIA driver, `nvidia-smi`, or container GPU passthrough on the installation/build host. This allows package installation and Docker image construction on ordinary CPU-only CI runners. SunshineCloud does not install, update, downgrade, or remove NVIDIA drivers, DKMS packages, or kernel modules.

GPU access is a runtime requirement, not an installation requirement. On deployment, the host must provide a compatible NVIDIA driver and, for containers, the NVIDIA Container Toolkit/device and driver-library injection. Run `sunshinecloud-doctor` inside the deployed environment to perform a real CUDA tensor operation and report whether the installed CUDA backend can access the GPU. A missing GPU is reported as a runtime diagnostic and does not invalidate the installed software environment. Application installation is invoked only through `sudo sunshinecloud-admin install`; the regular service lifecycle remains controlled by the SunshineCloud CLI.

AUTOMATIC1111 does not bundle a Stable Diffusion checkpoint. Installation completes successfully without a model and leaves the service stopped. Download the preset MeinaMix V11 checkpoint with aria2:

```bash
sudo sunshinecloud download-model automatic1111 meinamix-v11
sudo sunshinecloud-start automatic1111
```

The preset downloads the MeinaMix V11 SD 1.5 checkpoint from [CivitAI](https://civitai.com/models/7240?modelVersionId=119057), using its [Hugging Face mirror](https://huggingface.co/digiplay/MeinaMix_v11/blob/main/meinamix_meinaV11.safetensors). The file is about 2.13 GB. SunshineCloud verifies the published SHA-256 before accepting the download; aria2 supports resumable multi-connection transfers. The model page and its license/usage terms remain authoritative.

AUTOMATIC1111 does not bundle or automatically download a Stable Diffusion checkpoint. If no model is present, installation still completes and the service remains stopped rather than reporting a failed Python/runtime installation. Put a trusted `.safetensors` model (preferred) or trusted `.ckpt` model in:

```text
/var/lib/sunshinecloud/automatic1111/models/Stable-diffusion/
```

Then start the service with `sudo sunshinecloud-start automatic1111`. Legacy `.ckpt` files use pickle-based loading; only use files from sources you trust.

AUTOMATIC1111 listens directly on `0.0.0.0:7860` (`--listen`), so other devices on the LAN can connect to `http://<server-lan-ip>:7860` when the host/container network and firewall permit it. There is no Caddy reverse proxy, HTTPS termination, or built-in Basic Auth layer in this deployment. Restrict port 7860 to trusted LAN clients with your firewall; do not expose it directly to the public Internet.

Add human operators to the intended groups through the system's normal account-management process. `micromamba` members may use installed applications; `micromamba-admin` members may invoke the validated `sunshinecloud-admin` management entrypoint through sudo. Neither group has write access to application source or production environments.
