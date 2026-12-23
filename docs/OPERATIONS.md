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

`sunshinecloud-install` is idempotent for an already installed matching version. It refuses to replace a different source or environment; use `sunshinecloud-upgrade` for replacement. Upgrade stops a running service, prepares the new source and environment, validates both service configurations, activates the app, and waits up to 120 seconds for a healthy HTTP response before it removes backups. On failure it restores the source, environment, install record, service configurations, and prior running/stopped state. A failed rollback reports the component that could not be restored.

## Upgrade

Run:

```bash
sudo sunshinecloud-admin upgrade automatic1111 --backend cpu
```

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
