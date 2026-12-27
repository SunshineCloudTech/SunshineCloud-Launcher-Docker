# SunshineCloud AI Platform — CLI Contract V1.0

This document defines the V1.0 command surface. Pre-V1.0 command aliases and argument compatibility are not guaranteed.

## Commands

| Command | Purpose | Authorization |
|---|---|---|
| `sunshinecloud list` | List registered applications | Read-only |
| `sunshinecloud version` | Print platform version | Read-only |
| `sunshinecloud doctor` | Platform, runtime, application and hardware diagnostics | Read-only |
| `sunshinecloud launch <app> [--backend <id>] [--model <id>]` | Install when absent (including model preload); otherwise start | Administrator if absent or changing model; application access for normal start |
| `sunshinecloud install <app> [--backend <id>] [--model <id>]` | Install an application and preload its manifest-selected model | Administrator |
| `sunshinecloud upgrade <app> [--backend <id>]` | Upgrade application source/runtime | Administrator |
| `sunshinecloud start <app>` | Start application service | Application access |
| `sunshinecloud stop <app>` | Stop application service | Application access |
| `sunshinecloud restart <app>` | Restart application service | Application access |
| `sunshinecloud status <app>` | Read service state | Application access |
| `sunshinecloud logs <app> [--lines N]` | Read application logs | Application access |
| `sunshinecloud logs <app> --operations` | Read latest administrative operation record | Application access |
| `sunshinecloud logs <app> --list-operations` | List operation records | Application access |
| `sunshinecloud reconfigure <app>` | Reconcile service configuration | Administrator |
| `sunshinecloud uninstall <app> [--purge-data]` | Uninstall; purge requires typed confirmation | Administrator |
| `sunshinecloud health <app>` | Readiness check | Application access |
| `sunshinecloud init-runtime` | Restore/verify required Micromamba and uv | Administrator |


## Authorization model

- Administrator commands require effective UID 0. Packaged sudoers policy restricts administrative entry points to the configured administrator group.
- Application operations require membership in `micromamba` or `micromamba-admin`, unless invoked by root.
- `launch` checks installation state: first-time installation requires administrator privileges; starting an installed application requires application access. An explicit `--backend` on an installed app must match its recorded backend; changing backend uses the administrator install/upgrade flow. Supplying `--model` changes the preload selection and requires administrator privileges.
- `install` and `upgrade` preserve the recorded backend when `--backend` is omitted; an explicitly supplied backend requests a backend change.
- CUDA software installation and model preload do not require a visible GPU. Starting/restarting a CUDA-backed service requires a compatible visible GPU; otherwise service start is deferred with a clear error. Supervisor's per-process wrapper repeats model and hardware preflight on every automatic restart.
- The shared `authorize_command` boundary enforces the matrix. Unknown commands fail closed.
- Install/first-time launch preloads the manifest default model for all adapters; `--model` selects a declared preset. There is no standalone model-download command.
- Normal uninstall preserves persistent data and the shared model reference. `--purge-data` requires explicit typed confirmation and releases the app's model reference; shared model bytes remain in the shared store and are not automatically deleted.

## Exit and error reporting

- Exit code 0: command completed successfully.
- Exit code 1: runtime, authorization, configuration or operation failure.
- Exit code 2: command usage/argument error.
- Runtime errors are logged with stable machine-readable codes such as `permission_denied`, `unsupported_application`, `configuration_error` and `operation_failed`.
- Credential-bearing arguments and secrets are redacted from operation logs.

## Configuration

The optional `/etc/sunshinecloud/platform.json` uses required `schema_version: 1`. Application settings can enable/disable an app and choose its default compute backend. Missing configuration uses safe defaults; malformed, unknown-version or unknown-field configuration is rejected.
