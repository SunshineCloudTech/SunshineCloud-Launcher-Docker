# ADR-001: V1.0 Platform Core and Runtime Decisions

- **Status:** Accepted
- **Date:** 2026-12-26
- **Scope:** SunshineCloud AI Platform V1.0 / P1

## Context

The initial implementation is AUTOMATIC1111-centric. V1.0 must provide a stable platform core for multiple AI applications without forcing their distinct installation and runtime behavior into one implementation. The platform also needs a predictable Python environment strategy and reliable operation records.

## Decisions

### 1. Layered Platform Core

Adopt the layers defined in `SYSTEM_ARCHITECTURE.md`. Platform Core owns shared identity, registry, lifecycle contracts, orchestration, policy, and common errors. Shared foundation owns filesystem/process/locking/logging/configuration/service primitives. Application adapters own upstream-specific behavior.

### 2. Shared adapter contract, independent application implementations

- Define a common adapter base contract for shared lifecycle operations.
- Implement AUTOMATIC1111, Forge, and ComfyUI independently.
- Each adapter may inherit shared base behavior and compose shared utilities, then add application-specific methods.
- Adapters explicitly declare optional capabilities. Core must not assume that every application supports every optional feature.
- Application-specific behavior must remain in that application's adapter; Core must not grow application-ID conditionals for upstream-specific behavior.

### 3. Required Micromamba and uv

- Micromamba is a required platform component and owns creation/management of isolated Python environments.
- uv is bundled and used inside the managed environment for fast Python package installation.
- uv does not replace Micromamba environment ownership.
- Per-application Python and PyTorch/CUDA compatibility remains manifest/runtime policy and is validated in P2.

### 4. Unified operation lifecycle, recovery deferred

Use one operation lifecycle: validate request and preconditions, acquire application-scoped lock, persist running record, execute with logs/progress, verify postconditions, persist terminal outcome, and release lock. Reliable records and consistent failure/cancellation states are P1 scope. Crash recovery, resumable checkpoints, and generalized rollback orchestration are deferred.

### 5. V1.0 clean-break compatibility policy

Pre-V1.0 CLI behavior, unversioned manifests, legacy configuration schemas, and obsolete internal architecture do not constrain V1.0. Every V1.0 manifest/configuration format declares an explicit schema version; missing and unsupported versions fail clearly.

This is not permission to silently destroy user-owned data. Models, prompts, outputs, credentials, and other user data must not be deleted or transformed without explicit scope, appropriate backup/rollback, and tests.

## Consequences

- New adapters share contracts but are not forced into identical feature implementations.
- Registry and capability tests are required before application-specific features are added.
- Runtime tooling is a platform-level dependency; packaging and deployment tests must verify both Micromamba and uv.
- Operation records become a stable diagnostic interface, but a running record after a crash is not automatically resumable.
- V1.0 may reject old unversioned configuration/manifest inputs rather than silently guessing their schema.

## Acceptance checks

- Missing/unsupported manifest schema versions are rejected.
- Adapter contract tests cover shared methods and capability discovery.
- A unique adapter can be registered without changing Core's application-specific code.
- Micromamba environment creation and uv package installation are tested in a real isolated environment.
- Operation success, failure, cancellation, locking, and terminal records are tested.
- No change silently deletes user-owned data.
