# SunshineCloud AI Platform — Development Roadmap V1.0

**Status:** Authoritative staged roadmap. P0 planning and P1 Platform Core delivery are complete; P2 Runtime Management is next.

## P0 — Product and architecture baseline

- P0.1 Repository audit: inspect current source, packaging, paths, workflows, tests, docs, open PRs, and Actions evidence. Record current SHA and gaps.
- P0.2 Product vision: define product outcomes, supported applications, non-goals, and principles.
- P0.3 Feature specification: define F01-F09 behavior and cross-cutting requirements.
- P0.4 Architecture and directories: define layers, contracts, path policy, compatibility, and migration constraints.
- P0.5 Roadmap: sequence dependencies, gates, and deliverables.
- P0.6 Acceptance criteria: define verifiable pass/fail evidence per module and stage.
- P0.7 Implementation status: map each requirement to existing code/tests/evidence and classify implemented/partial/not implemented.
- P0.8 Consistency review and delivery: reconcile all authoritative docs and README/legacy docs; fix confirmed release workflow defect with regression tests; inspect latest-SHA CI and merge only when green.

## P1 — Platform Core

1. **P1.1 Manifest contract:** require explicit schema versions; validate supported versions and reject missing/unsupported versions.
2. **P1.2 Application registry and adapter contract:** define shared Core interfaces, explicit adapter registration, per-application implementations, and capability declarations.
3. **P1.3 Operation orchestration:** unify preconditions, application-scoped locks, operation records, execution outcomes, and postcondition checks. Crash recovery/resume remains deferred.
4. **P1.4 Configuration and errors:** define versioned configuration, typed platform errors, and consistent CLI/API error mapping.
5. **P1.5 Permissions and CLI contract:** centralize permission/path checks and establish the V1.0 CLI contract without requiring pre-V1.0 CLI compatibility.
6. **P1.6 A1111 contract regression:** verify the A1111 adapter against the common contract while keeping its implementation application-owned.

**P1 acceptance:** manifest validation, registry/adapter contracts, operation lifecycle/locking/outcome tests, strict versioned configuration, typed error mapping, CLI authorization matrix, and A1111 adapter regression. PRs #21, #22, #25, and #26 supply the implementation and CI evidence. Debian 12/13 package tests, installer validation on Debian 12/13 and Ubuntu 24.04/26.04, and Ubuntu 24.04 CPU/CUDA 12.6/CUDA 12.8 software deployment checks are required. Physical GPU inference is not claimed because no eligible GPU runner is available. P1 does not claim Forge/ComfyUI are implemented.

## P2 — Runtime management

Make Micromamba a required platform runtime component for isolated Python environment creation and ownership. Use bundled uv inside managed environments for fast dependency installation. Declare Python and PyTorch/CUDA policy per application; validate environment ownership, dependency installation, rollback, and supported OS matrix with real integration tests.

## P3 — Application adapters

Implement/complete AUTOMATIC1111, Forge, and ComfyUI as independent adapter implementations sharing only common Core contracts and reusable primitives. Audit upstream requirements and pin source/dependencies. Acceptance: install, configure, service, readiness, upgrade, rollback, uninstall, and explicit user-data lifecycle for each app on supported environments.

## P4 — Model and user data

Design and implement model metadata/providers/tasks/verification/storage/reference/path mapping; backup/restore and data lifecycle. Acceptance: real download/verification, interruption/recovery, reference-safe deletion, backup/restore, and app-specific model visibility.

## P5 — Services and diagnostics

Complete backend-neutral service API using Supervisor; unified logs, diagnostics, redaction, and health evidence. Acceptance: service state transitions, config rollback, diagnostics for injected failures, no secret leakage.

## P6 — Installation, updates, and delivery

Harden Debian packages, release idempotency, clean V1.0 install/upgrade/uninstall behavior, version checks, and release documentation. Acceptance: Debian 12/13 package install/upgrade/removal tests, Ubuntu deployment tests, checksums, stale-run protection, and explicit user-data handling.

## P7 — Product acceptance

Run end-to-end acceptance across supported applications, Micromamba-managed environments, uv dependency installation, CPU/CUDA software configurations, storage, service, diagnostics, upgrade/recovery, and release install. Physical GPU inference must be separately run on a suitable GPU host. Publish a support matrix and known limitations.

## Change gates

Each PR states goal, scope, non-goals, design, tests, risks, rollback, and acceptance. Re-run relevant tests on the latest PR head SHA. A passing mock/unit suite does not replace real integration. CI without physical GPU cannot claim real GPU inference. Do not begin a later stage while a blocking acceptance criterion from the prior stage remains open.


## GitHub task Issue discipline

Every independently verifiable P0–P7 subtask must have a dedicated GitHub Issue linked to the project execution ledger (Issue #34). Each Issue records goal, scope, non-goals, dependencies, acceptance criteria and test evidence. Close an Issue only after the acceptance criteria are verified on the relevant final PR head; queued, in-progress, failed or skipped checks do not count as success. PRs reference their task Issues. At handoff, review all open task Issues first; closed Issues are the durable completion record. Historical completed P0/P1/P2.1–P2.4 tasks have been retroactively recorded as closed Issues #61–#81 (with duplicate records marked duplicate).
