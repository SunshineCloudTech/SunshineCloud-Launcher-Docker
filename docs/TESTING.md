# Test coverage and verification status

The test suite separates unit tests, package installation, real application deployment, and physical GPU execution. A successful Debian package build is not evidence that AUTOMATIC1111 has been deployed successfully.

## Unit tests

Run the project unit suite with:

```bash
make test
```

These tests cover manifest validation and override precedence, package ordering and filtering, PyTorch configuration, checksums, environment/source transactions, injected lifecycle failures and rollback, Git tracked/untracked/ignored-file guards, persistent-data collision/symlink protection, Supervisor configuration rendering and restoration, and Debian remove/upgrade/purge maintainer-script behavior.

## Simulated integration tests

Supervisor process execution, configuration validation/reload, package-manager calls, and install activation tests use injected commands or temporary directories. These tests verify control flow and rollback behavior; they are not substitutes for deployment tests.

## Debian package and core installer tests

GitHub Actions builds the Debian package and installs the core package on Debian 12/13. The official installer workflow also installs the core package on Ubuntu 24.04/26.04 and Debian 12/13. These jobs validate the core framework, packaged Runtime tools, and installer behavior. They do not install AUTOMATIC1111.

## Real AUTOMATIC1111 deployment tests

The `AUTOMATIC1111 deployment integration` GitHub Actions workflow runs the official Ubuntu 24.04 installer for CPU, CUDA 12.6 (including a compile-architecture metadata assertion for `sm_61`), and CUDA 12.8 backends. Each job performs a full SunshineCloud core installation and a real AUTOMATIC1111 application installation, including its pinned source repositories, Python 3.10 environment, PyTorch/torchvision wheels, application requirements, service configuration, and installation record.

After deployment, the workflow verifies the pinned AUTOMATIC1111 commit, Supervisor configuration, recorded backend, actual imports of PyTorch/torchvision/Gradio/FastAPI/CLIP/OpenCV components, and a real PyTorch CPU tensor operation. The CPU job asserts that the CPU wheel has no CUDA runtime; the CUDA 12.6 job asserts the wheel is built against CUDA 12.6 and contains `sm_61`; the CUDA 12.8 job asserts its matching runtime build. On ordinary hosted runners, `torch.cuda.is_available()` is expected to be false for the CUDA job because no physical GPU is passed through.

The workflow also invokes the AUTOMATIC1111 `launch.py --help` entrypoint and `sunshinecloud-doctor`. It does not claim to have started the WebUI or generated an image: SunshineCloud deliberately leaves the service stopped when no user-provided Stable Diffusion checkpoint is installed. No checkpoint is downloaded by CI.

## Physical NVIDIA GPU test

The same workflow has an optional `workflow_dispatch` input, `run_gpu_e2e`. When enabled, it requires a clean, disposable self-hosted Linux x64 runner carrying the `nvidia-gpu` label and a working NVIDIA driver/`nvidia-smi`. That job installs the full CUDA 12.8 AUTOMATIC1111 environment and must successfully allocate CUDA tensors, perform matrix multiplication on `cuda:0`, synchronize, and report the GPU name and compute capability. Separately, a user-owned NVIDIA GeForce GTX 1050 Ti (compute capability 6.1) has already passed CUDA 12.6 tensor execution and AUTOMATIC1111 v1.10.1 512×512 image-generation acceptance; this is a local hardware result, not a GitHub-hosted CI result. A missing GPU or failed CUDA operation fails the job.

The GPU job is not run on standard GitHub-hosted runners. It remains pending/unavailable until an appropriately labelled self-hosted GPU runner is configured and the workflow is manually dispatched with `run_gpu_e2e=true`.

## Remaining verification boundary

These jobs prove actual CPU and CUDA software-backend deployment and physical CUDA tensor execution when a GPU runner is configured. They do not yet prove end-to-end Stable Diffusion image generation. That additionally requires a known-good, legally distributable test checkpoint and a GPU runner with sufficient VRAM; the workflow must not silently substitute a dummy checkpoint or label a wheel/import test as successful image generation.


## Debian package removal and Supervisor isolation

The Debian `prerm remove` hook must stop and remove only `sunshinecloud-automatic1111`. After deleting that program's generated configuration, it runs `supervisorctl reread` and calls `supervisorctl update sunshinecloud-automatic1111` only when Supervisor reports that exact program as disappeared. It must never run an unscoped `supervisorctl update`, which could activate unrelated pending configuration changes for other services.


## Core package upgrade and service-manifest synchronization

On a Debian package upgrade, `postinst` invokes `sunshinecloud-admin reconfigure automatic1111` only when an existing installation record is present. This operation validates the installed source, environment and data paths; regenerates and validates only the managed Supervisor program configuration; and restarts the WebUI only when it was previously running so that it loads the updated manifest. A previously stopped/installed service is returned to STOPPED if Supervisor autostart starts it during the update. It does not rebuild micromamba/uv environments, replace the A1111 checkout, or delete models, outputs, or user configuration. If Supervisor is not running, the new configuration is validated in isolation and left for Supervisor to load on its next start.
