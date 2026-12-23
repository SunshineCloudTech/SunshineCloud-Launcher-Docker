# SunshineCloud-Launcher-Docker

SunshineCloud is a Debian AI application lifecycle framework. The first implementation manages AUTOMATIC1111 v1.10.1 at the fixed upstream commit documented in `src/sunshinecloud/manifests/automatic1111.json`.

## System layout

- `/opt/sunshinecloud/bin/micromamba` and `uv`: shared framework tools.
- `/opt/sunshinecloud/runtimes/environments/<app>`: per-application micromamba environment.
- `/apps/<app>`: replaceable application source.
- `/var/lib/sunshinecloud/<app>`: persistent application data.
- `/etc/supervisor/conf.d/sunshinecloud-<app>.conf`: Supervisor service.
- `/etc/caddy/conf.d/sunshinecloud-<app>.caddy`: HTTPS proxy configuration.

The NVIDIA driver is not installed or modified. CPU mode does not require NVIDIA. GPU mode requires a preinstalled driver and working `nvidia-smi`.

## Core commands

```bash
sunshinecloud-init-runtime
sunshinecloud-launch automatic1111 --backend cpu
sunshinecloud-launch automatic1111 --backend cuda-12.8
sunshinecloud-start automatic1111
sunshinecloud-stop automatic1111
sunshinecloud-restart automatic1111
sunshinecloud-status automatic1111
sunshinecloud-logs automatic1111
sunshinecloud-doctor
sunshinecloud-list
sunshinecloud-version
```

`launch` creates the environment on the first run. `start` only starts an already installed application and does not install or upgrade dependencies.

## Installation

```bash
dpkg-buildpackage -us -uc -b
sudo apt install ./sunshinecloud-core_*.deb
sudo sunshinecloud-init-runtime
sudo sunshinecloud-launch automatic1111 --backend cpu
```
