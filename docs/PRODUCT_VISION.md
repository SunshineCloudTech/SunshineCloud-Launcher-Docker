# SunshineCloud AI Platform — Product Vision V1.0

**Status:** P0 baseline; authoritative product scope  
**Baseline:** `main` at `84ba1f0ec705052d31ba7cc758c604abfd3dc9d5`

## Product

SunshineCloud AI Platform is a **Linux AI Application & Runtime Management Platform**. SunshineCloud Platform is its core component. It installs, configures, runs, upgrades, diagnoses, and removes supported Linux AI applications while managing their isolated runtimes and persistent data.

## V1.0 supported applications

- AUTOMATIC1111 / Stable Diffusion WebUI
- Stable Diffusion WebUI Forge
- ComfyUI

Each application is integrated through an independent adapter and an explicit manifest. Application-specific installation details must not leak into the platform core.

## Product outcomes

1. Predictable installation and lifecycle management through supported Debian/Ubuntu packages and platform commands.
2. Independent source, runtime, configuration, service, and user-data boundaries for each application.
3. Safe upgrades, uninstall, diagnostics, and recovery with explicit preservation rules.
4. Reproducible Python/runtime and PyTorch/CUDA setup with honest hardware capability reporting.
5. A common model-management capability that supports application-specific model layouts without coupling the core to one WebUI.

## V1.0 functional modules

F01 Platform Core; F02 AI Application Management; F03 Python and Runtime Management; F04 Model Management; F05 Hardware Management; F06 Service Management; F07 User Data Management; F08 Logs and Diagnostics; F09 Software Delivery and Updates.

## Non-goals

V1.0 does not include Ollama, llama.cpp, voice, audio/video generation platforms, Kubernetes, cloud GPU scheduling, general-purpose container orchestration, multi-host remote management, or a cluster control plane. These are not implied commitments.

## Product principles

- Preserve working A1111 installations and documented interfaces.
- New applications follow the new directory and adapter contracts from their first implementation.
- Prefer explicit manifests and adapters over application-name conditionals in shared code.
- Never delete user data during ordinary uninstall or upgrade.
- Distinguish software CUDA support, GPU detection, CUDA tensor execution, and real model inference.
- End users install from versioned GitHub Releases; source installers are for development and CI.
- A feature is implemented only when code, tests, packaging, documentation, and acceptance evidence agree.
