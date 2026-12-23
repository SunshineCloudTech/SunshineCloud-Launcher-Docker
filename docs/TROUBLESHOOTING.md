# Troubleshooting

Run:

```bash
sunshinecloud-doctor
sunshinecloud-status automatic1111
sunshinecloud-logs automatic1111 --lines 500
```

Common failures:

- **Micromamba or uv missing:** run `sudo sunshinecloud-admin init-runtime` to restore and verify the tools from the installed package payload. This command does not download upstream binaries; reinstall the SunshineCloud package if its `/usr/lib/sunshinecloud/runtime-tools/` payload is missing.
- **CUDA mode rejected:** do not install or modify the NVIDIA driver through SunshineCloud. Verify `nvidia-smi` and GPU visibility first, or use CPU mode.
- **Supervisor configuration missing:** run `sudo sunshinecloud-admin restart automatic1111` after checking `/etc/supervisor/conf.d/sunshinecloud-automatic1111.conf`.
- **HTTPS certificate warning:** install the Caddy Internal CA root certificate in the client trust store.
- **Incomplete install:** repair the failed setup with `sudo sunshinecloud-admin install automatic1111`; persistent data remains separate.
