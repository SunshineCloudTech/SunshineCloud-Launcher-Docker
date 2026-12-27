# SunshineCloud AI Platform — Directory Structure V1.0

**Status:** Authoritative target path policy

## Path baseline

| Concern | Existing A1111 compatibility path | V1.0 target |
|---|---|---|
| Application source | Existing legacy A1111 `/apps/automatic1111` | Fresh A1111 `/app/stable-diffusion-webui/`; Forge `/app/stable-diffusion-webui-forge/`; ComfyUI `/app/stable-diffusion-comfyui/` |
| Forge source | Not present | `/app/stable-diffusion-webui-forge/` |
| ComfyUI source | Not present | `/app/stable-diffusion-comfyui/` |
| Existing A1111 Python environment | Legacy prefix remains untouched; no migration | Do not move, rename, rebuild, or delete |
| Micromamba root prefix | `/opt/sunshinecloud/` | Base Python, `conda-meta/`, `pkgs/`, and named environments |\n| New app environments | Not present | `/opt/sunshinecloud/envs/<app>/` via `micromamba create -n <app>` |
| A1111 user data | `/var/lib/sunshinecloud/automatic1111` | Preserve exactly |
| New app user data | Not present | `/var/lib/sunshinecloud/<app>/` |
| Platform configuration | `/etc/sunshinecloud/` | `/etc/sunshinecloud/platform.json` (schema v1); app manifests under `/etc/sunshinecloud/apps/` |
| Service configuration | `/etc/supervisor/conf.d/` | Continue as Supervisor backend; managed through platform service interface |
| Platform program | `/usr/lib/sunshinecloud/` | Continue |
| Bundled runtime tools | `/usr/lib/sunshinecloud/runtime-tools/` and persistent tools under `/opt/sunshinecloud/bin/` | Continue unless a separately tested design changes it |
| Logs | `/var/log/sunshinecloud/` | Continue; separate operation and application logs |
| Operation locks | Not previously centralized | `/run/lock/sunshinecloud/<app>.lock`; root:micromamba sticky/setgid lock directory provisioned by Debian postinst and tmpfiles.d |

## Naming

Canonical application IDs are `automatic1111`, `forge`, and `comfyui`. Directory names are human-readable upstream names where specified; IDs remain stable in manifests, state records, and service names. Adapters own the mapping between ID and source directory.

## Ownership and permissions

- Platform code/configuration: root-owned; writable only by explicitly authorized administration paths.
- Application source: owned by the application deployment policy; service processes must not gain unnecessary write access.
- Root prefix and shared package cache: root/platform-managed; not writable by application service users.\n- Named application environment: owned by its matching service account/group; directories and executables are 0750, regular files 0640, with no group write, world access, or setgid. Platform Core performs provisioning and upgrades under controlled privileges.\n- Each application service identity has a dedicated home under `/home/<account>`; service accounts remain non-login by default.
- User data and models: owned by the application service identity or shared model group with explicit access mapping.
- Logs: platform-managed, with secrets redacted.
- Operation lock directory: root:micromamba, mode `3770`; lock files use group-shared mode `0660`. Application service users must belong to the `micromamba` group. The lock directory is runtime state under `/run`, not user data.
- Never broaden permissions recursively as a generic repair.

## Compatibility invariants

1. Do not rename, move, or delete existing `/apps/automatic1111`, existing `/opt/sunshinecloud/envs/automatic1111`, or `/var/lib/sunshinecloud/automatic1111` as part of routine V1.0 work. Fresh A1111 installs use `/app/stable-diffusion-webui`; if both source paths exist, fail safely.
2. Preserve existing manifest/config locations and CLI behavior unless an additive compatibility layer is tested.
3. New Forge and ComfyUI deployments must use their V1.0 source and environment paths from first install.
4. New app data is isolated in its own `/var/lib/sunshinecloud/<app>/` directory; shared model storage is a separately designed F04 concern.
5. Debian maintainer scripts must not assume every installed app is A1111.

## Micromamba policy\n\n- Root prefix: `/opt/sunshinecloud`; set `MAMBA_ROOT_PREFIX` explicitly for every non-interactive command.\n- Base environment is initialized with Python 3.13. Application Python versions remain independently pinned in their manifests.\n- Root-prefix `.condarc` enables `use_uv: true` and `always_copy: true`; each app user's `.condarc` enables both settings. Dependencies are installed through Micromamba environment YAML `pip:` sections, using its uv integration. `always_copy` prevents `chown` of an app environment from changing ownership of hardlinked files in the shared root-owned package cache.\n- `micromamba env list` and `micromamba run -n <app>` are the supported named-environment discovery/execution interface.\n\n## Migration policy

A future migration must specify source/destination, disk-space and permission checks, offline/online behavior, backup, atomicity, rollback, interruption recovery, symlink policy, service downtime, and a test proving old and new data equivalence. ADR-002 explicitly authorizes no existing-environment migration. No migration is implied by this document.
