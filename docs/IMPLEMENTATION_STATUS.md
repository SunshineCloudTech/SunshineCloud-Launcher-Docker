# SunshineCloud AI Platform — Implementation Status V1.0

**Status as of:** 2026-12-27  
**Authoritative branch for shipped implementation:** `main`  
**Active implementation PR:** #37 (Forge; Draft/open; not merged)  
**Current P2.5 blockers:** PR #37 current implementation/test head `ee1bc22d1a3729c16155407c7881abc7b433a245` has exact-head CI queued: deployment `51982881257`, PyTorch ABI/application compatibility `51982881294`, installer `51982881288`, Debian package `51982881415`. The Micromamba named-environment/native-uv implementation, per-app private modes, and `always_copy` cache-isolation policy are implemented in PR #37 but not yet accepted. Issue #100's full 12-combination manifest/deployment matrix remains incomplete.
**Physical GPU tensor execution / model inference:** not established by the current hosted CI evidence.

> This document is an evidence ledger, not a plan. A feature is marked complete only when implementation is merged and its applicable acceptance evidence is available. Open PR work is not shipped functionality. CI is evidence only for checks that actually ran on the exact commit.

## 1. Current project state

- P0.1–P0.8: complete.
- P1.1–P1.6 Platform Core: complete.
- P2.1 Architecture and delivery plan: complete.
- P2.2 Shared lifecycle foundation: complete.
- P2.3 Python runtime/dependency primitives: baseline PR #32 complete; ADR-002 runtime-layout/native-uv follow-up is being implemented in PR #37 under Issue #102 and is not yet accepted.
- P2.4 ComfyUI adapter: merged and accepted.
- P2.5 Forge adapter: implementation is in open PR #37; acceptance is blocked by #94. Do not describe Forge as merged/released.
- P2.6 Cross-application integration: not started; depends on accepted P2.5.
- P2.7 V1.0 release gate: not started; depends on P2.6 and remaining F01–F09 acceptance, notably F04 and generic F07.
- V1.0 is not yet complete.

## 2. Evidence-backed stage ledger

### 2026-12-27 runtime architecture decision

ADR-002 / Issue #102 selects `/opt/sunshinecloud` as the Micromamba root prefix, initializes Base with Python 3.13, uses `/opt/sunshinecloud/pkgs` and `/opt/sunshinecloud/envs/<app>`, creates app environments with `micromamba create -n`, and enables Micromamba's native `use_uv: true` pip integration. Each app has a dedicated `/home/<account>` and remains a non-login service identity. Existing environments are explicitly not migrated. Implementation is in PR #37 and is not yet accepted. See `docs/decisions/ADR-002-MICROMAMBA-NAMED-ENVIRONMENTS-UV.md`.

