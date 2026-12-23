# Installation

SunshineCloud supports Debian 12 and Debian 13 on amd64.

1. Install the package and system dependencies.
2. Initialize the shared micromamba and uv tools.
3. Install AUTOMATIC1111 with the selected compute backend.

```bash
sudo apt update
sudo apt install ./sunshinecloud-core_*.deb
sudo sunshinecloud-init-runtime
sudo sunshinecloud-launch automatic1111 --backend cpu
```

For NVIDIA GPU mode, install and configure the NVIDIA driver before SunshineCloud. SunshineCloud will refuse GPU installation if `nvidia-smi` is unavailable or no GPU is detected.

```bash
sudo sunshinecloud-launch automatic1111 --backend cuda-12.8
```

The application listens only on `127.0.0.1:7860`. Caddy listens on HTTPS port 8443 and uses its Internal CA by default. Trust the Caddy root certificate on each LAN client.
