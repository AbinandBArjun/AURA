# Checkpoint 19.2 clean installation verification

**Corrected verdict: PASS WITH LIMITATIONS.** The owner accepted the corrected execution, and the checkpoint closed after publication and hosted verification. See [D01 remediation](#d01-remediation) for the corrected execution and regression results.

**Original published-SHA verdict: FAIL.** The published procedure installed and started AURA from a fresh GitHub checkout. The browser encountered a first-use HTTP 500 on an empty database, which blocked clean-install acceptance. Subsequent upload, search, cited generation, and restart persistence succeeded. Production remediation required separate approval.

## Baseline and procedure

The primary repository was clean and its HEAD, `origin/main`, and live GitHub `main` matched `e3df07f75ba3b6755d548dae061908b551781328`. The test cloned the actual GitHub repository into a separate temporary directory and checked out that exact SHA. The clone and Git metadata measured 3,737,544 bytes. The checkout contained the tracked upload-directory placeholder, with no uploaded documents, local environment files, virtual environment, `node_modules`, or application database.

The Windows x86-64 host had 15.63 GiB physical RAM and about 3.58 GiB available at initial inspection. Docker Desktop's Linux x86-64 Engine 29.9.2 and Compose 5.6.1 reported 16 CPUs and 7.57 GiB allocated. Ollama 0.40.16 was already listening at `127.0.0.1:11434`, with `qwen2.5:3b` at 1,929,912,432 bytes. Neither service was restarted.

The [Docker runbook](docker.md#install-and-configure) generated a private synthetic password. A second invocation refused to overwrite the file and its hash stayed identical. Git ignored the environment file. The test selected loopback port 19092 and a new explicit Compose project, then validated both Compose profiles. It used fresh PostgreSQL, Qdrant, upload and model volumes. The initial database, uploads and Qdrant points were empty after startup and before the browser opened.

## Images and assets

The documented build used the approved digest-pinned Python, Node and NGINX bases and the exact existing PostgreSQL and Qdrant pins. BuildKit reused three marked steps on the first build. The backend hash-locked wheel installation, `pip check`, network-disabled imports and Alembic head probe ran. Frontend `npm ci` used the npm lock and the production build ran. The first build took 347.245 seconds through image export. Its wrapper did not retain a valid process exit code despite the build log showing all four images built. The same build was repeated with direct exit-status capture and exited 0 in 6.226 seconds, with 18 marked cache hits.

| Verified image after the cache-backed build | Local image identity | Bytes |
| --- | --- | ---: |
| API | `sha256:400db4ade2d1b65625dfcae77777b66f878dc6ecb0d0f8a033e5b732a58cbd80` | 2,319,264,319 |
| Frontend | `sha256:de58ec50d030e491d8600ad77f9558b63cec4463f81636ad1b9dfa1d8350a8b2` | 90,454,915 |
| Initializer | `sha256:aace911f60f7b0e2dde0410c0ff63f0eef4235f3e15685744922bf13d717fec5` | 2,319,264,320 |
| Model preparation | `sha256:5fe38884cde001c2b19c245ebf82e596717da107f2c44de0c4d3ed1a867fd220` | 2,319,264,326 |

The runbook's startup build reused cached layers and generated new manifest-list IDs for the API, frontend and initializer. The API and initializer used `10001:10001` and the frontend used `101:101`. The API application tree held the two approved manifests, and no embedded model weights, uploaded PDFs, local credentials, or benchmark implementation were found. The frontend artifact inspection found the expected HTML, logo, CSS and JavaScript. Volumes and run-time credentials remained outside the images.

The [model preparation instructions](docker.md#build-and-prepare) imported the existing read-only bundle into a fresh project volume in 18.231 seconds. Explicit verification passed and reuse succeeded at restart. In a second new project, the same preparation image ran `model-prep --download` against an empty volume, with no existing asset or host model-cache mount. It fetched the manifest-pinned embedding revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` and reranker revision `233902d25c440f23af6f7d6e94d2946bac0bee0a` from Hugging Face, and the pinned `cl100k_base` vocabulary from the OpenAI public encoding endpoint. Download, checksum verification and publication took 29.649 seconds. No Ollama model was downloaded.

Both routes produced 17 approved files with 185,064,797 bytes in `verified-v1`. The aggregate SHA-256 over sorted relative paths and per-file SHA-256 values matched across the two bundles, `0382690ec0e77ef611f0ae0884e0e85309e1b5199c53e987e2776c48664912ee`. Network-disabled probes verified the bundles, volume ownership and mode `10001:10001` and `0750`, read-only mounts, 384-dimensional unit-norm embeddings, reranking of a relevant passage first, and the expected tokenizer output.

## Startup and browser result

PostgreSQL and Qdrant became healthy, init exited 0 at Alembic head `625afa44aa81`, and the Qdrant contract passed for the unnamed 384-dimensional cosine collection and its `document_id`, `retrievable`, and `workspace_id` indexes. Runtime inspection found an internal data network, project-scoped volumes, read-only API and init model mounts, and only the NGINX port published on loopback. The first successful readiness probe returned in 29.745 seconds from the startup command, which completed in 29.131 seconds. NGINX liveness, API liveness, and both readiness capabilities passed.

From the newly built API container, `http://host.docker.internal:11434` returned version 0.40.16 and the required model. The digest matched the host value `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b` and stayed unchanged at cleanup.

**First-use failure.** Chrome 158 loaded the production static assets and navigated to Documents on the fresh stack. The document list request returned HTTP 500. The API logged `psycopg.errors.UniqueViolation: duplicate key value violates unique constraint "ix_users_email"`. The companion workspace request returned 200. The Documents page sends workspace and document GETs in parallel, and both invoke the same development bootstrap. The backend reads for the default user and flushes a new row when it sees none, with no concurrent-insert recovery. The timing, trace and code are consistent with a race between the two first requests. The harness failed the first-use run on the unexpected 500. No source change or undocumented pre-initialization step was used to turn this into a pass. [Documents page](../frontend/src/pages/Documents.tsx) · [Workspace dependency](../backend/app/api/dependencies.py)

The remainder of the browser session uploaded and processed a synthetic PDF, displayed the Indexed state, rendered the expected search result, and showed a real conversation answer that the Aurora Field Station badge was violet. Citation `[S1]` resolved to the persisted document, chunk 3 and page 1. There were no uncaught JavaScript exceptions or error-level application console calls. Independently verified storage contained one PDF and one extracted page, four SQL chunks, and three unit-normalized Qdrant points. The stored file hash and point payloads matched the SQL data. The unsupported budget question produced the insufficient-evidence response with zero citations.

The project stopped gracefully in 3.042 seconds. PostgreSQL, API, frontend, and init reported exit 0. Qdrant reported 143 after termination and returned healthy on restart. The documented restart, with all volumes retained and the existing model bundle reverified, returned readiness in 25.490 seconds. The API returned identical persisted upload, chunk, point, message and citation records. A new Chrome profile showed Indexed status, the correct search result, and saved conversation and citation, with no HTTP errors or browser exceptions during that restart check.

## Resource and cleanup observations

- System drive free space was 19.26 GiB at the start, 16.78 GiB at the lowest build sample and 18.26 GiB after cleanup. A 10 GiB launch and build guard reserved headroom for host operations, image unpacking, and temporary files. The measured final change was about 1.00 GiB less free space. This includes effects of the retained build cache and host activity. No minimum hardware or incremental disk requirement is inferred from these measurements.
- Browser-observed upload, process, search and generated-answer times were 0.198, 0.772, 0.394 and 10.564 seconds. Restart search took 0.569 seconds. The unsupported-query request took 0.833 seconds. These are single-fixture samples.
- Fourteen Docker sample rounds during the browser run observed per-container memory maxima of 619.5 MiB API, 16.79 MiB frontend, 69.58 MiB PostgreSQL and 102.5 MiB Qdrant. Host Ollama and runner combined working-set maximum was about 721 MiB, and Ollama reported 2,163,568,803 VRAM bytes for its full model size in sampled running-model state. The generation observation includes GPU offload. No simultaneous full-stack peak or general answer-accuracy estimate was established.
- Cleanup checked labels, names, IDs, and image references against the initial inventory. Both disposable projects and their volumes, networks, containers and tags were removed. The clone, private environment file, temporary browser profiles, and copied synthetic fixture were removed. The same 20 original Docker inventory entries matched exactly, including three pre-existing exited containers, four networks, four volumes and nine non-dangling image entries. The shared build cache was intentionally retained, reporting 113 records and 9.027 GB afterward. That total includes pre-existing cache.

## Installation classification

| Dimension | Result |
| --- | --- |
| Fresh Git checkout | VERIFIED |
| Fresh environment configuration | VERIFIED |
| Fresh Compose project | VERIFIED |
| Fresh PostgreSQL, Qdrant, upload and retrieval model volumes | VERIFIED |
| Local verified model import | VERIFIED |
| Separate fresh network model provisioning and offline use | VERIFIED |
| Cache-backed application image build | VERIFIED |
| Fully uncached application image build | PARTIALLY VERIFIED. Both dependency installation layers executed initially, while other build steps reused cache. |
| Existing Ollama generation model reuse | VERIFIED |
| Actual browser workflow | PARTIALLY VERIFIED. First-use document listing failed. Subsequent upload, processing, search, and cited generation worked. |
| Restart persistence | VERIFIED |

A subsequent first-use check needs a fresh project with an empty database. The acceptance criterion is that concurrent initial workspace and document requests succeed and produce one intended user and workspace. The first-use defect is in application bootstrap. A documentation correction would not resolve it.

All 22 archived Checkpoint 18.7 evidence files remain available. No production code, infrastructure, dependency locks, CI, or benchmark artifacts were changed. The retained hosted Core checks passed with 924 Core tests and 10 integration tests, and the frontend build passed. The retained portable quality run passed all 20 blocking comparisons with zero metric deltas, failures or warnings, all 180 ranking orders preserved, and 144 score-only differences. This checkpoint did not rerun those suites or begin backup and restoration. [Hosted Core](https://github.com/AbinandBArjun/AURA/actions/runs/46691109650) · [Portable quality](https://github.com/AbinandBArjun/AURA/actions/runs/46615494679)

## D01 remediation

D01 is a first-use reliability defect that blocked clean-install acceptance. On PostgreSQL, the two initial requests can both read an absent user before either flushes an insert. The first commits and the other fails on `ix_users_email`. With a user already committed and no workspace, the same read-then-create race can produce duplicate workspaces because `workspaces` has no unique constraint on owner and name. The original Chrome HTTP 500 trace, server constraint error, successful installation and download observations, and cleanup evidence were retained.

The corrected dependency takes a PostgreSQL transaction-scoped advisory lock before reading either record. The two-integer key is distinct from the initializer's single-key lock. It serializes cooperating bootstrap requests across sessions and processes in the same database under the supported PostgreSQL read-committed configuration. The second request reads the committed user and workspace. The existing commit and refresh sequence is preserved, and rollback now covers exceptions during acquisition, lookup, and flush as well. The code propagates unrelated database errors and does not update existing user or workspace fields. No migration, constraint, frontend, or API contract changed. Non-development requests still return 404, and the SQLite test path retains sequential behavior. Pre-existing duplicate workspaces are outside this correction.

### Deterministic PostgreSQL regression

The new test uses actual Documents and workspace API routes against isolated PostgreSQL 16.16. A separate session holds a SHARE lock that permits lookup and blocks insertion. The test releases it only after PostgreSQL reports four distinct request sessions waiting. The two starting states were repeated three times each, with two `GET /api/v1/documents` and two `GET /api/v1/workspaces/current` requests per case.

| State | Published implementation | Corrected implementation |
| --- | --- | --- |
| No user or workspace | All three runs produced one HTTP 200 and three HTTP 500 responses. | All three runs returned four HTTP 200 responses and one canonical user and workspace. |
| Existing user, no workspace | All three runs returned HTTP 200 but created duplicate workspaces. | All three runs returned four HTTP 200 responses and one workspace owned by the existing user. The existing display name was retained. |

The unchanged production code failed all six concurrency cases before remediation. The final focused suite passed all ten tests, including the six real PostgreSQL concurrency cases, preservation of the existing commit boundary, and an unrelated PostgreSQL check-constraint error that propagated and rolled back without leaving the session unusable.

### Corrected container and browser execution

The verification image was built from published source at `e3df07f75ba3b6755d548dae061908b551781328` with the uncommitted bootstrap correction overlaid. The running API's source checksum matched the candidate file. Build duration was 121.931 seconds with cached dependencies. The original independent GitHub checkout remains separate evidence above. The new Compose project imported and verified the approved local model bundle and reused the installed Ollama model. No model was downloaded again.

Both Compose configurations validated. With new volumes, init exited 0 at `625afa44aa81`, PostgreSQL and Qdrant were healthy, and the expected Qdrant collection geometry and three indexes passed the read-only probe. NGINX, API liveness, core readiness and generation readiness passed. Candidate readiness took 50.536 seconds from startup. Read-only probes confirmed **zero users, workspaces, documents, and vectors** before opening Chrome. The frontend remained loopback-only and runtime model mounts remained read-only.

Chrome 158 opened the frontend and navigated to Documents without a warm-up request. The original parallel workspace and document GETs both returned **200**. The page rendered its empty state. The browser reported no unexpected HTTP errors, uncaught exceptions, or error-level console entries. The API log had no uniqueness or integrity errors. A read-only check found one user and one workspace with the expected owner and labels. After a repeat browser navigation and a stop/start cycle, the IDs remained unchanged.

Chrome uploaded and indexed the same synthetic PDF, retrieved the expected passage, and rendered the real Ollama answer that the badge was **violet**. Citation `[S1]` matched the persisted document, chunk 3 and page 1. The upload checksum, four SQL chunks, three Qdrant points, and conversation messages and citation matched before and after restart. Stop took 2.758 seconds and restart readiness took 24.944 seconds. PostgreSQL and the application services exited 0 and Qdrant exited 143 on stop, then returned healthy. Browser-observed upload, processing, search, and generation took 0.198, 0.758, 0.391, and 9.435 seconds. The restart browser search took 0.589 seconds. These are fixture observations with the existing GPU-capable Ollama setup.

### Final checks and preservation

- Full Windows backend Core passed with **926 passed, 10 skipped, and 11 deselected**. The live Qdrant and offline real-model selection returned **11 passed and 936 deselected**. All 159 Python files compiled in memory. Compose profile validation and Git whitespace checks passed. Frontend source was unchanged and the candidate used its cached build.
- The portable benchmark does not invoke the development bootstrap dependency. Retrieval algorithms, ranking configuration, model identities, and protected benchmark artifacts were unchanged. The successful Checkpoint 18.6 portable quality evidence and the original fresh network provisioning results remain applicable. No new portable benchmark was run.
- Free disk was 18.24 GiB initially, 17.74 GiB at the lowest remediation sample, and 17.81 GiB after cleanup. The 10 GiB guard held. Twelve sample rounds observed independent memory maxima of 926.7 MiB API, 17 MiB frontend, 47.07 MiB PostgreSQL and 92.15 MiB Qdrant. These observations include a shared workstation under concurrent verification and establish no capacity threshold or general generation performance.
- Ownership-checked cleanup restored the exact 20-entry Docker inventory. The separate regression PostgreSQL and Qdrant containers, candidate project and image tags, and private temporary configuration and copied fixture were removed. Shared build cache was intentionally retained. Ollama kept its existing loopback listener and model digest. The original host bundle passed checksum verification afterward. Original failure evidence and all 22 archived 18.7 files remain available.

The correction resolves the observed bootstrap blocker under the supported PostgreSQL configuration. It was published as `080ef1b1d66735fa407ecd82a79f45113d6c288c` and passed applicable hosted CI. A fully cold machine installation and backup restoration were outside this checkpoint. The fixture dialogue does not establish general answer accuracy. [Milestone 19 acceptance matrix](deployment-readiness.md#final-acceptance-matrix)