| Stage | State | Implementation and evidence | Remaining work |
|---|---|---|---|
| P0.1–P0.8 | Complete | Product/feature/architecture/roadmap/acceptance baseline delivered in PR #16; historical task Issues #61–#70 record decomposition. | Keep docs synchronized through the governance in roadmap. |
| P1.1 | Complete | Manifest schema versioning, PR #19. | None for P1 exit. |
| P1.2 | Complete | Registry and adapter contract, PR #20. | Cross-app acceptance remains later work. |
| P1.3 | Complete | Operation orchestration and durable records, PR #21. | Crash recovery/resume remains deferred. |
| P1.4 | Complete | Versioned config and typed errors, PR #22. | None for P1 exit. |
| P1.5 | Complete | Permission policy and CLI contract, PR #25. | None for P1 exit. |
| P1.6 | Complete | A1111 adapter contract regression, PR #26. | Later cross-app integration remains. |
| P2.1 | Complete | Architecture/delivery plan PR #13; detailed P2.2–P2.7 issue map. | This document governance update formalizes numbering and evidence ownership. |
| P2.2 | Complete | Shared lifecycle foundation PR #14. | Broader cross-app acceptance is P2.6. |
| P2.3 | Complete | Corrected Micromamba-owned runtime and uv-in-prefix model, PR #32; final head `ae0c99efac0f510ec3574ea74d1b56849878a9b7`; package run `51892605958` and deployment run `51892605902` succeeded. | Physical GPU tensor/inference evidence remains separate. |
| P2.4 | Complete | ComfyUI PR #33 merged as `9a88f15c9ba476309ba13fc9f8e955c2a9f58046`; final PR head `59f61aa277db4a179fde4a407d647cc26948dff4`; package `51921667700`, deployment `51921667639`, installer `51921667641` all succeeded on that exact head. Main push package `51922098122`, deployment `51922098192`, installer `51922098172` also succeeded. | Three-app simultaneous operation and full integration remain P2.6. No physical GPU inference claim. |
| P2.5 | In progress / blocked | PR #37 remains Draft/open and unmerged. Current implementation/test head `ee1bc22d1a3729c16155407c7881abc7b433a245` has exact-head Actions queued: deployment `51982881257`, PyTorch ABI/application compatibility `51982881294`, installer `51982881288`, Debian package `51982881415`. ADR-002 / Issue #102 implements the approved Micromamba root prefix, Base Python, named envs, native `use_uv`, per-app homes, no-migration policy, and private 0750/0640 app environment permissions. Root and per-user Micromamba configs also set `always_copy: true` to prevent app environment chown from affecting shared package-cache inodes; deployment CI verifies the setting and scans for hardlinks. The deployment workflow is deduplicated to one A1111, one ComfyUI, one Forge, and one optional GPU job, with a regression test under #107. Remaining blocker: all three manifests and deployment workflows do not yet cover all 12 CPU/cu126/cu128/cu130 combinations with non-null torch/torchvision/torchaudio; #100 remains open. | Complete exact-head CI; resolve runtime/install/test failures; promote the complete PyTorch family only after app compatibility/deployment evidence; validate ownership, cache isolation, and shell config; close remaining Forge issues and #46 only with evidence. |
| P2.6 | Not started | Issues #47–#51 define isolation, concurrency, locking, rollback and integration work. | Wait for P2.5 acceptance. |
| P2.7 | Not started | Issues #52–#55 define support matrix, install/upgrade/recovery/uninstall, docs/release, security/sign-off. | Wait for P2.6 and mandatory F04/F07 work. |

### P2.5 live issue map

**Closed with scoped evidence:** #38, #39, #56, #57, #59, #60, #82, #83, #93. These closures resolve individual defects/contracts; they do not complete P2.5.

**Open / not accepted:** #40–#46, #58, #91, #92, #94. Issue #94 blocks deployment acceptance because latest workflow runs create zero jobs. Check live GitHub Issues before acting; this ledger is a dated snapshot.

### Exact-head evidence interpretation

- The last fully successful application deployment matrix recorded for Forge was on earlier head `f63b410c389efce316095aea6b85ebb3dfced291`, deployment run `51942825504`; package `51942825510` and installer `51942825528` also succeeded on that earlier head.
- Later commits expanded soft-inpainting imports, CLI lifecycle, and install-record assertions. On heads `36f9b8daf5cb650b4d4051946ad6160e08265e57` and `2a9acddb800c60ebf353eb38331d653aa5ca9119`, deployment runs `51943533706` and `51943980656` produced zero jobs. Root cause was three duplicate top-level `gpu-runtime` job declarations and malformed appended shell text (including an unterminated `grep -qi '^stopped` command). Fixes on current head `cdcbf1fb20cde45facabbe6f5cd5dcb61cf0a218` remove the corrupted tail and add a regression assertion for unique job keys/truncated fragments. No fresh run yet validates the repair.
- Package and installer success do not substitute for deployment acceptance.
- The zero-job root cause is now diagnosed and the repair is committed; Issue #94 remains open until fresh exact-head workflow runs create all expected jobs and pass.
- Do not merge PR #37 until its exact latest head has fresh required CI and all acceptance gates pass. No merge is authorized by this document.

