# SunshineCloud AI Platform — Development Roadmap V1.0

**Status:** Authoritative staged roadmap. P0 is planning/audit; implementation starts only after P0.8 acceptance.

## P0 — Product and architecture baseline

- P0.1 Repository audit: inspect current source, packaging, paths, workflows, tests, docs, open PRs, and Actions evidence. Record current SHA and gaps.
- P0.2 Product vision: define product outcomes, supported applications, non-goals, and principles.
- P0.3 Feature specification: define F01-F09 behavior and cross-cutting requirements.
- P0.4 Architecture and directories: define layers, contracts, path policy, compatibility, and migration constraints.
- P0.5 Roadmap: sequence dependencies, gates, and deliverables.
- P0.6 Acceptance criteria: define verifiable pass/fail evidence per module and stage.
- P0.7 Implementation status: map each requirement to existing code/tests/evidence and classify implemented/partial/not implemented.
- P0.8 Consistency review and delivery: reconcile all authoritative docs and README/legacy docs; fix confirmed release workflow defect with regression tests; open PR, inspect review and latest-SHA CI, merge only when green.

## P1 — Platform core

Stabilize application registry, manifest schema/versioning, adapter contracts, operation orchestration, configuration, errors, locking, permissions, and backwards-compatible CLI. Acceptance: contract tests and unchanged A1111 regression integration.

## P2 — Runtime management

Implement runtime ownership and backend abstraction; support micromamba where needed and venv/uv; declare Python and dependency policy per app; validate PyTorch/CUDA software stack. Acceptance: real isolated environment lifecycle, ownership rejection, dependency install, rollback, and supported OS matrix.

## P3 — Application adapters

Implement/complete A1111 compatibility adapter, then Forge and ComfyUI independently. Audit upstream requirements and pin source/dependencies. Acceptance: install, configure, service, readiness, upgrade, rollback, uninstall/data preservation for each app on supported environments.

## P4 — Model and user data

Design and implement model metadata/providers/tasks/verification/storage/reference/path mapping; backup/restore and data lifecycle. Acceptance: real download/verification, interruption/recovery, reference-safe deletion, backup/restore, and app-specific model visibility.

## P5 — Services and diagnostics

Complete backend-neutral service API using Supervisor; unified logs, diagnostics, redaction, and health evidence. Acceptance: service state transitions, config rollback, diagnostics for injected failures, no secret leakage.

## P6 — Installation, updates, and delivery

Harden Debian packages, release idempotency, upgrades, uninstall/purge, version checks, and release documentation. Acceptance: Debian 12/13 package install/upgrade/removal tests, Ubuntu deployment tests, checksums, stale-run protection, preserved data.

## P7 — Product acceptance

Run end-to-end acceptance across supported applications, runtime backends, CPU/CUDA software configurations, storage, service, diagnostics, upgrade/recovery, and release install. Physical GPU inference must be separately run on a suitable GPU host. Publish a support matrix and known limitations.

## Change gates

Each PR states goal, scope, non-goals, design, tests, risks, rollback, and acceptance. Re-run relevant tests on the latest PR head SHA. A passing mock/unit suite does not replace real integration. CI without physical GPU cannot claim real GPU inference. Do not begin a later stage while a blocking acceptance criterion from the prior stage remains open.
