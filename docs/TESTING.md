# Test coverage and verification status

The test suite keeps the following categories separate. CUDA backend installation validation must pass on CPU-only CI runners: installation checks the selected CUDA Wheel metadata, never the presence of a physical GPU or an accessible CUDA device.

## Unit tests

Run the project unit suite with:

```bash
make test
```

These tests cover manifest validation and override precedence, package ordering and filtering, PyTorch configuration, checksums, environment/source transactions, injected lifecycle failures and rollback, Git tracked/untracked/ignored-file guards, persistent-data collision/symlink protection, Supervisor/Caddy rendering and restoration, and Debian remove/upgrade/purge maintainer-script behavior.

`make test` is the canonical local test entry point. Debian packaging invokes that same suite through `override_dh_auto_test`; it does not rely on pybuild discovering tests inside the built package directory.

## Simulated integration tests

Service process execution, configuration validation/reload, package-manager calls, and install activation are injected or simulated in temporary directories. These tests verify control flow and rollback behavior; they do not start Supervisor/Caddy or install AUTOMATIC1111.

## Debian build tests

GitHub Actions runs `make test` and builds the `.deb` in Debian 12 and Debian 13 amd64 containers. Package construction repeats the suite via `dh_auto_test`. The generated packages are stored as Actions artifacts. This does not install the package into a clean Debian host or validate maintainer-script behavior end-to-end.

## Real application and GPU tests

Not performed by the ordinary CPU-only CI jobs. The CUDA software environment is installable and its Wheel metadata is checked without GPU passthrough. Runtime diagnostics use the installed environment to perform a real CUDA tensor operation and synchronization; these diagnostics are expected to report unavailable on CPU-only hosts. A separate GPU-enabled runner or target host is required to validate actual GPU execution. The AUTOMATIC1111 commit expects Python 3.10 and upstream's default torch 2.1.2/torchvision 0.16.2 CUDA 12.1 setup. The manifest candidate torch 2.7.1/torchvision 0.22.1 CPU and CUDA 12.8 wheels were confirmed present in the official CPython 3.10 amd64 indexes, but have not been tested with this A1111 commit. No real NVIDIA GPU generation test has been run. These configurations remain unverified until startup and generation succeed on the target Debian hosts.
