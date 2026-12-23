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

## Upgrade

Stop the application and verify the new upstream commit, then run:

```bash
sudo sunshinecloud-admin upgrade automatic1111 --backend cpu
```

Persistent models, outputs, and configuration remain in `/var/lib/sunshinecloud/automatic1111`.

## Uninstall

Normal uninstall preserves application data:

```bash
sudo sunshinecloud-admin uninstall automatic1111
```

To delete persistent data, use the explicit confirmation option:

```bash
sudo sunshinecloud-admin uninstall automatic1111 --purge-data
```
