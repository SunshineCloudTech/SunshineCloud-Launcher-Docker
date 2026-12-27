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

1. Set `MAMBA_ROOT_PREFIX=/opt/sunshinecloud` for every Core/CLI/Supervisor-side Micromamba invocation, and prepend `/opt/sunshinecloud/bin` to that child process's `PATH` so Micromamba can resolve the release-bundled `uv` executable for its native `use_uv` integration. For backend-specific PyTorch installation, pass the official PyTorch wheel index to uv using the child-process environment variable `UV_DEFAULT_INDEX`; never place `--index-url` or its URL in a Micromamba YAML `pip:` requirement list.
2. Initialize the Base environment with a platform Python (currently 3.13) and pip. Base is a real Conda environment; it is not an application runtime.
3. Create application environments using `micromamba create -n <app>`; their canonical paths are `/opt/sunshinecloud/envs/<app>`.
4. Enable native uv-backed pip installation through root-prefix configuration `use_uv: true`. Python requirements are submitted through Micromamba environment YAML `pip:` sections; do not bypass this with a separate `uv pip install` implementation.
5. Continue to use uv's read-only package inspection where useful, while recognizing that uv-installed distributions are not Conda package records. Verify Python package metadata separately from `micromamba list`.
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
- Python package installation uses Micromamba's native uv integration; the Conda inventory alone is not a complete Python dependency inventory. PyTorch backend index selection is supplied as `UV_DEFAULT_INDEX` to the Micromamba child process, while the YAML `pip:` section contains package requirements only. The platform currently uses the built-in official PyPI/PyTorch indexes; no mirror or Proxy Index is configured.
- Base Python, root-prefix config, named environment paths, user homes, ownership, permissions, backup/rollback, and exact-head integration tests become mandatory installer acceptance criteria.

## Evidence and implementation tracking

- Implementation task: [Issue #102](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/issues/102)
- PyTorch application compatibility harness correction is separately tracked under [Issue #101](https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker/issues/101).
