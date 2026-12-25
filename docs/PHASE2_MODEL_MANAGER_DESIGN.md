# Phase 2.1 — Model Manager Architecture Design

**Status:** Draft for architecture review  
**Scope:** P2.1 codebase survey and target architecture only  
**Baseline:** `main` at `3d0a73b57c19e23840b9deff3675563c03a9a11d` (2026-12-25)  
**Change boundary:** This document is the only proposed repository change. No runtime source, tests, packaging, dependencies, workflows, or installed-system state are modified.

## 1. Goals and non-goals

### Goals

1. Establish one platform-owned model inventory and content store independent of any one AI application.
2. Support safe acquisition, import, checksum verification, registration, runtime attachment, listing, and removal.
3. Allow multiple supported runtimes to refer to the same model bytes without copying multi-gigabyte files.
4. Preserve existing AUTOMATIC1111 data and the documented legacy command during an incremental migration.
5. Make model provenance, integrity level, compatibility metadata, and runtime references inspectable.
6. Keep model files and metadata as untrusted input; never execute model payloads or provider-supplied instructions.

### Non-goals for P2.1

- No implementation or runtime code changes.
- No automatic migration or relocation of existing model files.
- No new ComfyUI, Forge, Ollama, or llama.cpp adapters.
- No claim that every model format or runtime is supported in the first implementation.
- No automatic model recommendations based on unverified hardware heuristics.
- No bundled model catalogue or copyrighted model redistribution.
- No release, Debian dependency, service-manager, or account changes in this design-only stage.

## 2. Codebase survey — observed current state

The following observations are based on the current `main` source tree at the baseline SHA above.

| Area | Current implementation | P2.1 implication |
|---|---|---|
| Application registry | `manifest.py` loads strict JSON manifests from `/etc/sunshinecloud/apps` before package manifests. The schema requires per-application application, environment, and data paths. | Keep application manifests for runtime lifecycle. Do not overload them as the global model catalogue or model database. |
| Adapter contract | `adapters/base.py` defines application lifecycle operations; `adapters/__init__.py` registers only AUTOMATIC1111. | Model storage should be a platform service, not duplicated in each adapter. Adapters should expose attachment capabilities through a separate narrow contract. |
| A1111 deployment | `Automatic1111Adapter` installs a pinned source checkout, prepares persistent data, configures a non-root service, and uses Supervisor. | Integrate through an explicit A1111 path adapter while preserving existing install/start/upgrade behavior. |
| Existing model detection | `_has_checkpoint()` checks `.safetensors` and `.ckpt` in `/var/lib/sunshinecloud/automatic1111/models/Stable-diffusion`, the corresponding application path, and the legacy root `model.ckpt`. | Initial A1111 integration must keep this detection behavior valid for both legacy files and attached managed models. |
| Existing downloader | `cli.py` hard-codes `download-model automatic1111 meinamix-v11`, one Hugging Face URL, one filename, one SHA256, and an `aria2c` invocation. It writes directly into A1111's data directory. | Preserve this command as a compatibility shim; move its implementation behind the future Model Manager only after behavior and permissions are covered by tests. |
| Persistent data | `permissions.py` declares A1111 persistent entries including `models`; `prepare_user_data()` migrates application data into `/var/lib/sunshinecloud/automatic1111` and creates validated symlinks. | Existing user data is authoritative and must not be moved, renamed, or deleted as a side effect of installing the manager. |
| Path safety | `assert_no_symlink_components()`, persistent-tree symlink validation, ownership/mode checks, and transactional migration rollback already exist. | Reuse the security intent, but design a model-specific path policy; do not assume the current A1111 data-tree helper is a generic object-store implementation. |
| Runtime service | Supervisor configuration runs A1111 as non-root `sdwebui`. | Shared objects must be readable/traversable by runtime accounts but not writable by them. The current source does not establish a shared model-reader group. |
| Dependencies | `pyproject.toml` has no Python runtime dependencies. The Debian package already depends on `aria2`. | Prefer Python standard library and SQLite for the first registry implementation. Do not add a database server or Python ORM dependency without a separate decision. |
| Tests | Unit tests cover CLI, manifest, A1111 lifecycle, permissions, migration, and Supervisor behavior. | Add isolated registry/storage/provider tests before any live-model or runtime integration tests. |

### Not implemented today

- No general model catalogue or model metadata schema.
- No provider abstraction for Hugging Face, CivitAI, or arbitrary HTTPS sources.
- No download-task registry, progress state, pause/cancel API, or independent retry/recovery lifecycle.
- No generic model import, scan, validation, integrity report, or content-addressed object store.
- No shared model root across applications.
- No runtime-to-model reference table, safe detach, or reference-aware deletion.
- No generic model format/architecture/quantization compatibility model.
- No ComfyUI, Forge, Ollama, or llama.cpp runtime adapter in the current source tree.

