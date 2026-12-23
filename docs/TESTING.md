# Test coverage and verification status

The test suite keeps the following categories separate:

## Unit tests

Run with:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

These tests cover manifest validation and override precedence, package ordering and filtering, PyTorch configuration, checksums, environment/source transactions, injected lifecycle failures and rollback, Git tracked/untracked/ignored-file guards, persistent-data collision/symlink protection, Supervisor/Caddy rendering and restoration, and Debian remove/upgrade/purge maintainer-script behavior.

## Simulated integration tests

Service process execution, configuration validation/reload, package-manager calls, and install activation are injected or simulated in temporary directories. These tests verify control flow and rollback behavior; they do not start Supervisor/Caddy or install AUTOMATIC1111.

## Debian build tests

GitHub Actions runs the unit/simulated suite and builds the `.deb` in Debian 12 and Debian 13 amd64 containers. The generated packages are stored as Actions artifacts. This does not install the package into a clean Debian host or validate maintainer-script behavior end-to-end.

## Real application and GPU tests

Not performed by CI. The AUTOMATIC1111 commit expects Python 3.10 and upstream's default torch 2.1.2/torchvision 0.16.2 CUDA 12.1 setup. The manifest candidate torch 2.7.1/torchvision 0.22.1 CPU and CUDA 12.8 wheels were confirmed present in the official CPython 3.10 amd64 indexes, but have not been tested with this A1111 commit. No real NVIDIA GPU generation test has been run. These configurations remain unverified until startup and generation succeed on the target Debian hosts.
