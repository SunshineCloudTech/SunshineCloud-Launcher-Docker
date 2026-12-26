# SunshineCloud AI Platform — Directory Structure V1.0

**Status:** Authoritative target path policy

## Path baseline

| Concern | Existing A1111 compatibility path | V1.0 target |
|---|---|---|
| Application source | `/apps/automatic1111` | `/app/stable-diffusion-webui/` |
| Forge source | Not present | `/app/stable-diffusion-webui-forge/` |
| ComfyUI source | Not present | `/app/stable-diffusion-comfyui/` |
| A1111 Python environment | `/opt/sunshinecloud/runtimes/environments/automatic1111` | Preserve exactly; no forced move |
| New app environments | Not present | `/opt/sunshinecloud/environments/<app>/` |
| A1111 user data | `/var/lib/sunshinecloud/automatic1111` | Preserve exactly |
| New app user data | Not present | `/var/lib/sunshinecloud/<app>/` |
| Platform configuration | `/etc/sunshinecloud/` | `/etc/sunshinecloud/platform.json` (schema v1); app manifests under `/etc/sunshinecloud/apps/` |
| Service configuration | `/etc/supervisor/conf.d/` | Continue as Supervisor backend; managed through platform service interface |
| Platform program | `/usr/lib/sunshinecloud/` | Continue |
| Bundled runtime tools | `/usr/lib/sunshinecloud/runtime-tools/` and persistent tools under `/opt/sunshinecloud/bin/` | Continue unless a separately tested design changes it |
| Logs | `/var/log/sunshinecloud/` | Continue; separate operation and application logs |\n| Operation locks | Not previously centralized | `/run/lock/sunshinecloud/<app>.lock`; root:micromamba sticky/setgid lock directory provisioned by Debian postinst and tmpfiles.d |

## Naming

Canonical application IDs are `automatic1111`, `forge`, and `comfyui`. Directory names are human-readable upstream names where specified; IDs remain stable in manifests, state records, and service names. Adapters own the mapping between ID and source directory.

## Ownership and permissions

- Platform code/configuration: root-owned; writable only by explicitly authorized administration paths.
- Application source: owned by the application deployment policy; service processes must not gain unnecessary write access.
- Runtime: owned by the platform/runtime owner and application service group according to declared policy; service user must be able to execute/read required files.
- User data and models: owned by the application service identity or shared model group with explicit access mapping.
- Logs: platform-managed, with secrets redacted.\n- Operation lock directory: root:micromamba, mode `3770`; lock files use group-shared mode `0660`. Application service users must belong to the `micromamba` group. The lock directory is runtime state under `/run`, not user data.
- Never broaden permissions recursively as a generic repair.

## Compatibility invariants

1. Do not rename, move, or delete `/apps/automatic1111`, `/opt/sunshinecloud/runtimes/environments/automatic1111`, or `/var/lib/sunshinecloud/automatic1111` as part of routine V1.0 work.
2. Preserve existing manifest/config locations and CLI behavior unless an additive compatibility layer is tested.
3. New Forge and ComfyUI deployments must use their V1.0 source and environment paths from first install.
4. New app data is isolated in its own `/var/lib/sunshinecloud/<app>/` directory; shared model storage is a separately designed F04 concern.
5. Debian maintainer scripts must not assume every installed app is A1111.

## Migration policy

A future migration must specify source/destination, disk-space and permission checks, offline/online behavior, backup, atomicity, rollback, interruption recovery, symlink policy, service downtime, and a test proving old and new data equivalence. No migration is implied by this document.
