# SunshineCloud-Launcher-Docker

SunshineCloud is a Debian AI application lifecycle framework. The first implementation manages AUTOMATIC1111 v1.10.1 at the fixed upstream commit documented in `src/sunshinecloud/manifests/automatic1111.json`.

## System layout

- `/opt/sunshinecloud/bin/micromamba` and `uv`: persistent shared framework tools, installed from the package-bundled, checksum-pinned payload under `/usr/lib/sunshinecloud/runtime-tools/`.
- `/opt/sunshinecloud/runtimes/environments/<app>`: per-application micromamba environment.
- `/apps/<app>`: replaceable application source.
- `/var/lib/sunshinecloud/<app>`: persistent application data.
- `/etc/supervisor/conf.d/sunshinecloud-<app>.conf`: Supervisor service.
- `/etc/caddy/conf.d/sunshinecloud-<app>.caddy`: HTTPS proxy configuration.

The NVIDIA driver is not installed, updated, or modified. Selecting the CUDA backend installs and validates the CUDA-enabled PyTorch software stack without requiring a GPU on the installation host. GPU access is checked separately at runtime; a container must be started with compatible NVIDIA Container Toolkit/device and driver-library injection.

## Official installation scripts

Run the matching installer from a complete source checkout located under a directory writable by the installing user, as a normal user with sudo access. The script builds the Debian package using the standard `debian/rules` hook, verifies the bundled micromamba/uv assets, and installs or upgrades the package in place.

Ubuntu 24.04/26.04 (amd64):

```bash
./scripts/install-ubuntu.sh
# Also install AUTOMATIC1111 with CPU backend:
./scripts/install-ubuntu.sh --with-automatic1111
# Or use an already-installed NVIDIA driver:
./scripts/install-ubuntu.sh --backend cuda-12.8
```

Debian 12/13 (amd64):

```bash
./scripts/install-debian.sh
./scripts/install-debian.sh --backend cpu
```

The default is core-only; the application is installed only when `--with-automatic1111` or `--backend` is supplied. If no Caddy provider is installed, the installer uses an available APT candidate or configures the official Caddy stable repository when no candidate exists. An already-installed Caddy package is left unchanged. The installer does not purge the previous package, delete user data, download models, or install/modify NVIDIA drivers. It builds from the checked-out source tree and therefore requires network access for APT and the pinned build-time Runtime assets.

## Core commands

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
