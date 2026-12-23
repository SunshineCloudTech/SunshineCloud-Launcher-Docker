# Installation

SunshineCloud supports Debian 12 and Debian 13 on amd64.

1. Build the package with its pinned micromamba and uv tools, or install the published package.
2. Install AUTOMATIC1111 with the selected compute backend. The package installs the shared tools automatically; no first-run tool download is required.

```bash
sudo apt update
sudo apt install ./sunshinecloud-core_*.deb
sudo sunshinecloud-admin install automatic1111 --backend cpu
```

To rebuild the Debian package from source, first fetch and verify the pinned tool artifacts, then build:

```bash
python3 tools/vendor_runtime_tools.py
dpkg-buildpackage -us -uc -b
```

`sunshinecloud-admin init-runtime` remains available as an idempotent repair/verification command. It uses the binaries bundled in the installed package and does not download moving upstream releases.

For NVIDIA GPU mode, install and configure the NVIDIA driver before SunshineCloud. SunshineCloud will refuse GPU installation if `nvidia-smi` is unavailable or no GPU is detected.

```bash
sudo sunshinecloud-admin install automatic1111 --backend cuda-12.8
```

The application listens only on `127.0.0.1:7860`. Caddy listens on HTTPS port 8443 and uses its Internal CA by default. After the first Caddy start, copy its root certificate from the server to each authorized client over a trusted administrative channel:

```bash
sudo install -m 0644 \
  /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt \
  /usr/local/share/ca-certificates/sunshinecloud-caddy-root.crt
sudo update-ca-certificates
```

For Firefox or another browser with its own trust store, import that root as a trusted certificate authority using the browser's certificate settings. Do not expose the root certificate over the public WebUI endpoint. The login credential is stored root-only at `/etc/sunshinecloud/caddy/automatic1111.credentials`; obtain it locally with `sudo cat` and distribute it only to authorized LAN users.

Add human operators to the intended groups through the system's normal account-management process. `micromamba` members may use installed applications; `micromamba-admin` members may invoke the validated `sunshinecloud-admin` management entrypoint through sudo. Neither group has write access to application source or production environments.