## 3. F01–F09 implementation status

| Module | Current state | Evidence and remaining gap |
|---|---|---|
| F01 Platform Core | Partial-to-foundation complete | P1 contracts, CLI, registry, operations, config, permissions and typed errors are merged. Broader cross-app/recovery acceptance remains. |
| F02 Application Management | Partial | A1111 and ComfyUI adapters are merged; Forge remains unmerged in PR #37. P2.6 three-app integration remains. |
| F03 Runtime Management | Partial | Micromamba ownership and uv-in-prefix model are merged; A1111/ComfyUI accepted; Forge exact-head deployment remains blocked. |
| F04 Model Management | Not implemented as a platform subsystem | Existing A1111 convenience download/scan behavior is not a provider/catalog/task/storage/reference subsystem. Full F04 is a P2.7 release obligation. |
| F05 Hardware Management | Partial | Hardware and CUDA/software diagnostics exist; complete capability model and physical GPU evidence taxonomy/validation remain incomplete. |
| F06 Service Management | Partial | Supervisor integration and configuration transaction exist; full backend-neutral service acceptance across all apps remains. |
| F07 User Data Management | Partial | App-specific data separation and safety controls exist; generic backup/restore and cross-app lifecycle remain. |
| F08 Logs and Diagnostics | Partial | Structured logs, redaction, doctor/health and operation records exist; unified completeness and all-app coverage remain. |
| F09 Delivery and Updates | Partial | Debian package, installer, and Release workflows exist; complete V1.0 upgrade/recovery/release acceptance remains. |

## 4. Shipped application baseline

- **AUTOMATIC1111:** existing implementation and compatibility baseline on `/apps/automatic1111`, environment `/opt/sunshinecloud/runtimes/environments/automatic1111`.
- **ComfyUI:** independent adapter merged in PR #33. Its accepted CPU deployment included real Supervisor lifecycle and HTTP readiness; CUDA jobs established software package/import and no-GPU defer behavior, not physical GPU inference.
- **Forge:** implementation work exists in PR #37 but is not merged. Earlier deployment matrix success on an intermediate head does not satisfy the latest-head gate after subsequent test/workflow changes.

## 5. Hardware evidence status

- H1 hardware discovery: capabilities vary by host; do not infer from CI.
- H2 driver/CUDA software stack and wheel/import validation: demonstrated for selected app/backend CI configurations.
- H3 physical GPU PyTorch CUDA tensor execution: not demonstrated by the current hosted CI runs in this snapshot.
- H4 real model inference: not demonstrated by the current hosted CI runs in this snapshot.

See [TESTING.md](TESTING.md) for the test taxonomy and the separate historical local-hardware evidence notes. Do not conflate an earlier user-owned GPU result with current hosted CI evidence.

## 6. Next actions

1. Resolve #94 on PR #37: validate complete workflow YAML and shell/heredoc blocks; restore expected deployment jobs; run the exact final head and inspect every job.
2. Complete remaining Forge lifecycle/data/dependency/CPU/CUDA/rollback tasks (#40–#46, #58, #91, #92) only when their own acceptance evidence exists.
3. Reconcile #34/#35 and this file after each material PR #37 change; do not close parent Issues prematurely.
4. After P2.5 acceptance, execute P2.6 Issues #47–#51.
5. Execute P2.7 Issues #52–#55 and deliver remaining F04/F07 requirements before V1.0 release sign-off.

## 7. Evidence ownership and update policy

- GitHub Issues are the atomic task and closure ledger.
- PRs contain reviewed code/documentation changes and reference their Issues.
- GitHub Actions runs provide exact-commit evidence only for jobs that actually executed.
- This file summarizes the current state and links evidence; it does not replace live issue/PR/run inspection.
- Update this file in the same PR as a material stage-state change or immediately after the corresponding acceptance/merge evidence is available.
- When evidence changes, replace stale status rather than appending contradictory claims. Preserve historical failure/root-cause details only when useful and label them as historical.
