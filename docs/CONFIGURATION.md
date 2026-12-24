# Configuration

Application data is stored under `/var/lib/sunshinecloud/automatic1111`. Application source is replaceable and stored at `/apps/automatic1111`. The per-application micromamba environment is at `/opt/sunshinecloud/runtimes/environments/automatic1111`.

The installed A1111 environment uses the CPU or CUDA 12.8 PyTorch wheel source selected through `--backend`. The manifest currently selects torch 2.7.1 and torchvision 0.22.1; official CPython 3.10 amd64 wheels are published on both indexes. This combination is explicitly **unverified for AUTOMATIC1111 v1.10.1**: at the locked commit, upstream defaults to torch 2.1.2, torchvision 0.16.2, and CUDA 12.1. Do not treat the newer candidate as a supported combination until startup and generation tests pass. The selected versions, wheel source, verification status, exact Python version, `uv pip freeze` output, and micromamba package inventory are recorded in `/var/lib/sunshinecloud/apps/automatic1111.json`.

`launch.py` is invoked with `--skip-prepare-environment` so the running service cannot install packages or clone repositories. Pinned upstream repositories and the fixed CLIP dependency are prepared during installation.

Supervisor configuration is `/etc/supervisor/conf.d/sunshinecloud-automatic1111.conf`.

AUTOMATIC1111 is launched with `--listen` and binds to `0.0.0.0:7860`. The framework health check connects through `127.0.0.1:7860`, while LAN clients can use `http://<server-lan-ip>:7860` when routing and firewall rules permit. Direct access does not include the previous Caddy HTTPS or Basic Auth layer; restrict the port to trusted clients.


The WebUI process explicitly uses Debian system CA certificates through `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt` and `SSL_CERT_DIR=/etc/ssl/certs`. The core package depends on `ca-certificates`. This keeps normal TLS certificate verification enabled for Extensions and other HTTPS requests. Do not disable certificate verification; environments using TLS-inspecting proxies must install their trusted root CA into Debian system trust.

The WebUI also starts with `--api` and `--enable-insecure-extension-access` to enable API access and extension management. Extension installation executes third-party code. Because the service listens on `0.0.0.0`, port 7860 must be restricted to trusted LAN clients and must not be exposed directly to the public internet.
