# ADR-002 — Micromamba root prefix, named environments, and native uv integration

- **Status:** Accepted
- **Date:** 2026-12-27
- **Scope:** Fresh installations and future provisioning; no migration of existing environments.

## Context

The platform previously used per-application prefix paths outside Micromamba's default named-environment search directory and invoked a separately bundled `uv pip` executable for dependency installation. This made normal Micromamba discovery and manual workflows unnecessarily different from standard Micromamba usage.

The product owner selected the standard Micromamba root-prefix layout and the native `use_uv` integration documented in [mamba-org/mamba#4062](https://github.com/mamba-org/mamba/issues/4062).

## Decision

Use one root prefix:

```text
/opt/sunshinecloud/
├── bin/
│   └── micromamba
├── conda-meta/        # populated Base environment metadata
├── pkgs/              # shared, platform-managed package cache
└── envs/
    ├── automatic1111/
    ├── forge/
    └── comfyui/
```

1. Set `MAMBA_ROOT_PREFIX=/opt/sunshinecloud` for every Core/CLI/Supervisor-side Micromamba invocation, and prepend `/opt/sunshinecloud/bin` to that child process's `PATH` so Micromamba can resolve the release-bundled `uv` executable for its native `use_uv` integration. For backend-specific PyTorch installation, set `UV_INDEX` to the selected official PyTorch wheel index (primary) and `UV_DEFAULT_INDEX=https://pypi.org/simple` (official PyPI fallback); never reverse the priority or place `--index-url`/index URLs in a Micromamba YAML `pip:` requirement list. Use documented uv variables/config for package options: `UV_BUILD_CONSTRAINT` for build constraints, `UV_CONFIG_FILE` with `[pip] no-deps = true` for no-deps installs, and `UV_NO_INDEX`/`UV_FIND_LINKS` for a local wheelhouse.
2. Keep Micromamba Base intentionally empty. Micromamba is a standalone executable and does not require Base Python or pip. Preserve any legacy Base Python found during an upgrade without modifying or using it; all application Python/pip packages belong only in named app environments.
3. Create application environments using `micromamba create -n <app>`; their canonical paths are `/opt/sunshinecloud/envs/<app>`.
4. Enable native uv-backed pip installation through root-prefix configuration `use_uv: true`. Python requirements are submitted through Micromamba environment YAML `pip:` sections; do not bypass this with a separate `uv pip install` implementation.
5. Use Micromamba 2.5.0 or newer for native uv package inventory support (the fix is included in the bundled 2.10.0 release). Verify Python distribution metadata and Micromamba's integrated inventory; neither should be replaced by assumptions from a single package database.
6. Each application has a dedicated Linux service identity and home directory under `/home/<account>`. Service identities remain non-login by default. The installer pre-creates each private `.condarc`, then sets `use_uv: true` and `always_copy: true` in that user's scope. Micromamba shell initialization runs as root with the service account's `HOME` so it can safely create the shared root-prefix hook under `/opt/sunshinecloud/etc/profile.d` and the user's `.bashrc`; the `.bashrc` is returned to the app owner. App-owned environment directories/executables are mode 0750 and regular files 0640; group write, world access, and setgid are prohibited.
7. Each named application environment is owned by its application service account with restrictive permissions. The root prefix and shared package cache remain platform-managed; application service accounts do not get arbitrary write access to shared cache. `always_copy: true` prevents environment files from sharing hardlinked inodes with the root-owned cache before ownership is changed.
8. Core and Supervisor must not depend on interactive shell initialization files; they set the root prefix explicitly.

## Transaction and safety constraints

- Named environments are created at their canonical prefix. Do not create a populated environment at a temporary prefix and rename it: Conda environments may contain absolute-prefix metadata and scripts.
- For replacement, move an existing environment to a protected backup outside `envs/`, create the named environment at its canonical path, and restore the backup on failure. Preserve recovery backups if rollback itself fails.
- No existing environment migration is authorized or included in this decision. Do not move, rename, rebuild, or delete existing environments or user data.
- Upstream bootstrap must not override the platform-selected torch/torchvision/torchaudio family.
- No `uv venv`; Micromamba remains the sole environment lifecycle manager.

## Consequences

- `micromamba env list` and `micromamba run -n <app>` become the standard discovery and execution interface.
- Python package installation uses Micromamba's native uv integration; YAML `pip:` entries contain package requirements only, never arbitrary CLI flags. PyTorch index selection is `UV_INDEX` primary and official PyPI is `UV_DEFAULT_INDEX` fallback. Build constraints, no-deps, and wheelhouse options use documented uv environment variables/configuration. Micromamba 2.5.0+ includes uv package inventory support; the bundled version is 2.10.0. No mirror or Proxy Index is configured.
- Empty Base, root-prefix config, named environment paths, user homes, ownership, permissions, backup/rollback, and exact-head integration tests become mandatory installer acceptance criteria.

## Evidence and implementation tracking

- Implementation task: [Issue #102](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/issues/102)
- PyTorch application compatibility harness correction is separately tracked under [Issue #101](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/issues/101).
