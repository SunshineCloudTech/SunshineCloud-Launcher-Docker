# Installation

SunshineCloud provides separate official installer entrypoints for Ubuntu and Debian. Run the matching script from the root of a complete source checkout located under a user-writable parent directory, as a normal user with sudo access.

## Supported platforms

| Installer | Supported releases | Architecture |
| --- | --- | --- |
| `scripts/install-ubuntu.sh` | Ubuntu 24.04, 26.04 | amd64 |
| `scripts/install-debian.sh` | Debian 12, 13 | amd64 |

## Install the core framework

Ubuntu:

```bash
./scripts/install-ubuntu.sh
```

Debian:

```bash
./scripts/install-debian.sh
```

The default operation installs or upgrades only `sunshinecloud-core`. The script installs build dependencies, checks the declared Debian build dependencies, and runs the standard `dpkg-buildpackage -us -uc -b` flow. The `debian/rules` build hook stages the pinned micromamba and uv binaries into the package. Before installing the package, the script verifies the package payload manifest, executable bits, versions, and SHA-256 digests.

The local package is installed with APT, which performs an in-place install/upgrade. If no Caddy provider is installed, the installer uses an available APT candidate or configures the official Caddy stable repository when no candidate exists. An already-installed Caddy package is left unchanged. The installer does not run `apt remove`, `apt purge`, or `dpkg --purge`. It does not delete `/opt/sunshinecloud/bin`, application environments, models, outputs, or configuration. The post-install Runtime check is idempotent and uses the binaries bundled in the installed package; it does not download moving upstream releases.

## Install AUTOMATIC1111

Install with the CPU backend:

```bash
./scripts/install-ubuntu.sh --with-automatic1111
# or
./scripts/install-debian.sh --backend cpu
```

To install the CUDA 12.8 PyTorch backend:

```bash
./scripts/install-ubuntu.sh --backend cuda-12.8
# or
./scripts/install-debian.sh --backend cuda-12.8
```

This installs the CUDA-enabled software stack and deliberately does **not** require a GPU, NVIDIA driver, `nvidia-smi`, or container GPU passthrough on the installation/build host. This allows package installation and Docker image construction on ordinary CPU-only CI runners. SunshineCloud does not install, update, downgrade, or remove NVIDIA drivers, DKMS packages, or kernel modules.

GPU access is a runtime requirement, not an installation requirement. On deployment, the host must provide a compatible NVIDIA driver and, for containers, the NVIDIA Container Toolkit/device and driver-library injection. Run `sunshinecloud-doctor` inside the deployed environment to perform a real CUDA tensor operation and report whether the installed CUDA backend can access the GPU. A missing GPU is reported as a runtime diagnostic and does not invalidate the installed software environment. Application installation is invoked only through `sudo sunshinecloud-admin install`; the regular service lifecycle remains controlled by the SunshineCloud CLI.

AUTOMATIC1111 does not bundle or automatically download a Stable Diffusion checkpoint. If no model is present, installation still completes and the service remains stopped rather than reporting a failed Python/runtime installation. Put a trusted `.safetensors` model (preferred) or trusted `.ckpt` model in:

```text
/var/lib/sunshinecloud/automatic1111/models/Stable-diffusion/
```

Then start the service with `sudo sunshinecloud-start automatic1111`. Legacy `.ckpt` files use pickle-based loading; only use files from sources you trust.

The application listens only on `127.0.0.1:7860`. Caddy listens on HTTPS port 8443 and uses its Internal CA by default. After the first Caddy start, copy its root certificate from the server to each authorized client over a trusted administrative channel:

```bash
sudo install -m 0644 \
  /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt \
  /usr/local/share/ca-certificates/sunshinecloud-caddy-root.crt
sudo update-ca-certificates
```

For Firefox or another browser with its own trust store, import that root as a trusted certificate authority using the browser's certificate settings. Do not expose the root certificate over the public WebUI endpoint. The login credential is stored root-only at `/etc/sunshinecloud/caddy/automatic1111.credentials`; obtain it locally with `sudo cat` and distribute it only to authorized LAN users.

Add human operators to the intended groups through the system's normal account-management process. `micromamba` members may use installed applications; `micromamba-admin` members may invoke the validated `sunshinecloud-admin` management entrypoint through sudo. Neither group has write access to application source or production environments.