## 3. Architectural decisions proposed

### 3.1 Separation of responsibilities

Introduce a platform-level Model Manager with five independently testable domains:

1. **Catalogue and metadata** — stable model identity, descriptive metadata, source provenance, format, architecture, license and integrity status.
2. **Acquisition** — provider/source resolution, download task lifecycle, staging, retries, and checksum calculation.
3. **Object storage** — immutable content-addressed bytes and safe filesystem operations.
4. **Registry and references** — transactional records connecting model identities, stored artifacts, and runtime attachment points.
5. **Runtime integration** — small adapters that map a registered model to a runtime-specific directory/filename and detach it safely.

An application adapter must not own download logic or delete shared model bytes. The Model Manager must not know how to install or start an AI application.

### 3.2 Proposed filesystem layout

Use a new platform-owned root, separate from every application's mutable data directory:

```text
/var/lib/sunshinecloud/
├── models/                              # platform-owned model manager root
│   ├── registry.sqlite3                 # authoritative transactional registry
│   ├── objects/
│   │   └── sha256/
│   │       └── ab/
│   │           └── <full-sha256>        # immutable model artifact bytes
│   ├── staging/
│   │   └── <task-id>/                   # incomplete downloads/imports only
│   ├── quarantine/                      # failed or suspicious objects; not attachable
│   └── backups/                         # registry backup/upgrade support
└── automatic1111/                       # existing application-owned persistent data
    └── models/
        └── Stable-diffusion/            # existing A1111 path remains supported
```

The object path is derived only from a validated SHA256 digest, never from a user-supplied filename. The original filename is metadata and is used only when creating a validated runtime-facing attachment name.

The proposed registry is SQLite because the first deployment is a single-host Linux platform, SQLite is in the Python standard library, and atomic transactions are needed for reference changes and deletion. The database is authoritative for model identities and references; filesystem presence alone does not mean that an object is registered or safe to attach.

### 3.3 Storage and permissions

- The manager service/CLI performs writes as root through administrator-authorized operations.
- Object files are immutable after finalization; never modify an object in place.
- Runtime service accounts receive read/traverse access only. They must not be able to replace, rename, or delete object bytes or registry state.
- A dedicated shared read-only group (proposed name: `sunshinecloud-models`) is a candidate for granting access to objects. This group does not currently exist; its creation, service-account membership, package scripts, and ACL/mode policy require a separate implementation review.
- Do not use the existing `sdwebui` group as the platform-wide sharing abstraction.
- Proposed object directory/file modes are group-readable and not group-writable (for example directories `2750`, files `0640`), subject to validation against each runtime's service account and Debian filesystem semantics.
- Staging is private to the manager and must not be readable by application services until validation succeeds.
- Every path operation must reject traversal, unexpected symlink components, non-regular files, and path escapes. Open source/destination files without following symlinks where supported; use exclusive creation and atomic rename.
- Never extract archives in the initial single-file implementation. If archive/container formats are added later, extraction requires explicit path, link, size, and file-count limits.

### 3.4 Content identity versus model identity

A model may have a human-facing identity (for example, a repository model/version) and one or more byte artifacts. These are not the same identity:

- **Model ID:** stable platform UUID/opaque identifier for the logical model/version.
- **Artifact ID:** SHA256 digest of exact bytes.
- **Runtime reference:** a record linking a model/artifact to a runtime-specific target path.

Content addressing deduplicates identical files even when they have different names or source URLs. It does not imply that two logical models are semantically equivalent.

For the first implementation, support one-file artifacts end-to-end. Keep the schema extensible for multi-file models (GGUF shards, tokenizer/config bundles) but do not claim multi-file atomic attachment until it is separately designed and tested.

## 4. Metadata and registry model

Use SQLite with schema migrations and foreign keys enabled. Store query-critical fields in typed columns; keep provider-specific/raw metadata in bounded JSON text after validation. Never treat downloaded metadata as executable configuration.

### 4.1 Proposed logical entities

