# SunshineCloud Launcher — Engineering Rules for Agents

This file is the repository-level source of truth for agent-assisted development. Read it before changing code.

## 1. Required startup audit

At the beginning of every task or new agent session:

1. Read this file.
2. Read GitHub Issue #34 (project ledger) and Issue #35 (Forge/P2.5 parent tracking).
3. Read the relevant open child Issues and the latest PR description, reviews, comments, and changed files.
4. Resolve the PR's current head SHA and base branch. Never assume a SHA from a prior conversation is still current.
5. Inspect the latest GitHub Actions runs for that exact head, including failed job logs. Do not treat older-head runs as current evidence.
6. Compare the actual repository state with the roadmap and acceptance criteria before deciding what to do next.

Do not ask the user to repeat decisions or information already recorded in repository documentation, Issues, or PRs.

## 2. Official documentation before implementation

For third-party tools, libraries, runtimes, package managers, drivers, APIs, and command-line options:

1. Consult the vendor's official documentation **before** implementation or proposing a workaround.
2. Confirm the documentation applies to the exact version bundled or targeted by this repository.
3. Record the official documentation URL, relevant option/API, version, and checked date in the related Issue or PR.
4. If official documentation is ambiguous, inspect upstream source/release notes and run a minimal reproducible experiment. Clearly distinguish documented behavior from experimental findings.
5. Do not invent flags, environment variables, configuration keys, compatibility claims, or command syntax from memory.
6. After implementation, add regression tests that exercise the real integration path, not only mocks of the intended behavior.

Preferred official references:
- Micromamba: https://mamba.readthedocs.io/en/latest/
- uv: https://docs.astral.sh/uv/
- PyTorch installation/version matrix: https://pytorch.org/get-started/previous-versions/
- TorchAudio installation and compatibility: https://docs.pytorch.org/audio/stable/installation.html
- NVIDIA CUDA compatibility: https://docs.nvidia.com/deploy/cuda-compatibility/
- Debian packaging: https://www.debian.org/doc/debian-policy/

## 3. Issue, branch, PR, and evidence discipline

- Split work into small, independently verifiable Issues. Each Issue must state scope, acceptance criteria, tests, dependencies, and out-of-scope items.
- Implement on a task branch and submit a PR. Never push directly to `main`.
- Keep Issue/PR records synchronized with actual code and CI evidence. Record commit SHA, exact tested head SHA, workflow/run IDs, relevant job conclusions, and limitations.
- Close an Issue only after all of its acceptance criteria pass on the current exact head. Otherwise leave it Open with the remaining work clearly stated.
- A green unrelated workflow, a mergeable PR, or a passing old-head run is not acceptance evidence.
- Never merge a PR without explicit user authorization. PR #37 is not authorized for merge unless the user explicitly says so.
- Do not delete or weaken tests, skip acceptance jobs, or relax security checks merely to obtain a green workflow.

## 4. Architecture and runtime invariants

