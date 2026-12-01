# Checkpoint 19.4 · Operational and demonstration readiness

**PASS WITH LIMITATIONS.** One live, isolated demonstration passed the browser, retrieval, generation, backend research and persistence checks. The first browser generation request returned 503. The same question succeeded on retry with the same fixtures and configuration. See the [repeatable demo](demo.md).

## Baseline and startup

- Local HEAD, `origin/main`, and live GitHub `main` matched `23b80a663f7fd328c828db075e53ad1067975229`. The working tree and index were clean. Docker Engine 29.9.2 and Compose 5.6.1 were already running. The Windows x86-64 host had 15.63 GiB physical RAM. Docker's Linux engine reported 16 CPUs and 7.57 GiB allocated memory.
- The first check found 9.23 GiB free on Docker's only backing drive. No runtime resources were created while free disk was below the 10 GiB safeguard. The owner freed space, and the pre-build sample was 61.76 GiB. Both Docker and Ollama stayed running.
- The disposable project used a fresh PostgreSQL, Qdrant, uploads and model-assets volume, a private synthetic password and loopback port 19096. Default and model-prep Compose configurations passed. The cache-backed build took 67.715 s and logged 12 cached steps. The approved bundle imported in 6.609 s and verified independently. No weights were downloaded. The pinned PostgreSQL 16.16 and Qdrant 1.20.0 images were reused.
- Startup to first confirmed proxied readiness took 72.884 s. PostgreSQL and Qdrant were healthy, init exited 0, and Alembic was at `625afa44aa81`. The empty `aura_document_chunks` collection was green, with 384-dimensional cosine vectors and the expected three payload indexes. The API and frontend ran as UIDs 10001 and 101, with a read-only model mount in API and init. Only the frontend published a port. NGINX health, API liveness, core and generation readiness, and the container-facing Ollama tag and digest passed.
- Status, health, initializer and service logs, and scoped resource commands returned useful diagnostics. The retained logs were checked against the ephemeral database password.

## Live restoration ownership safeguards

