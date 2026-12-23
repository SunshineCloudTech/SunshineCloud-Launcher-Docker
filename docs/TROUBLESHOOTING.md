# Troubleshooting

Run:

```bash
sunshinecloud-doctor
sunshinecloud-status automatic1111
sunshinecloud-logs automatic1111 --lines 500
```

Common failures:

- **Micromamba or uv missing:** run `sudo sunshinecloud-init-runtime`.
- **CUDA mode rejected:** do not install or modify the NVIDIA driver through SunshineCloud. Verify `nvidia-smi` and GPU visibility first, or use CPU mode.
- **Supervisor configuration missing:** run `sudo sunshinecloud-restart automatic1111` after checking `/etc/supervisor/conf.d/sunshinecloud-automatic1111.conf`.
- **HTTPS certificate warning:** install the Caddy Internal CA root certificate in the client trust store.
- **Incomplete install:** remove only the failed application environment and rerun `sunshinecloud-launch`; persistent data remains separate.