| Entity | Important fields | Purpose |
|---|---|---|
| `models` | `id`, `display_name`, `model_type`, `architecture`, `format`, `quantization`, `license`, `created_at`, `metadata_json` | Logical model/version and user-visible description. |
| `artifacts` | `sha256` (primary key), `size_bytes`, `relative_object_path`, `verification_status`, `created_at` | Immutable byte object and its integrity evidence. |
| `model_artifacts` | `model_id`, `sha256`, `role`, `ordinal` | One model may consist of one or more artifacts; v1 workflow initially enforces one. |
| `sources` | `id`, `provider`, `canonical_url`, `upstream_model_id`, `upstream_revision`, `declared_sha256`, `license_url`, `retrieved_at` | Provenance, without storing secrets in URLs or logs. |
| `downloads` | `id`, `source_id`, `state`, `staging_path`, `bytes_received`, `expected_size`, `expected_sha256`, `actual_sha256`, `error_code`, timestamps | Recoverable acquisition task. |
| `runtime_references` | `id`, `model_id`, `sha256`, `runtime_id`, `target_path`, `link_type`, `state`, timestamps | Tracks every managed attachment and prevents unsafe deletion. |

Use foreign keys and uniqueness constraints for artifact hashes and runtime target paths. Database updates affecting model registration, references, or removal must run in explicit transactions. Filesystem operations cannot participate in SQLite transactions, so use a journaled state machine and compensating recovery steps (see section 8).

### 4.2 Metadata vocabulary

Initial extensible vocabulary:

- Model type: `checkpoint`, `lora`, `vae`, `controlnet`, `embedding`, `clip`, `diffusion_model`, `llm`, `other`.
- File format: `safetensors`, `ckpt`, `pt`, `pth`, `gguf`, `onnx`, `bin`, `other`.
- Architecture: free-form validated identifier with known aliases/catalogue values added over time (for example Stable Diffusion 1.x, SDXL, Flux, Llama); do not infer a definitive architecture from extension alone.
- Quantization: nullable structured value (method/bits/group size when known); do not parse it from filenames as authoritative metadata.
- License: declared SPDX identifier where available, otherwise an explicit `unknown`/URL/text state. A model being downloadable does not establish permission to redistribute it.
- Integrity: `verified_sha256` (matches an independently declared trusted digest), `computed_sha256` (digest computed but no trusted expected digest supplied), `mismatch`, or `unknown`. TLS transport alone is not a publisher signature and must not be labeled publisher-verified.

Metadata fields must distinguish user-provided claims, provider-declared claims, and platform-verified facts.

## 5. Acquisition and download lifecycle

### 5.1 Source/provider boundary

Define a provider interface that resolves a user/catalogue source into a normalized acquisition descriptor:

- Provider key and canonical model/version identifier.
- HTTPS download URL (or a short-lived URL resolved just before transfer).
- Declared file name and optional size.
- Expected SHA256 only when the provider/source supplies a usable trusted digest.
- Provenance and license metadata with an explicit trust/source label.

Initial scope should be deliberately small:

1. Direct HTTPS URL with optional user-supplied expected SHA256.
2. The existing MeinaMix preset as a compatibility fixture/source.
3. Hugging Face provider integration only after URL revision, gated/private repositories, LFS behavior, and checksum availability are tested.

CivitAI API/token integration is not a P2.1 prerequisite. It needs a separate credential design (secret storage, redaction, token scope, rate limits, and expiring download URLs) before implementation.

Do not silently fall back to mirrors or alternate files. Redirects must remain HTTPS; reject unsafe schemes, local file URLs, loopback/link-local/private-network destinations unless an explicit trusted local-import workflow is designed. Protect against DNS rebinding and redirect-based SSRF by validating each resolved destination at connection time in the eventual downloader.

### 5.2 Download state machine

Proposed states:

`queued → resolving → downloading → verifying → registering → completed`

Terminal/exception states:

`failed`, `cancelled`, `quarantined`.

- Download only into a task-specific staging directory on the same filesystem as the object store, so finalization can use atomic rename.
- Record expected size/hash when known and actual bytes/hash after transfer.
- Resume only when the downloader can prove that the partial file belongs to the same immutable source/revision and the server's validators (ETag/Last-Modified/Range behavior) are consistent. Otherwise discard or restart the partial transfer; do not append blindly.
- A completed transfer is not registered until it is a regular file, size limits pass, the SHA256 is computed, and any expected digest matches.
- A checksum mismatch moves the file to quarantine (or removes it after recording a minimal diagnostic); it must never be attached.
- Registration is idempotent by digest. If an object with the digest already exists, verify its type/size and reuse it rather than overwrite it.
- Never put provider tokens in process arguments, URLs persisted in logs, operation transcripts, exception text, or user-visible progress.
- Progress should expose bytes, total if known, rate, and state; do not require a long-running daemon in v1. A synchronous CLI operation can persist state and be safely inspected/retried after interruption.

### 5.3 Integrity and provenance policy

