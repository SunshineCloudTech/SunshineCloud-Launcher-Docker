# SunshineCloud AI Platform — Development Roadmap V1.0

**Status:** Authoritative delivery sequence.  
**Current stage:** P2.5 Forge adapter implementation and acceptance. PR #37 is Draft/Open; the 12-combination deployment matrix now creates jobs, but exact-head package/installer/ABI/deployment acceptance remains pending. Hardware/driver policy #109, full F04 #110 and generic F07 #111 remain open; the initial shared model-preload slice is tracked by #112 and A1111 path compatibility by #113.  
**Last reconciled:** 2026-12-27; see [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) for exact evidence.

## 1. Numbering policy: sequence versus capability groups

There are two historical numbering schemes. They must not be treated as competing stage sequences:

- **P0 and P1** are completed baseline and Platform Core stages.
- **P2.1–P2.7** are the active, executable Phase 2 delivery sequence. Issues and PRs use these identifiers.
- The older **P2–P7** headings are retained as broad capability groupings from the initial roadmap. They are not additional sequential gates and do not override P2.1–P2.7.

The active sequence is authoritative for execution, dependencies, and stage completion. The broad capability mapping below explains where the original themes are delivered.

## 2. Completed baseline

### P0 — Product and architecture baseline

P0.1 repository audit; P0.2 product vision; P0.3 feature specification; P0.4 architecture/path policy; P0.5 roadmap; P0.6 acceptance criteria; P0.7 evidence-based status; P0.8 consistency/release-workflow baseline. **Status: complete** (PR #16 and follow-up evidence recorded in the implementation ledger).

### P1 — Platform Core

P1.1 manifest schema; P1.2 registry/adapter contract; P1.3 operation orchestration; P1.4 configuration/errors; P1.5 permissions/CLI contract; P1.6 A1111 contract regression. **Status: complete** (PRs #19, #20, #21, #22, #25, #26; exact-head evidence summarized in the implementation ledger).

P1 completion does not imply all V1.0 functional modules are complete. P1 establishes the shared contracts and foundation.

## 3. Active delivery sequence

| Stage | Scope and deliverables | Main dependencies | Exit gate |
|---|---|---|---|
| **P2.1 Architecture and delivery plan** | Multi-app architecture, scope boundaries, implementation decomposition, acceptance and delivery plan. | P0/P1 decisions | Approved architecture and complete P2.2–P2.7 issue/acceptance map. |
| **P2.2 Shared lifecycle foundation** | Generic adapter registration/capabilities, operation records/outcomes, command execution, shared lifecycle primitives, logs/redaction and permission/path contracts. | P2.1 | Core contract and failure-path tests; real package/deployment checks for changed surfaces. |
| **P2.3 Python runtime/dependency primitives** | Standalone Micromamba with intentionally empty Base; Python only in named app prefixes; native uv inside Micromamba-managed environments; manifest runtime/ABI policy, dependency inventory and ownership/rollback. | P2.2 | Real Micromamba + uv integration, empty-Base proof, isolation/ownership/rollback, package and supported OS checks (#108/#114). |
| **P2.4 ComfyUI adapter** | Independent ComfyUI manifest/adapter, pinned upstream/dependencies, CPU/CUDA software setup, service/readiness and data lifecycle. | P2.2, P2.3 | Exact-head package/installer/deployment matrix and app-specific lifecycle evidence; merged PR #33. |
| **P2.5 Forge adapter** | Independent Forge manifest/adapter, pinned dependencies/auxiliary repositories, upstream bootstrap bypass, service/readiness, data/config_states safety, rollback, and complete PyTorch family across CPU/cu126/cu128/cu130 for all three adapters, install-time model preload and A1111 legacy source-path conflict handling. | P2.2, P2.3; P2.4 provides regression surface, not implementation inheritance | Exact-head package/installer/ABI checks and all 12 app/backend deployment combinations pass; child Issues and final gate close with evidence. The previous zero-job workflow defect is repaired; fresh runs are pending. |
| **P2.6 Cross-application integration** | Three-app isolation and simultaneous operation, independent environments/accounts/ports/data, locks, operation records, upgrade/reconfigure/uninstall and rollback interactions. | P2.4 and P2.5 accepted | Issues #47–#51 and full cross-app regression matrix pass on final head. |
| **P2.7 V1.0 release gate** | Full F01–F09 acceptance, F04 Model Management, F05 hardware/driver policy, F07 generic User Data Management, support matrix, clean install/upgrade/recovery/uninstall, security/data review, release docs/assets and sign-off. | P2.4–P2.6 and required functional modules | Issues #52–#55 plus #109/#110/#111/#112/#113/#114 and all mandatory F01–F09 criteria pass; Release artifacts/checksums verified; known limitations published. |

### Stage dependencies

- P2.1–P2.3 establish shared architecture/runtime prerequisites.
- P2.4 and P2.5 are independent adapters built on the shared foundation; neither may import another application's adapter implementation.
- P2.6 begins only after both ComfyUI and Forge have passed their own acceptance gates.
- P2.7 is the product release gate, not merely a final CI run. It includes required functionality not fully covered by the adapter sequence, notably F04 Model Management (#110), generic F07 data lifecycle (#111), and complete hardware/driver policy (#109).
- Physical GPU validation is a separate hardware-dependent evidence item. If no eligible GPU is available, report it as unverified and do not claim inference support based on software-only checks.

## 4. Mapping to the original thematic P2–P7 capability groups

| Original theme | Capability intent | Active sequence coverage |
|---|---|---|
| **P2 Runtime management** | Micromamba/uv ownership, per-app Python and PyTorch/CUDA policy | P2.2–P2.5; cross-app validation in P2.6 |
| **P3 Application adapters** | Independent A1111/ComfyUI/Forge adapter lifecycle | P2.2 foundation; P2.4 ComfyUI; P2.5 Forge; P2.6 integration |
| **P4 Model and user data** | F04 model provider/download/storage/reference domain; F07 backup/restore/retention/migration | F07 safety foundations in P2.2–P2.6; full F04 and generic F07 acceptance required by P2.7 |
| **P5 Services and diagnostics** | F06 Supervisor-backed service API; F08 logs, health and redaction | P2.2 foundation; P2.4/P2.5 app readiness; P2.6 integration; P2.7 full acceptance |
| **P6 Installation, updates, delivery** | F09 Debian/Release/install/upgrade/uninstall | Package and installer gates throughout P2.2–P2.7; release acceptance in P2.7 |
| **P7 Product acceptance** | Complete end-to-end V1.0 acceptance | P2.7 |

The thematic rows are cross-cutting capability domains, not an alternative phase order. For example, P2.4 means the ComfyUI adapter stage; it is not the original P4 model-management stage.

## 5. Functional module coverage and release obligations

F01–F09 are product requirements, not stage names. A stage may contribute to several modules, and a module may span multiple stages. The release cannot be declared V1.0-complete while a mandatory module remains unimplemented or only partially accepted.

- F01/F02: shared platform contracts and application lifecycle.
- F03/F05: runtime and hardware capabilities, with evidence levels kept distinct.
- F04/F07: model and user-data domain; generic model-management scope is not satisfied by an A1111-only convenience download command. The #112 install-time shared model-preload slice is a prerequisite/bootstrap, not full F04. Provider/catalog/task lifecycle, scan/register, broader format support, and reference-aware safe deletion remain in #110; generic F07 backup/restore/retention/migration/purge is tracked by #111.
- F06/F08: service abstraction, diagnostics, logging, health and redaction.
- F09: packages, Release assets, supported installation/upgrade/removal.

## 6. Stage change gates

Every stage Issue and PR must state goal, scope, non-goals, design, tests, risks, rollback, dependencies, and acceptance. Each independently verifiable task gets its own Issue. Close an Issue only after all acceptance conditions are met and evidence is linked. Parent Issues summarize child work; they do not replace child evidence.

A stage is complete only when:
1. All required child Issues are closed with evidence.
2. Implementation is merged to the intended base branch.
3. Required CI passed on the exact final PR head; stale/intermediate results do not count.
4. Required real integration and package/deployment tests actually executed (zero-job, skipped, or cancelled workflows do not pass).
5. Documentation, implementation status, and known limitations agree.
6. Any hardware-dependent criterion is either genuinely passed on appropriate hardware or explicitly remains unverified and is not represented as a completed claim.

Do not begin a dependent stage while a blocking acceptance criterion from its predecessor remains open. Never weaken tests, permissions, or safety requirements merely to make a gate green.

## 7. Ownership and evidence sources

- Product scope: [PRODUCT_VISION.md](PRODUCT_VISION.md)
- Normative module requirements: [FEATURE_SPECIFICATION.md](FEATURE_SPECIFICATION.md)
- Architecture and accepted decisions: [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md), [ADR-001](decisions/ADR-001-V1-PLATFORM-CORE.md)
- Detailed implementation: stage design documents, e.g. [P2.5 Forge](P2.5_FORGE_ADAPTER.md)
- Pass/fail rules: [ACCEPTANCE_CRITERIA.md](ACCEPTANCE_CRITERIA.md)
- Test taxonomy and execution: [TESTING.md](TESTING.md)
- Evidence-backed current state: [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md)
- Atomic work and closure: GitHub Issues; reviewed code/doc changes: PRs; execution evidence: exact-head GitHub Actions runs.
