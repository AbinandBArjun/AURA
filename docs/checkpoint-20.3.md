# Checkpoint 20.3 — Security and dependency hardening

Proposed verdict **PASS WITH LIMITATIONS**. Work began on clean, synchronized `6331b54b78757851456afe8646c5085dad58237b` with an empty index and no unfinished Git operation. Disk checks exceeded the 10 GiB safeguard. Docker 29.9.2 and Ollama 0.40.16 were already running. Ollama stayed on `127.0.0.1:11434` with the original `qwen2.5:3b` digest. [Architecture audit](checkpoint-20.1.md) · [Generation reliability](checkpoint-20.2.md) · [Local deployment](deployment-readiness.md)

## S04 — Research workspace scope

**Remediated within the local-first scope.** The controlled baseline used temporary SQLite, two synthetic workspaces and the real Research API, service and researcher node with synthetic retrieval results. A request from the active context for the other workspace caused retrieval in workspace 2, returned a citation for `workspace-2.pdf`, and persisted a run assigned to workspace 2. The API has no Research history or completed-report read route. The controlled run kept model calls and private documents out of the test.

The API still accepts the documented `workspace_id` field. It compares that field with the same server-derived workspace used by Documents, Search, RAG and Conversations. A mismatch returns the same fixed 404 for both an existing foreign ID and a nonexistent ID, before graph initialization, retrieval or run creation. Request validation rejects extra fields. The graph and persistence receive the server-derived ID. Tests verified successful scoped citations and persistence, rejection of mismatched and nonexistent IDs, no foreign run or retrieval, rejected extra fields, and the existing 422 response for whitespace-only research questions. This is a local workspace boundary. It carries no claim of authenticated tenant isolation. [Research route](../backend/app/api/routes/research.py) · [Workspace dependency](../backend/app/api/dependencies.py) · [Research API tests](../backend/tests/test_research_api.py)

## S05 — Error disclosure

**Partially remediated.** The baseline selection had one pass and eight expected assertion failures. It reproduced raw document error details in immediate responses, SQL processing state and historical document listings. Search returned a 404 with a synthetic internal exception message, and the Research route returned 422 for a synthetic unexpected `ValueError` through its raw-detail mapping.

| Surface | Before | Verified correction |
| --- | --- | --- |
| Document PDF reading | HTTP 422 and persisted parser details | Known PDF/file errors return a fixed 422, and the stored state contains the same safe message. Unexpected parser exceptions propagate to the server error boundary. |
| Document indexing | HTTP 503 and persisted raw text for both vector-store and programming errors | A known Qdrant client failure returns a fixed 503. An unexpected indexing error returns generic 500. Both preserve `index_failed` with safe persisted state. |
| Historical document listing | Serialized the stored error verbatim | Projects a fixed message based on status. Historical records remain untouched. |
| Search | Broad `ValueError` mapping to 404 with raw details | Fixed 404 details for missing workspace or empty query. Other exceptions reach the non-debug server error boundary. |
| Research | Broad `ValueError` mapping with raw details | Named validation and workspace errors keep 422/404. Unexpected route-level errors return generic 500. The existing graph-failure state and fixed 503 remain. |

Document and Research warnings include stage or operation, exception class and local numeric identifiers. Application warnings and API tests verified the absence of synthetic dependency text. RAG and Conversations retain the 20.2 domain mappings and generation diagnostics. Workspace bootstrap failures roll back and propagate; readiness responses expose category values. The non-debug framework supplies generic 500 responses. Internal Uvicorn, framework, or third-party tracebacks can still contain exception details, and framework validation can reflect values supplied by the requester. Historical error text can remain in SQL or backups with privileged access. Any historical rewrite or broader logging policy needs a separate review. [Document routes](../backend/app/api/routes/documents.py) · [Document serialization](../backend/app/schemas/document.py) · [Search route](../backend/app/api/routes/search.py) · [Research service](../backend/app/services/research_service.py) · [Readiness](../backend/app/core/readiness.py)

## S02 — Hosted CI Qdrant binding

**Pending hosted verification.** The integration job previously published `6333:6333` without an explicit host address. The runner passes the service mapping to Docker's port-publication option. The runner-owned database uses synthetic fixtures and has no configured API key. A host-wide publish was unnecessary because the health probe and pytest run on the runner host. The new job uses `127.0.0.1:6333:6333` and sets `QDRANT_URL` for both readiness and tests. A local disposable container using the same pinned Qdrant image and exact mapping reported a single IPv4 loopback endpoint, became ready and passed all 11 integration cases. Portable verification retains its separate loopback and ephemeral API-key setup. Application Compose networking is unchanged. [Core CI](../.github/workflows/ci.yml) · [GitHub runner implementation](https://github.com/actions/runner/blob/main/src/Runner.Worker/Container/DockerCommandManager.cs)

## S01 — Dependency drift

**Partially remediated.** The published 20.2 hosted installation logs and the Windows test environment confirm actual drift for five API and graph dependencies. Core and integration now use the same five constraints, matching the approved Linux backend lock and the Windows test environment.