- Product scope for V1.0: AUTOMATIC1111, Stable Diffusion WebUI Forge, and ComfyUI.
- Platform Core owns shared lifecycle/runtime primitives. Each application has an independent Adapter and Manifest. Forge must not inherit or import internal implementations from the AUTOMATIC1111 or ComfyUI adapters.
- Micromamba is a standalone executable and does not require a populated Base environment or a default Python. Keep Base intentionally empty: never install Python, pip, or application dependencies into Base. Root Prefix is `/opt/sunshinecloud` and owns only the Micromamba/uv binaries, shared package cache, configuration and named-environment directories; each application's Python lives only in `/opt/sunshinecloud/envs/<app>`. Preserve any legacy Base Python found during upgrade without using or modifying it.
- uv is used through Micromamba's native `use_uv` integration in the YAML `pip:` section. Do not bypass Micromamba with direct `uv pip install`, bare `pip install`, or `python -m pip install` in production runtime code.
- Set and verify Micromamba's effective `use_uv: true` configuration. Use the native `--use-uv` option where supported to make the intended package manager explicit.
- YAML `pip:` entries are requirement-file entries, not arbitrary CLI arguments. Do not put CLI flags into the requirement list. Use documented uv environment variables/configuration instead: `UV_BUILD_CONSTRAINT` for build constraints, `UV_NO_INDEX` and `UV_FIND_LINKS` for an isolated wheelhouse, and `UV_CONFIG_FILE` pointing to a temporary uv config containing `[pip] no-deps = true` when dependency resolution must be disabled. Do not invent `UV_NO_DEPS`; it is not a documented uv environment variable.
- Use official PyTorch as the primary index (`UV_INDEX=<selected PyTorch wheel index>`) and official PyPI as the default/fallback (`UV_DEFAULT_INDEX=https://pypi.org/simple`). This preserves PyTorch wheel priority while resolving ordinary dependencies from PyPI. Do not reverse this priority, introduce mirrors, proxy indexes, or third-party artifact URLs.
- Every application has an independent service account, environment, data directory, lock, and lifecycle state.
- Preserve user data on normal upgrade/uninstall. Destructive purge must be explicit.
- Every adapter installation and first-time launch must preload its manifest-declared default model before service start. There is no standalone model-download command. Model downloads are staged and SHA-256 verified before activation; bytes live in a root-owned shared store, per-app references are recorded, and adapters expose the model through their native data paths. Normal uninstall preserves the reference/data; explicit purge releases only that app's reference and must not delete shared bytes still in use.
- Before every service process start, including Supervisor auto-restarts, verify the managed model link and immutable shared-file metadata and validate the recorded CUDA backend against visible GPU/driver/compute-capability policy. CUDA software installation is allowed without a GPU; CUDA service start is deferred until compatible hardware is visible. Do not hash multi-gigabyte model weights on every restart; use the install-time SHA-256 plus root-owned immutable metadata for fast preflight.
- Keep source, environment, configuration, and user data separate. Fresh A1111 source is `/app/stable-diffusion-webui`; preserve and use a valid existing `/apps/automatic1111` checkout in place only when the fresh path is absent. If both paths exist or the legacy tree is unsafe, fail safely; never move/delete either tree silently. All named environments use `/opt/sunshinecloud/envs/<app>`. Do not silently move or delete existing installations.
- Upgrades and migrations require preflight, backup, validation, atomic switch, rollback, and restoration of the prior service state.

## 5. PyTorch and CUDA acceptance rules

Every adapter must cover exactly the required backend set unless an approved architecture decision changes it:

- CPU
- CUDA 12.6 (cu126)
- CUDA 12.8 (cu128)
- CUDA 13.0 (cu130)

Every backend Manifest must pin a complete family: `torch`, `torchvision`, and non-null `torchaudio`; it must also declare the exact Python ABI, official wheel index, matching CUDA build metadata, Linux NVIDIA driver compatibility floor, recommended/full Toolkit driver, and compute-capability/hardware policy. Keep the CUDA minor-compatibility floor distinct from the Toolkit's recommended driver. Do not silently substitute a CPU expectation for a CUDA backend. Hardware policy must be grounded in NVIDIA official release notes and the actual PyTorch wheel's compiled architecture list.

For the current candidate family, official PyTorch documentation lists:
- torch 2.11.0
- torchvision 0.26.0
- torchaudio 2.11.0
- CPU, cu126, cu128, and cu130 wheel indexes

This is a compatibility candidate, not a production approval by itself. Exact-head application dependency/import/deployment tests are still required for each adapter/backend combination.

Interpret validation evidence precisely:
1. Hardware/driver detection.
2. CUDA software wheel installation and build metadata (including `torch.version.cuda`).
3. Actual CUDA tensor operations and synchronization on physical NVIDIA hardware.
4. Real application/model inference on physical hardware.

Hosted CI may prove wheel resolution, Python ABI, imports, and metadata. It must never claim physical GPU tensor execution or model inference unless those operations actually ran on a physical GPU. A CUDA 13.0 wheel should report `torch.version.cuda == "13.0"`; CPU should report `None`.

CUDA 13 hardware eligibility and driver floors must be checked against current NVIDIA official documentation. Do not infer hardware compatibility from the wheel's CUDA build version.

## 6. Quality and reporting

- Prefer root-cause fixes over log suppression, retries, or weakened assertions.
- Test success paths, failure paths, rollback, permissions, idempotency, stale-run protection, and data retention.
- Distinguish verified facts, hypotheses, and pending work.
- Report completed work, incomplete work, exact evidence, and the next concrete action.
- If context is nearing its limit, first update #34/#35 and affected Issues/PRs with the latest head SHA and state, then provide a handoff prompt containing the exact next steps.
- The repository is the durable project memory; chat history is not a substitute.
