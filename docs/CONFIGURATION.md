# Configuration

AUTOMATIC1111 data is stored under `/var/lib/sunshinecloud/automatic1111`; its fresh-install source is `/app/stable-diffusion-webui`, and its Micromamba named environment is `/opt/sunshinecloud/envs/automatic1111`. Forge uses `/app/stable-diffusion-webui-forge`, `/var/lib/sunshinecloud/forge`, and `/opt/sunshinecloud/envs/forge`; ComfyUI uses `/app/stable-diffusion-comfyui`, `/var/lib/sunshinecloud/comfyui`, and `/opt/sunshinecloud/envs/comfyui`. Existing legacy A1111 installations at `/apps/automatic1111` are preserved and are not silently moved or deleted.

All three adapters declare CPU, CUDA 12.6, CUDA 12.8, and CUDA 13.0 backends. The current official PyTorch candidate family is torch 2.11.0, torchvision 0.26.0, and torchaudio 2.11.0; A1111/Forge use CPython 3.10 (cp310), and ComfyUI uses CPython 3.13 (cp313). These pins remain unverified until the latest exact-head package, installer, family/ABI, and 12-combination deployment workflows pass. A previous A1111 torch 2.7.1+cu126 test ran on a GTX 1050 Ti (compute capability 6.1), including CUDA tensor operations and 512×512 image generation; this historical result does not validate the new 2.11.0 candidate. Hosted CI wheel/import/metadata checks do not prove physical GPU tensor execution or model inference. The selected versions, wheel source, verification status, Python version, uv package inventory, and Micromamba package inventory are recorded in `/var/lib/sunshinecloud/apps/automatic1111.json`.

## Application runtime layout

| Application | Source | Micromamba environment | User data | Service account | Python ABI | Default port |
|---|---|---|---|---|---|---:|
| AUTOMATIC1111 | `/app/stable-diffusion-webui` | `/opt/sunshinecloud/envs/automatic1111` | `/var/lib/sunshinecloud/automatic1111` | `sdwebui` | `cp310` | 7860 |
| Forge | `/app/stable-diffusion-webui-forge` | `/opt/sunshinecloud/envs/forge` | `/var/lib/sunshinecloud/forge` | `forge` | `cp310` | 7861 |
| ComfyUI | `/app/stable-diffusion-comfyui` | `/opt/sunshinecloud/envs/comfyui` | `/var/lib/sunshinecloud/comfyui` | `comfyui` | `cp313` | 8188 |

The shared Micromamba root prefix is `/opt/sunshinecloud`. Micromamba is the only environment lifecycle manager; native `use_uv` handles YAML `pip:` requirements. For PyTorch installation, the official PyTorch wheel index is primary (`UV_INDEX`) and official PyPI is fallback (`UV_DEFAULT_INDEX=https://pypi.org/simple`). No mirror or proxy index is configured. Driver compatibility and compute-capability policy are tracked in Issue #109 and must not be inferred from wheel installation alone.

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