- A computed SHA256 detects later corruption and enables deduplication.
- An expected SHA256 from a trusted, independently obtained catalogue/source is needed to claim digest verification.
- A checksum copied from the same untrusted response as the model file only proves consistency with that response, not publisher authenticity.
- A mismatch is a hard failure; never offer an automatic “accept anyway” path for a declared expected digest.
- Keep source URL, provider ID/revision, retrieval time, expected/actual digest, and the trust level used to authorize the file.

## 6. Runtime attachment and shared references

### 6.1 Reference-based integration

A model is stored once in the platform object store and attached into each runtime's expected model directory using a managed link (prefer a relative symlink where supported; hardlinks are not the default because cross-filesystem behavior and lifecycle semantics are less explicit).

A runtime adapter must declare:

- Supported model types/formats/architectures.
- Mapping from model metadata to a safe relative target directory.
- Target filename policy and collision behavior.
- Whether the runtime scans the path dynamically or needs restart/reload.
- Read-only access requirements and service-account identity.

The Model Manager validates that the target is within the registered runtime's allowed model root. No user-controlled absolute target path is accepted.

### 6.2 Initial AUTOMATIC1111 mapping

Current observed A1111 checkpoint path is:

`/var/lib/sunshinecloud/automatic1111/models/Stable-diffusion/`

Initial attachment mapping:

- `checkpoint` → `models/Stable-diffusion/<validated-filename>`
- Additional A1111 categories (LoRA, VAE, embeddings, ControlNet) remain disabled until their exact upstream path and scanning behavior are verified against the pinned A1111 commit and integration tests.
- The existing application source `models` path is already migrated/symlinked to A1111 persistent data by `prepare_user_data()`; do not create a second competing directory symlink.
- Keep existing manually placed files visible and startable. The first migration does not automatically ingest or relocate them; offer a later explicit scan/import/attach operation with a dry-run report.

The existing `download-model automatic1111 meinamix-v11` command remains supported. In a later implementation phase it should call the manager to download/register/attach the same preset, retaining its arguments, output expectations where practical, checksum policy, and safe error behavior.

### 6.3 Safe deletion semantics

Expose separate operations:

- **Detach:** remove one runtime reference and its managed link; never delete model bytes.
- **Remove model registration:** remove the logical model only when no runtime references remain and no other model record references its artifacts.
- **Garbage collect object:** delete bytes only when no model, reference, active download, or recovery journal references the digest.

A user-facing `remove` command must not implicitly detach from multiple runtimes or delete bytes. Require explicit confirmation for destructive operations and show all affected runtime references. Reject deletion if the registry is inconsistent or reference state is unknown. Manual files not owned by the registry must never be removed by manager cleanup.

## 7. CLI/API proposal (not implemented)

Keep existing lifecycle command contracts. Add a separate noun-based namespace in a future implementation:

```text
sunshinecloud models list [--type TYPE] [--runtime RUNTIME]
sunshinecloud models info MODEL_ID
sunshinecloud models import PATH [--name NAME] [--type TYPE] [--sha256 DIGEST]
sunshinecloud models download SOURCE [--name NAME] [--sha256 DIGEST]
sunshinecloud models verify MODEL_ID
sunshinecloud models attach MODEL_ID --runtime RUNTIME [--target-category CATEGORY]
sunshinecloud models detach MODEL_ID --runtime RUNTIME
sunshinecloud models remove MODEL_ID                 # refuses while referenced
sunshinecloud models gc [--dry-run]
sunshinecloud models tasks [--state STATE]
sunshinecloud models task-info TASK_ID
```

These are proposal names, not committed CLI promises. The exact syntax and whether `models gc` is exposed to ordinary administrators should be decided after a CLI usability review. Existing `download-model` must not disappear as part of the first manager release.

## 8. Crash consistency and recovery

SQLite provides atomic metadata transactions, but not atomic filesystem/database transactions. Use explicit intermediate states and a recovery journal:

1. Create a download/import task row in `queued`.
2. Write bytes only below the task's staging directory.
3. Verify the file and calculate digest.
4. Acquire a per-digest lock; atomically move into the digest-derived object path if absent.
5. In a SQLite transaction, insert/reuse artifact, model, model-artifact and source rows; mark task completed.
6. For attachment, create the link in a temporary sibling name, validate ownership/path/type, atomically rename to final target, then commit the reference row. If DB commit fails, remove only the temporary/new link created by this operation.
7. At startup or explicit `doctor`, reconcile stale task rows, staging directories, unreferenced object files, missing objects, dangling links, and incomplete attachment operations. Reconciliation defaults to report-only; destructive cleanup requires explicit operator action.

