# Configuration

Application data is stored under `/var/lib/sunshinecloud/automatic1111`. Application source is replaceable and stored at `/apps/automatic1111`. The fresh-install named Micromamba environment is at `/opt/sunshinecloud/envs/automatic1111`; any legacy environment at the former prefix is left untouched and is not migrated.

The installed A1111 environment supports CPU, CUDA 12.6, and CUDA 12.8 PyTorch wheel sources selected through `--backend`. The manifest selects torch 2.7.1 and torchvision 0.22.1. CUDA 12.6 has been verified on a physical NVIDIA GeForce GTX 1050 Ti (compute capability 6.1), including CUDA tensor operations and successful AUTOMATIC1111 512×512 image generation. This is evidence for that tested configuration, not a guarantee for every Pascal GPU. CPU and CUDA 12.8 remain software-deployment candidates until their own end-to-end application and generation acceptance is completed. At the locked A1111 commit, upstream defaults to torch 2.1.2, torchvision 0.16.2, and CUDA 12.1, so alternate combinations require explicit compatibility testing. The selected versions, wheel source, verification status, exact Python version, uv package inventory, and Micromamba package inventory are recorded in `/var/lib/sunshinecloud/apps/automatic1111.json`.

AUTOMATIC1111 is started through its native `launch.py` environment preparation flow. SunshineCloud installs the selected PyTorch and torchvision wheels before launch; upstream checks whether both packages are already installed and only runs its default Torch installation command when one is missing or `--reinstall-torch` is requested. The pinned A1111 requirements declare Torch without a version pin, so the already-installed SunshineCloud build satisfies that requirement. The `--skip-prepare-environment` and `--skip-install` flags must not be used: they suppress upstream preparation and extension installer execution. The remaining `--skip-torch-cuda-test` flag avoids making a physical CUDA device mandatory for CPU deployments; SunshineCloud's backend validation handles the selected runtime separately.

The Stable Diffusion dependency remains pinned to `https://github.com/w-e-w/stablediffusion.git` at `cf1d67a6fd5ea1aa600c4df58e5b47da45f6bdbf`, under A1111's expected `repositories/stable-diffusion-stability-ai` directory. SunshineCloud prepares this checkout during installation; A1111's native preparation verifies the same pinned commit and does not need a replacement repository.

Supervisor configuration is `/etc/supervisor/conf.d/sunshinecloud-automatic1111.conf`.

AUTOMATIC1111 is launched with `--listen` and binds to `0.0.0.0:7860`. The framework health check connects through `127.0.0.1:7860`, while LAN clients can use `http://<server-lan-ip>:7860` when routing and firewall rules permit. Direct access does not include the previous Caddy HTTPS or Basic Auth layer; restrict the port to trusted clients.

The WebUI process explicitly uses Debian system CA certificates through `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt` and `SSL_CERT_DIR=/etc/ssl/certs`. The core package depends on `ca-certificates`. This keeps normal TLS certificate verification enabled for Extensions and other HTTPS requests. Do not disable certificate verification; environments using TLS-inspecting proxies must install their trusted root CA into Debian system trust.

The WebUI also starts with `--api` and `--enable-insecure-extension-access` to enable API access and extension management. Extension installation executes third-party code. Because the service listens on `0.0.0.0`, port 7860 must be restricted to trusted LAN clients and must not be exposed directly to the public internet.


## Installation and operation logs

Administrative installation, first-launch deployment, and upgrade operations write a separate persistent transcript to `/var/log/sunshinecloud/operations/`. Each transcript records the operation metadata, invoked command lines, working directories, command output, exit codes, and the final success or failure. Logs are created with root ownership and the `micromamba` group, using mode `0640`; the directory uses mode `0750`. Common inline password/token arguments and credentials embedded in HTTP(S) URLs are redacted before command lines are recorded. Environment variables are not dumped.

The WebUI process has its own Supervisor log at `/var/log/sunshinecloud/automatic1111.log`. This includes AUTOMATIC1111's native `prepare_environment()` and Extension installer output, which runs after the administrative deployment step in the supervised process.

Show the latest deployment transcript with:

```bash
sunshinecloud logs automatic1111 --operations --lines 500
```

List previous installation and upgrade transcripts with:

```bash
sunshinecloud logs automatic1111 --list-operations
```

Show the WebUI runtime log (including upstream initialization and Extension installation output) with:

```bash
sunshinecloud logs automatic1111 --lines 500
```
