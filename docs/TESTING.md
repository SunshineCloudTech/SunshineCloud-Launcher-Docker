# Testing and verification evidence

This document defines the verification taxonomy and explains what each test class can and cannot prove. Stage-specific pass/fail requirements are in [ACCEPTANCE_CRITERIA.md](ACCEPTANCE_CRITERIA.md); current evidence is in [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

## 1. Unit and contract tests

Run the project unit suite with:

```bash
make test
```

Unit/contract tests cover manifest validation and override precedence, package ordering/filtering, PyTorch configuration, checksums, environment/source transactions, injected lifecycle failures and rollback, Git tracked/untracked/ignored-file guards, persistent-data collision/symlink protection, Supervisor configuration rendering/restoration, Debian remove/upgrade/purge maintainer-script behavior, adapter contracts, CLI policy, and operation records.

These tests validate deterministic logic and failure paths. They do not prove a real application deployment.

## 2. Simulated integration tests

Supervisor process execution, configuration validation/reload, package-manager calls, and install activation tests may use injected commands or temporary directories. They verify control flow and rollback behavior. They are not substitutes for real Micromamba, package-manager, filesystem-permission, service, or application integration.

## 3. Debian package and core installer tests

GitHub Actions builds the Debian package and installs the core package on Debian 12/13. The installer workflow validates Debian 12/13 and Ubuntu 24.04/26.04. These jobs validate packaging, core installation, maintainer scripts, and installer behavior. They do not by themselves deploy each supported AI application.

## 4. Real application deployment tests

Application deployment workflows must exercise the real platform installer and real application adapter on the declared OS/backend matrix. Depending on the adapter, evidence includes pinned source/auxiliary repositories, Micromamba environment creation, uv dependency installation, imports as the application service user, filesystem ownership, service configuration, actual HTTP readiness, lifecycle operations, rollback/reconfigure, and data-preserving uninstall.

For multi-application changes, all existing application regression jobs must run. A successful package or installer workflow cannot substitute for application deployment.

## 5. CUDA software-stack validation

On CPU-only hosted runners, CI may establish:
- official CUDA-enabled PyTorch/torchvision wheels were installed;
- package versions and CUDA build metadata match the declared manifest;
- application-side imports succeed;
- the application correctly defers service startup when no compatible physical GPU is visible.

This is software-stack evidence only. It does not establish that a physical GPU is available or that CUDA tensors execute.

## 6. Physical GPU tensor execution

H3 evidence requires an eligible physical NVIDIA GPU, compatible host driver/device access, and a real PyTorch CUDA tensor operation in the target environment (for example allocation, matrix multiplication, synchronization, and device identity). A skipped GPU job or CPU-only hosted runner is not a pass.

## 7. Real application/model inference

H4 evidence requires an actual supported application to load a real model and complete an inference/generation request on suitable hardware. A tensor smoke test, application import, HTTP health response without inference, or CUDA wheel installation does not prove model inference.

## 8. Workflow and evidence freshness rules

- Record repository, branch, exact commit SHA, workflow run ID, job IDs/names, and conclusions for stage acceptance.
- Required checks must belong to the latest PR head. Any new commit makes previous-head results historical, not final-head evidence.
- Inspect job-level results; a workflow-level success is not enough if a required job was skipped.
- A workflow run with zero jobs is a failure/blocker for that required acceptance path.
- Package, installer, unit, deployment, physical-GPU, and inference evidence are distinct categories.
- Issue closure requires the Issue's own acceptance criteria and evidence. Passing CI does not automatically close an Issue or complete a stage.

## 9. Existing A1111 deployment and GPU evidence

The A1111 deployment workflow has historically exercised Ubuntu 24.04 CPU, CUDA 12.6, and CUDA 12.8 software configurations, including pinned dependencies, imports, and CPU tensor operations. On ordinary hosted runners, `torch.cuda.is_available()` is expected to be false because no physical GPU is passed through.

The optional physical-GPU workflow requires a configured self-hosted runner with the `nvidia-gpu` label and a working NVIDIA driver. A separate user-owned GTX 1050 Ti environment has historically completed CUDA 12.6 tensor execution and A1111 image-generation acceptance; that is a local hardware result, not GitHub-hosted CI evidence. Revalidate it independently before using it as current support evidence.

A successful package build, CPU import smoke, or CUDA wheel install must never be described as a successful image-generation test.
