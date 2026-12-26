> **Historical design and audit record — superseded where it conflicts with V1.0.** The active product scope is defined by [PRODUCT_VISION.md](PRODUCT_VISION.md), normative requirements by [FEATURE_SPECIFICATION.md](FEATURE_SPECIFICATION.md), architecture by [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md), and execution order by [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md). This file is retained for historical audit context and useful technical notes; it is not an independent active roadmap.

# Phase 2 — Multi-Application Runtime Architecture (Historical)

**Product:** SunshineCloud AI Platform  
**Status:** Historical design baseline; implementation status must be read from [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).  
**Original audit baseline:** `3d0a73b57c19e23840b9deff3675563c03a9a11d` (2026-12-25).

## 1. Relationship to the current V1.0 plan

The original Phase 2 architecture explored the transition from an A1111-centric implementation to a multi-application platform. Since that document was written, the product scope and architecture have been formalized in the V1.0 documents.

The following historical statements are superseded:
- ComfyUI and Forge are merely planned: ComfyUI has since been merged; Forge implementation is in an open, unmerged PR.
- Model management is out of scope: F04 Model Management is part of V1.0 and is a required release obligation, even though it is not yet implemented as a platform subsystem.
- The original stage labels do not define the current execution sequence. P2.1–P2.7 in the current roadmap are authoritative.

## 2. Durable architecture insights

The following principles remain consistent with accepted V1.0 decisions:

1. One platform manages multiple independently implemented applications.
2. Shared lifecycle contracts do not require identical install/runtime behavior.
3. Do not force unlike applications into one Python version, dependency lock, CUDA strategy, source layout, or launch command.
4. Manifests describe declarative properties; adapters own procedural installation and application-specific behavior.
5. Each application has explicit source, runtime, data, configuration, cache, service identity, and service definition boundaries.
6. Pin upstream source and dependency inputs where practical.
7. Destructive/partially completed operations require preflight, structured records, verification, and safe rollback.
8. Preserve existing A1111 paths and data; do not silently migrate or remove user-owned content.

## 3. Current accepted architecture summary

- Layered architecture: user interface -> Platform Core -> shared foundation -> independent application adapters -> system backends.
- Platform Core owns generic contracts/orchestration and contains no app-specific branches.
- A1111, Forge, and ComfyUI have independent adapters and manifests.
- Micromamba is required and owns managed Python environments; uv installs packages inside those environments.
- Supervisor is the V1.0 service backend behind a platform service interface.
- Source, environment, configuration, service identity, and persistent user data have separate lifecycles.
- Ordinary upgrade/uninstall preserves user data; explicit purge is scoped and confirmed.

For exact rules, refer to [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md) and accepted [ADR-001](decisions/ADR-001-V1-PLATFORM-CORE.md).

## 4. Original audit notes

This section records the original audit's useful observations and must not be read as current implementation status.

| Area | Original observation | Current interpretation |
|---|---|---|
| Adapter boundary | Base contract existed; registry was initially A1111-specific. | Registry and adapter contract were delivered in P1; current status is in implementation ledger. |
| A1111 adapter | Contained deployment/runtime/lifecycle behavior. | Remains compatibility baseline; preserve existing paths and data. |
| Manifest | Initial schema reflected A1111/Python/PyTorch assumptions. | Versioned manifest contract and per-app runtime policy are now defined. |
| Runtime | Runtime primitives existed but were not yet proven generic. | P2.3 delivered Micromamba-owned environment primitives; see roadmap/status. |
| CLI | Some commands were A1111-shaped. | P1 established the V1.0 CLI and authorization contract; later adapters have independent capabilities. |
| Data/permissions | Existing path and ownership logic was A1111-centric. | New apps use isolated paths/service identities; full cross-app lifecycle remains a later acceptance gate. |
| Services | Supervisor integration existed. | Supervisor remains behind the platform service interface; full multi-app acceptance remains. |
| Tests | Unit and integration coverage existed for the original app. | Each adapter requires independent real deployment and regression evidence. |

## 5. Historical model-management decision

The original design excluded platform model management and retained only application-owned model behavior. That exclusion is no longer authoritative. V1.0 feature specification F04 requires a common model domain with provider abstraction, metadata, download tasks, integrity verification, storage, runtime path mapping, reference tracking, and safe removal. An A1111-specific convenience download command does not satisfy F04.

Before F04 implementation, document initial provider scope, authentication, model types/formats, license/terms handling, untrusted-content boundaries, and storage/reference semantics. Never execute downloaded model payloads.

## 6. How to use this document

Use this file only for historical context and technical audit observations. Do not derive current phase completion, application support, or open-task status from this file. Use:
- [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md) for current P2.1–P2.7 sequencing.
- [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) for merged/unmerged implementation and current evidence.
- [ACCEPTANCE_CRITERIA.md](ACCEPTANCE_CRITERIA.md) and [TESTING.md](TESTING.md) for verification rules.
- GitHub Issues #34/#35 and child Issues for live task status.