Executed the published [restore ownership guard](backup-restore.md#restore-into-an-empty-target) directly from its PowerShell block. Before startup it accepted the unused demo identity. With the project running, the preflight rejected that existing identity. The function accepted the intended PostgreSQL container, internal data network and uploads volume. It rejected a separately labeled source network, a foreign disposable volume, the API container presented as PostgreSQL, a missing identifier, and a network without the Compose project label. The three metadata-only probe resources were disposable. The guard used live read-only Docker metadata. No archive was opened or restored for this checkpoint.

## Browser and application demonstration

The [fixture generator](demo.md#create-the-synthetic-fixtures) produced one-page PDFs for Aurora Field Station with separate access and supply records. Expected facts and the unsupported budget question were recorded before inference. Read-only probes found zero users, workspaces, documents and points before opening Chrome. Headless Chrome 158 automatically initialized Documents and workspace with HTTP 200, then showed the empty state. The database had one default user and one owned workspace after the workflow.

Chrome uploaded both PDFs, displayed metadata and Indexed state, and rendered the expected duplicate-upload warning for HTTP 409. The first badge search rendered violet in 0.398 s. Ingestion produced three SQL chunks and two Qdrant points. The References chunk containing `REF-194` was excluded. The two indexed points matched persisted chunk text, page bounds, IDs and payloads.

| Case | Observed answer and citation | Latency |
| --- | --- | ---: |
| Direct conversation question | Violet, `[S1]` to Access Guide, document 1, chunk 1, page 1. | 1.516 s |
| Multi-document search answer | Violet and Tuesday, `[S1]` to document 1, chunk 1 and `[S2]` to Delivery Ledger, document 2, chunk 3. Both on page 1. | 8.800 s |
| Follow-up in the same conversation | Tuesday, `[S1]` to document 2, chunk 3, page 1. | 1.857 s |
| Unsupported budget question | Insufficient evidence, with no citations. | 0.747 s |
| Backend research | HTTP 200 and completed. Violet and Tuesday, two evidence sources matching stored documents and chunks, with findings persisted in research run 1. | 28.656 s |

The four browser timings are from the successful resume. Citations matched the rendered marker, filename, page and persisted document and indexed chunk. The conversation preserved user, assistant, user, assistant ordering with both citations, and Chrome rendered the history after navigation. The actual response text was retained. Research used the working backend interface and local retrieval and generation. Research, Reports and Analytics remain frontend placeholders.

### D02 — Initial generation HTTP 503

**Open for Milestone 20 investigation. Root cause unconfirmed.** The first browser `POST /api/v1/rag/answer` for the multi-document question returned HTTP 503. The initial harness timed out waiting for the success view. The retained `browser-initial.json` trace and `api-initial-503.log` record the status. The initial response body was not captured. Subsequent health and readiness probes passed. The harness was adjusted to record response bodies and recognize a visible error. The same question then returned HTTP 200, as recorded in `browser-resume.json`. The successful retry establishes that generation resumed. D02 remains open.

Both requests used the same isolated project and API image built from `23b80a663f7fd328c828db075e53ad1067975229`, the verified retrieval bundle, and `qwen2.5:3b` digest `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b` through `http://host.docker.internal:11434`. The already indexed PDFs were `aurora-access.pdf` (SHA-256 `638af7d530f78b23c768beada2f06e44661ea6c2e57659337acd230f2da43e91`) and `aurora-delivery.pdf` (SHA-256 `a13610197fe6d638d28b5e0b3b9b074f907c82e31a5b2458e9f4d978e36f7d91`). No re-upload, prompt change, or service restart occurred between attempts. Neither browser trace recorded uncaught JavaScript exceptions or error-level application console entries. The initial 503 and expected duplicate-upload 409 remain in the evidence.

## Failure isolation and restart

| Scenario | Observed result |
| --- | --- |
| Stop only demo Qdrant | API liveness remained HTTP 200 in 0.032 s. Readiness returned 503 in 4.015 s with Qdrant timed out. Both capabilities recovered after restarting the same Qdrant in 4.131 s from the recovery command. |
| Recreate only the demo API with an unreachable Ollama URL | Liveness and core readiness stayed HTTP 200. Generation was unavailable, Search returned 200 in 0.422 s, and RAG returned 503 in 0.234 s with an Ollama connection-refused error. |
| Restore the valid demo API URL | Endpoint reconfiguration to readiness took 13.841 s. A fresh badge answer returned 200 with violet and `[S1]` in 1.625 s. Host Ollama was unchanged. |
| Stop and restart without removing volumes | Stop and exit inspection took 4.041 s. API, frontend, PostgreSQL and init exited 0. Qdrant exited 143 on SIGTERM. Restart to first confirmed readiness took 29.670 s. Subsequent API reads confirmed documents, search and conversation history. The full normalized inventory matched exactly, including upload bytes by hash, SQL rows, vectors, conversation citations and research findings. |

## Resource observations and scope

Browser upload took 0.201 s and 0.196 s, and processing took 4.845 s and 0.582 s. Twelve resource samples in two groups spaced approximately 6.3–6.6 s apart covered the first browser run and later loaded model. Independent sampled container maxima were 583.4 MiB API, 15.98 MiB frontend, 71.87 MiB PostgreSQL, and 96.97 MiB Qdrant. Windows available RAM reached a sampled low of 265,380 KiB. One loaded-model host sample showed a 20.83 MiB Ollama parent working set and 84.62 MiB llama-server working set. Ollama reported 100% GPU placement, context 4096 and 2,163,568,803 bytes in VRAM. Container allocation, host working sets and reported VRAM are separate measurements.

Free disk was 61.76 GiB at rehearsal start, 48.56 GiB at the lowest sample and 48.68 GiB after cleanup. The 10 GiB guard held throughout execution. Disk measurements include other activity on the host. The single-workload observations establish no minimum hardware, simultaneous peak memory, general latency distribution, answer-accuracy guarantee or production recovery target.

## Cleanup and documentation validation

The first cleanup attempt stopped before deleting anything when a PowerShell split captured the image size and other fields in the ID variable. The corrected check selected the ID field explicitly and confirmed ownership of every resource before deletion. The five demo containers, four volumes, three networks, three guard probes and four image tags were removed. Before and after inventories matched byte for byte across all 20 original entries. Docker reported 9.029 GB of total shared build cache before and after. The original model bundle verified again and Ollama retained its original loopback listener, process and model digest. Temporary fixtures, Chrome profiles and synthetic credentials were removed. The 46 evidence files and six harness files were retained outside Git.

Relative links, anchors, PowerShell syntax, embedded fixture Python and Git whitespace checks passed. Both Compose configurations passed. No production application, infrastructure, dependency, CI or benchmark artifact changed. The portfolio time boxes are a suggested presentation sequence. The browser and API workflow ran, while a timed human presentation and an artificial pressure test were outside the rehearsal.

## Preserved evidence and limitations

The hosted Core baseline remains 927 passed, 9 skipped, 11 deselected. Integration recorded 10 passed, 1 skipped, 936 deselected and the frontend build passed. Retained portable quality passed 20 comparisons with zero metric deltas, failures or warnings, 180 unchanged ranking orders, 144 score-only differences and successful cleanup. Neither suite was rerun for this documentation-only change. [Hosted Core](https://github.com/AbinandBArjun/AURA/actions/runs/46759491890) · [Hosted portable quality](https://github.com/AbinandBArjun/AURA/actions/runs/46750028078)

The verified five-file recovery set and all 51 Checkpoint 19.3, 31 corrected Checkpoint 19.2 and 22 Checkpoint 18.7 evidence files remain available. This checkpoint did not repeat a clean installation, a model download, a full restore, or the complete fault matrix. Fully cold installation, live-write backups, cross-version restoration and offsite retention remain unverified. Manifest trust governs backup authenticity. Readiness timing depends on driver cooperation and event-loop scheduling. D01 protects the shared bootstrap path under read committed. Existing duplicate workspaces and other write paths are outside that fix. Hosted PostgreSQL concurrency coverage remains open for Milestone 20 review. Findings F01, S01, S02, S03 and I01 and the product-completion backlog remain tracked. [Backlog and findings](deployment-readiness.md#risks-backlog-and-acceptance-gates)
