# Operations

## Lifecycle

```bash
sunshinecloud-start automatic1111
sunshinecloud-stop automatic1111
sunshinecloud-restart automatic1111
sunshinecloud-status automatic1111
sunshinecloud-logs automatic1111 --lines 200
```

`sudo sunshinecloud-admin launch <app>` installs and initializes an application when needed. Regular `sunshinecloud-launch <app>` and `sunshinecloud-start <app>` only start an installed application; they never install dependencies.

`sunshinecloud-install` is idempotent for an already installed matching version. It refuses to replace a different source or environment; use `sunshinecloud-upgrade` for replacement. Upgrade stops a running service, prepares the new source and environment, validates both service configurations, activates the app, and waits up to 120 seconds for a healthy HTTP response before it removes backups. On failure it restores the source, environment, install record, service configurations, and prior running/stopped state. A failed rollback reports the component that could not be restored. If no user checkpoint exists, the software installation still completes and the service remains stopped; add a trusted model under `/var/lib/sunshinecloud/automatic1111/models/Stable-diffusion/` before starting or restarting it.

## Upgrade

Run:

```bash
sudo sunshinecloud-admin upgrade automatic1111 --backend cpu
```

The AUTOMATIC1111 v1.10.1 Stable Diffusion dependency is pinned to commit `cf1d67a6fd5ea1aa600c4df58e5b47da45f6bdbf` from `https://github.com/w-e-w/stablediffusion.git`. The adapter validates that exact commit during installation, and the launch environment passes the same repository URL and commit to AUTOMATIC1111 so startup cannot fall back to the unavailable Stability-AI URL or a floating branch.

OpenAI CLIP is built with PEP 517 isolation intact. Its manifest entry constrains only that build to `setuptools==80.9.0`; that version was verified to provide `pkg_resources`, while setuptools 82.0.0 does not. Other application packages retain uv's normal isolated build dependency resolution. The selected backend's PyTorch wheels are installed before application requirements, preventing transitive dependencies such as `open-clip-torch` from selecting an unrelated PyTorch release.

Persistent models, outputs, and configuration remain in `/var/lib/sunshinecloud/automatic1111`.

During source replacement, tracked upstream files are taken from the pinned commit. The only existing application-root paths automatically migrated are `models/`, `outputs/`, `embeddings/`, `extensions/`, `config/`, `config.json`, `ui-config.json`, and `styles.csv`. Untracked or ignored files outside that allowlist, or collisions with existing persistent data, abort the operation with paths to review; move or manually merge them before retrying. Files in pinned component repositories are never migrated automatically and block replacement if modified, untracked, or ignored.

`sunshinecloud-status` and `sunshinecloud-doctor` report `not-installed`, `incomplete`, `installed`, `stopped`, `running`, or `unhealthy` plus missing-component details. These checks inspect local files, package metadata, the Python environment, Supervisor state, and the local HTTP health endpoint; they do not resolve or install dependencies or access the network.

## Uninstall

Normal uninstall preserves application data:

```bash
sudo sunshinecloud-admin uninstall automatic1111
```

To delete persistent data, use the explicit confirmation option:

```bash
sudo sunshinecloud-admin uninstall automatic1111 --purge-data
```


## Supervisor service manager compatibility

When Supervisor is not reachable, SunshineCloud detects the init system actually running as PID 1. OpenRC hosts use `rc-service supervisor start`; SysVinit hosts use `service supervisor start` when the traditional `/etc/init.d/supervisor` script is present. OpenRC is preferred when its own init process is PID 1, including when it manages a SysV-compatible service script. SunshineCloud does not support or invoke systemd. It waits for the Supervisor RPC endpoint before applying program changes. In containers without OpenRC or SysVinit, SunshineCloud does not daemonize Supervisor itself: configuration is validated and written, and the container entrypoint remains responsible for starting the foreground `supervisord` process.
