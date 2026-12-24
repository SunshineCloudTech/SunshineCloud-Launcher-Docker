# Troubleshooting

Run:

```bash
sunshinecloud-doctor
sunshinecloud-status automatic1111
sunshinecloud-logs automatic1111 --lines 500
```

Common failures:

- **Micromamba or uv missing:** run `sudo sunshinecloud-admin init-runtime` to restore and verify the tools from the installed package payload. This command does not download upstream binaries; reinstall the SunshineCloud package if its `/usr/lib/sunshinecloud/runtime-tools/` payload is missing.
- **CUDA backend installed but GPU unavailable:** this is a runtime/deployment issue, not an installation failure. Check that the host has a compatible NVIDIA driver and that the container was started with NVIDIA Container Toolkit GPU/device and driver-library injection. Run `sunshinecloud-doctor` inside the deployed environment; it reports host-level `nvidia-smi` visibility separately from an actual PyTorch CUDA tensor smoke test. Do not install a Linux NVIDIA driver inside WSL2 or a container, and do not treat the `nvidia-smi` CUDA Version field as proof that the PyTorch CUDA runtime works.
- **WebUI unavailable on the LAN:** verify that the service is running, that TCP port 7860 is allowed by the host firewall, and that container networking publishes the port when applicable. The WebUI binds to `0.0.0.0:7860` without the previous Caddy HTTPS or Basic Auth layer; restrict access to trusted LAN clients.
- **Supervisor configuration missing:** run `sudo sunshinecloud-admin restart automatic1111` after checking `/etc/supervisor/conf.d/sunshinecloud-automatic1111.conf`.
- **No Stable Diffusion checkpoint:** the framework can be installed without a model, but AUTOMATIC1111 remains stopped until a trusted `.safetensors` or `.ckpt` file is placed in `/var/lib/sunshinecloud/automatic1111/models/Stable-diffusion/`. Then run `sudo sunshinecloud-start automatic1111`. Prefer `.safetensors`; only load pickle-based `.ckpt` files from trusted sources.
- **PyTorch 2.6+ checkpoint `UnpicklingError`:** the pinned AUTOMATIC1111 source is patched to pass `weights_only=False` to the underlying loader only after its restricted unpickler has validated the checkpoint. Do not disable safe unpickling to work around a failed validation.
- **Incomplete install:** repair the failed setup with `sudo sunshinecloud-admin install automatic1111`; persistent data remains separate.