The implementation must be idempotent after interruption at every boundary. Tests must inject failures before/after object rename, database commit, link creation, and reference commit.

## 9. Security and operational requirements

- Administrator authorization for download/import/attach/detach/remove/GC initially; read-only list/info can be available to the management group after permission review.
- Never run model files, archives, scripts, notebooks, or metadata.
- Validate model names and filenames; reject separators, dot segments, control characters, reserved names, and ambiguous Unicode normalization collisions.
- Use digest-derived object paths; never trust a source filename as a storage path.
- Require HTTPS for remote downloads; do not silently disable certificate validation.
- Redact credentials and signed query strings from logs and persisted provenance.
- Apply configurable maximum file size and free-space preflight; avoid loading model files into memory.
- Protect registry and staging paths from symlink traversal and untrusted writes.
- Verify ownership, modes, regular-file status, and digest before attach and before destructive GC.
- Use per-task/per-digest locking to avoid concurrent duplicate downloads and races.
- Preserve existing model files and A1111 data through package upgrade/uninstall; platform uninstall policy must not purge shared models by default.
- Do not infer that a file is safe, licensed, compatible, or authentic merely because its extension or provider URL looks familiar.

## 10. Incremental implementation plan and gates

| Stage | Scope | Required exit evidence |
|---|---|---|
| P2.1 (this document) | Current-code audit, target architecture, data/security/lifecycle decisions. | Human architecture review; unresolved decisions recorded. |
| P2.2 | Registry schema/migrations, object-store primitives, metadata validation, lock/recovery design. No runtime attachment yet. | Unit tests for schema, digest paths, atomic writes, symlink/path attacks, deduplication, corruption, crash recovery. |
| P2.3 | Direct HTTPS acquisition and explicit local import, persisted tasks, checksum policy, progress/retry. | Offline/mock HTTP tests, resume validation, checksum mismatch, credential redaction, size/free-space, interruption tests. |
| P2.4 | A1111 checkpoint adapter, legacy command shim, attach/detach/reference-aware remove. | Existing A1111 regression suite, old path compatibility, no-copy attach, non-root read-only access, safe deletion tests. |
| P2.5 | Provider expansion and model-type support (Hugging Face/CivitAI; LoRA/VAE/GGUF etc.) according to validated runtime capability. | Provider-specific integration fixtures and per-format/per-runtime compatibility tests. |
| P2.6 | ComfyUI/Forge/llama.cpp adapters and shared model mappings, each separately scoped. | Runtime-specific install/scan/attach/inference evidence; no cross-runtime compatibility assumptions. |

No stage automatically authorizes the next. Each requires review of its design, compatibility impact, and test evidence.

## 11. Open decisions for review

1. **Registry root and ownership:** approve `/var/lib/sunshinecloud/models` and the proposed dedicated read-only group, or choose another policy that supports multiple isolated service users.
2. **SQLite lifecycle:** approve SQLite as the local authoritative registry, including backup/migration behavior, or require a different state store.
3. **Initial acquisition scope:** start with direct HTTPS + local import + the existing MeinaMix preset, and defer provider APIs until credential and checksum behavior are specified?
4. **Initial format scope:** limit first end-to-end integration to single-file Stable Diffusion checkpoints (`.safetensors` / `.ckpt`)?
5. **Legacy files:** should initial integration leave manually placed A1111 models untouched and offer explicit import/attach, rather than auto-ingesting or moving them?
6. **Attachment mechanism:** approve relative symlinks into runtime model directories, subject to runtime account traversal and read-only validation?
7. **Permissions:** approve a dedicated `sunshinecloud-models` group, with runtime accounts added as read-only members, instead of reusing `sdwebui`?
8. **Model catalogue policy:** should the platform ship only metadata for redistributable/open-license models, with user-initiated downloads for all model bytes?

## 12. P2.1 conclusion

The current repository has useful foundations—strict application manifests, an adapter lifecycle boundary, A1111 persistent-data migration and symlink protections, Supervisor isolation, operation logs, and checksum-capable download tooling—but it does not yet have a reusable model-management subsystem.

The recommended direction is a platform-owned SQLite registry plus immutable SHA256-addressed object storage, with explicit source provenance, staged acquisition, per-runtime managed references, and reference-aware detach/removal. The first implementation should be deliberately narrow: preserve the current A1111 model path and legacy command, support single-file checkpoints, and add no new runtime adapter until the manager's storage and integrity invariants are tested.

**P2.1 status: `DRAFT_FOR_REVIEW`.** This document does not authorize runtime implementation, data migration, package changes, new dependencies, or Phase 2.2. Those require explicit architecture approval.
