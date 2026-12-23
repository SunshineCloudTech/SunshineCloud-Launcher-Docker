# SunshineCloud-Launcher-Docker

SunshineCloud is a Debian AI application lifecycle framework. The first implementation manages AUTOMATIC1111 v1.10.1 at the fixed upstream commit documented in `src/sunshinecloud/manifests/automatic1111.json`.

## System layout

- `/opt/sunshinecloud/bin/micromamba` and `uv`: persistent shared framework tools, installed from the package-bundled, checksum-pinned payload under `/usr/lib/sunshinecloud/runtime-tools/`.
- `/opt/sunshinecloud/runtimes/environments/<app>`: per-application micromamba environment.
- `/apps/<app>`: replaceable application source.
- `/var/lib/sunshinecloud/<app>`: persistent application data.
- `/etc/supervisor/conf.d/sunshinecloud-<app>.conf`: Supervisor service.
- `/etc/caddy/conf.d/sunshinecloud-<app>.caddy`: HTTPS proxy configuration.

The NVIDIA driver is not installed or modified. CPU mode does not require NVIDIA. GPU mode requires a preinstalled driver and working `nvidia-smi`.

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

## Installation

```bash
python3 tools/vendor_runtime_tools.py
dpkg-buildpackage -us -uc -b
sudo apt install ./sunshinecloud-core_*.deb
sudo sunshinecloud-admin install automatic1111 --backend cpu
```