| Package | Published hosted 20.2 | Constrained CI version |
| --- | --- | --- |
| FastAPI | 0.165.2 | 0.165.0 |
| HTTPX | 0.29.0 | 0.28.1 |
| LangGraph | 1.2.25 | 1.2.24 |
| pydantic-settings | 2.16.4 | 2.16.3 |
| Uvicorn | 0.55.0 | 0.54.0 |

All five versions installed cleanly in a disposable Linux Python 3.12.16 environment, imported successfully and passed `pip check`. The Windows full suite used all five versions. Cache inputs include both CI files. The attempted Linux full dry run was stopped after pip began fetching large CUDA package wheels. The targeted installation avoided a repeat. Full hosted dependency installation is pending. Windows development, other CI dependencies and the portable workflow retain their range-based inputs. Platform choices remain distinct, including Linux production's locked CPU Torch and the hosted resolver's PyPI selection. The production image lock and atomic publication path remain unchanged. [CI constraints](../backend/constraints-ci.txt) · [Production lock](../backend/requirements.linux-cpu.lock) · [Prior hosted resolution](https://github.com/AbinandBArjun/AURA/actions/runs/47767584685)

## S03 — npm lifecycle policy

**Remediated for the exercised frontend installation paths; hosted build pending.** The lock identifies install scripts for esbuild 0.25.12 and Darwin-only optional fsevents 2.3.3. On Windows the locked esbuild platform binary was present with scripts disabled, and fsevents was absent. Clean script-disabled installs and production builds succeeded on Windows Node 24.18.0/npm 11.16.0 and in the pinned Linux amd64 frontend build image. The Linux image retained runtime UID/GID 101:101. CI, Docker and the documented local command now pass `--ignore-scripts` explicitly. The explicit build command still runs. The package manifest and lock are unchanged. This verifies the current locked build on Windows and Linux, with other platforms and future lock changes outside the result. [CI workflow](../.github/workflows/ci.yml) · [Frontend Dockerfile](../frontend/Dockerfile) · [npm option](https://docs.npmjs.com/cli/v11/commands/npm-ci/#ignore-scripts)

## Advisory checks and I01

On 2026-12-07, npm 11.16.0 reported zero advisories against the isolated frontend lock tree, including development and optional entries represented in the lock. Online OSV API v1 returned no advisory matches for 92 public PyPI name/version pairs from the Linux production lock. The Torch CPU local version suffix was normalized for the PyPI lookup. These lookups do not establish exploitability, scanner completeness, or coverage of OS packages, images, the entire hosted resolver result, or private runtime state. No source, credentials or internal configuration were submitted. [npm audit](https://docs.npmjs.com/cli/v11/commands/npm-audit/) · [OSV API](https://google.github.io/osv.dev/api/)

**I01 remains informational.** The unchanged NGINX normalized `/api/v1` proxy remains within the local-first boundary. The prior loopback routing evidence is retained. No public proxy authorization or raw-path security rule was added. [NGINX location](../frontend/nginx.conf) · [Prior routing checks](checkpoint-18.7.md#supported-workflows-and-results)

## Verification and evidence

- New verification passed **133 focused tests**, **970 Core tests** with **17 skipped / 11 deselected**, and **11 live integration tests** with **987 deselected**. Integration used the disposable loopback-only Qdrant container and the verified offline model bundle. Core skips were four Windows symlink cases, six POSIX Bash cases and seven opt-in PostgreSQL cases.
- A fresh local portable candidate passed all **20** blocking comparisons with zero metric deltas, failures or policy warnings. All **180** ranking orders were unchanged, with **49** score-only differences. Its SHA-256 was `286e614e0c2148e5041f756429b15f54050d566eec2d2fc93e4b4badf430d96f`. The client emitted the expected ephemeral-key warning on loopback HTTP. The benchmark reused verified assets offline and exercised valid PDF extraction and retrieval through the unchanged policy. The published 20.2 hosted result remains separate, with **144** score-only differences.
- Owned resources were removed and the initial 20-entry Docker inventory matched exactly afterward. Sampled free disk was at least 58.33 GiB. Shared build cache was retained. There was no model download, Ollama restart, or change to the existing development containers and volumes.
- Initial Windows cache and directory sandbox errors were resolved with approved access to the isolated workspace. The clean install and build passed. The Linux pin check also passed after removing a PowerShell here-document line-ending error from the verification harness. Neither issue changed the production implementation.
- The protected retrieval settings, model manifests, dependency locks, trusted policy, corpus, judgments and baseline artifacts remained unchanged. Prior D04 remediation and D02 open status remain. R02 still documents bounded overlap, atomic writes and the ambiguous replay limitation. [Checkpoint 20.2 hosted result](checkpoint-20.2.md#regression-and-retrieval-quality) · [Hosted Core baseline](https://github.com/AbinandBArjun/AURA/actions/runs/47767584685) · [Hosted quality baseline](https://github.com/AbinandBArjun/AURA/actions/runs/47767584561)
