# Configuration

Application data is stored under `/var/lib/sunshinecloud/automatic1111`. Application source is replaceable and stored at `/apps/automatic1111`. The per-application micromamba environment is at `/opt/sunshinecloud/runtimes/environments/automatic1111`.

The installed A1111 environment uses CPU or CUDA 12.8 PyTorch wheel sources selected through `--backend`. The PyTorch combination is recorded in `/var/lib/sunshinecloud/apps/automatic1111.json`.

Supervisor configuration is `/etc/supervisor/conf.d/sunshinecloud-automatic1111.conf`.

Caddy configuration is `/etc/caddy/conf.d/sunshinecloud-automatic1111.caddy`. It enables HTTPS and basic authentication. The randomly generated credential is stored mode 0600 at `/var/lib/sunshinecloud/caddy/automatic1111.txt`.
