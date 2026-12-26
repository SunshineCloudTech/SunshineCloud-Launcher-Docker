# SunshineCloud AI Platform — Product Vision V1.0

**Status:** Authoritative product scope  
**Product positioning:** Linux AI Application & Runtime Management Platform  
**Core component:** SunshineCloud Platform

## Product

SunshineCloud AI Platform manages supported Linux AI applications and their isolated runtimes. It provides predictable installation, configuration, lifecycle management, diagnostics, updates, and safe user-data handling through a common platform interface.

## V1.0 supported applications

- AUTOMATIC1111 / Stable Diffusion WebUI
- Stable Diffusion WebUI Forge
- ComfyUI

Each application has an independent manifest and adapter. Shared Core owns generic contracts and orchestration; application-specific behavior remains in the corresponding adapter.

**Scope is a product commitment, not a completion statement.** An application is supported in a release only after its implementation is merged, packaged, and accepted against the current [roadmap](DEVELOPMENT_ROADMAP.md) and [acceptance criteria](ACCEPTANCE_CRITERIA.md).

## V1.0 product outcomes

1. Users install the platform from versioned GitHub Releases and manage applications through documented platform commands.
2. Source, Python runtime, configuration, service identity, and persistent user data have explicit, independently managed lifecycles.
3. Application adapters preserve upstream-specific installation and runtime requirements without leaking them into Platform Core.
4. Upgrades, reconfiguration, rollback, and uninstall are predictable and protect user-owned data by default.
5. Runtime and hardware reporting distinguishes installed software capability from actual physical GPU execution and model inference.
6. The platform provides a common model-management capability without assuming all applications use the same model layout.

## V1.0 functional modules

- **F01 Platform Core:** CLI, configuration, registry, contracts, operation coordination, locks, errors, and shared primitives.
- **F02 AI Application Management:** independent application adapters and lifecycle operations.
- **F03 Python and Runtime Management:** Micromamba-owned Python environments; uv package installation inside those environments.
- **F04 Model Management:** provider abstraction, metadata, downloads, verification, storage, path mapping, references, and safe removal.
- **F05 Hardware Management:** CPU, memory, disk, NVIDIA GPU, driver/CUDA indicators, and evidence-qualified capabilities.
- **F06 Service Management:** backend-neutral platform service contract; Supervisor is the V1.0 backend.
- **F07 User Data Management:** data isolation, backup/restore, migration, retention, and explicit purge.
- **F08 Logs and Diagnostics:** structured operation logs, redaction, health, and actionable diagnostics.
- **F09 Software Delivery and Updates:** Debian packages, Release assets, installation, upgrade, rollback, and uninstall.

The feature specification defines the normative functional requirements. The implementation status describes what is actually delivered; the presence of an F-module in this vision does not imply implementation.

## V1.0 non-goals

V1.0 does not include Ollama, llama.cpp, voice/audio/video generation platforms, Kubernetes, cloud GPU scheduling, general-purpose container orchestration, multi-host remote management, or a cluster control plane. These are not implied commitments.

## Product principles

- Preserve the existing A1111 installation and its documented compatibility boundaries; do not silently move or delete existing source, runtime, or user data.
- New applications use the V1.0 directory and adapter contracts from their first implementation.
- Prefer explicit manifests, independent adapters, and declared capabilities over application-ID conditionals in shared Core.
- Micromamba is required and owns platform-managed Python environment prefixes. uv installs packages only inside the selected Micromamba-managed environment.
- Ordinary upgrade and uninstall preserve user data. Destructive purge requires explicit scope and confirmation.
- Pin and verify upstream source and dependency inputs where practical.
- Never execute downloaded model payloads.
- Distinguish hardware discovery, driver/CUDA identification, PyTorch CUDA tensor execution, and real model inference.
- End users install from GitHub Releases; source installers are for development and CI.
- A feature is implemented only when code, tests, packaging, documentation, and acceptance evidence agree.

## Documentation authority

The documents have distinct responsibilities; they are not interchangeable:

| Document | Authority |
|---|---|
| This file | Product outcomes, V1.0 scope, non-goals, principles |
| [Feature Specification](FEATURE_SPECIFICATION.md) | Normative F01–F09 functional requirements |
| [System Architecture](SYSTEM_ARCHITECTURE.md) and accepted ADRs | Architecture boundaries and fixed decisions |
| [Development Roadmap](DEVELOPMENT_ROADMAP.md) | Ordered delivery sequence and stage gates |
| Stage design documents | Detailed technical design and known constraints |
| [Acceptance Criteria](ACCEPTANCE_CRITERIA.md) and [Testing](TESTING.md) | Required verification and evidence taxonomy |
| [Implementation Status](IMPLEMENTATION_STATUS.md) | Evidence-backed current delivery state |
| GitHub Issues | Atomic work, ownership, scope, acceptance, and closure evidence |
| Pull requests and GitHub Actions | Reviewed changes and exact-head implementation/CI evidence |

See [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md) for the active P2.1–P2.7 sequence and the mapping to the older thematic P2–P7 capability groups.
