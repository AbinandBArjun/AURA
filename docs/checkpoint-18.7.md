# Checkpoint 18.7 container integration

Verification on December 1, 2026 used published commit
`6af4bc8b7597a111ad12f7b1bba70eb5ecd9552e`, Docker Desktop Linux Engine
29.9.2, and Compose 5.6.1. A fresh project `aura-c187-78c42d` used
loopback port `18097`, synthetic database credentials, the immutable
PostgreSQL and Qdrant image pins, and the existing verified model bundle.
The application images were built from the repository Dockerfiles using
cached dependency and build layers. Init exited 0 at Alembic
`625afa44aa81`. Core readiness, generation availability, backend liveness,
frontend page serving and the frontend reverse proxy passed.

The API and initializer ran as `10001:10001` and mounted the model volume
read-only. The frontend ran as `101:101`. PostgreSQL and Qdrant stayed on
the internal data network. Only the frontend bound a host port, on
`127.0.0.1`. Inspection found no frontend database environment variables,
privileged containers, host networking, or Docker socket mounts. Use this
as a local-first development stack. Public multi-tenant authorization
remains outside the current application contract.

## Supported workflows and results

| Area | Observed result |
| --- | --- |
| Browser | Headless Chrome 158 used the built frontend. Root, static assets, document loading, SPA Search navigation, a rendered search hit, duplicate-upload error, conversation history and citations, and a separate empty conversation passed. No uncaught JavaScript exceptions or application console errors were captured. The expected upload 409 was visible in the browser network events. |
| Frontend scope | Documents supports listing, upload and processing. Search supports retrieval and grounded answers. Conversations supports saved history and turns. Research, Reports and Analytics are placeholders, and Dashboard shows integration-pending metrics. |
| Ingestion | Multipart uploads persisted with matching SHA-256 and sizes. Duplicate content returned 409 and a bad signature returned 400. A header-valid malformed PDF was accepted for upload, then returned 422 on processing and persisted as failed. A missing document returned 404. The image-only fixture reached `needs_ocr` with zero vectors. |
| Chunking and vectors | The two text PDFs produced four chunks each. One References chunk was excluded from retrieval and seven points were stored. Points and SQL chunks matched by ID, workspace, document, text, section, page and token metadata. Stored vectors had 384 finite components with unit norm within `1e-5`. |
| Retrieval | HTTP Search used its default hybrid path. Real dense, BM25, hybrid with RRF, and hybrid with cross-encoder reranking passed at service level. The violet fact appeared in every mode. The References distractor was excluded. A second synthetic SQL workspace returned no first-workspace hits, and the conversation service rejected access from that workspace. Public Search has no document filter or retrieval-mode selector. |
| Live answer generation | Host and container endpoint checks identified Ollama `0.40.16` and `qwen2.5:3b`. The supported answer returned violet. A two-document question returned violet and Tuesday. Their citation tags, filenames, document IDs, chunk IDs and page ranges matched persisted evidence. The unsupported budget question returned the insufficient-evidence response with no citations. |
| Conversations | Creation, initial answer, follow-up, message order, persisted citations, empty second conversation and missing-ID 404 passed. The follow-up returned Tuesday, with its source linked to the delivery ledger. Browser checks confirmed the saved answer and source filename. |
| Research API | `POST /api/v1/research/run` returned a completed report with violet and Tuesday, two supported claims and two matching citations. PostgreSQL retained the completed run and findings summary. The source writes the running state before graph invocation. The run was sampled after completion. A missing workspace returned 404. The generated plan suggested contacting the fictional site, but the graph executed local retrieval and model calls. There is no report retrieval, archival, or export route. |
| Deletion and reindexing | No document deletion route exists. Repeated DELETE requests for a real fixture ID and a missing ID returned 404, and the documents remained intact. Reprocessing a separate calibration PDF removed old Qdrant chunk IDs, refreshed retrieval results and preserved both unrelated documents' vectors. |
| Failures | An isolated API configured with an unavailable Ollama endpoint returned core readiness, liveness and Search 200, generation unavailable, and RAG 503. A PostgreSQL table lock returned readiness 503 in 2.069 seconds with liveness 200. Readiness recovered after releasing the lock. |

The synthetic cases verify these responses and citation targets. They do
not estimate a hallucination rate or establish a general accuracy result.

## Persistence

Restarted API, frontend, PostgreSQL and Qdrant individually. Replaced the
API container, reran init and reverified the existing model volume. Core
readiness and generation availability recovered each time. The same
uploads and checksums, SQL document/page/chunk rows, vector point IDs,
conversation messages and citations, research summary, and model bundle
bytes were present after recovery. PostgreSQL and Qdrant kept their
separate transaction boundaries. See [startup and recovery](compose-app.md).

## Resource observations

The host had 16 logical processors, 15.63 GiB physical RAM and 20.03 GiB
free on C: before setup. Docker reported 16 CPUs and 7.57 GiB allocated
memory. The API image was 2,319,258,150 bytes and the frontend image was
90,454,893 bytes. The verified model bundle was 185,064,797 bytes. The
five fixture uploads including the reprocessing probe totaled 208,089
bytes. The fixture rows totaled 4,825 bytes by `pg_column_size`, excluding
indexes and allocation overhead. PostgreSQL reported 8,461,335 bytes for
the database after the main four-document workload. Qdrant reported
655,645,232 apparent bytes and 2,035,712 allocated bytes after the
calibration probe.

Ten `docker stats --no-stream` observations targeted a three-second
cadence over a roughly 26-second span. The interval was too coarse for
every short request. Each row gives independent container maxima. The
samples do not establish a simultaneous full-stack peak, and the maxima
should not be summed for that purpose. CPU figures are Docker's sampled
percentages.

| Container | First idle sample | Observed memory maximum | Observed CPU maximum |
| --- | ---: | ---: | ---: |
| API | 458.9 MiB | 605.8 MiB | 75.03% |
| Frontend | 14.32 MiB | 15.89 MiB | 0.47% |
| PostgreSQL | 65.78 MiB | 70.54 MiB | 10.96% |
| Qdrant | 91.43 MiB | 104.4 MiB | 5.22% |

A separate process in the API container measured 500.50 MiB RSS after
imports, 530.27 MiB after embedding model construction and 635.98 MiB
after reranking. Seven cgroup samples at 80 ms captured a 0.525-second
processing request. Cgroup memory rose from 923.71 to 957.70 MiB, including
file cache and verification process overhead. Sampled CPU usage increased
by 794,729 microseconds over 0.483 seconds.

The first grounded answer took 9.125 seconds end to end. The two-source
answer took 2.391 seconds, the unsupported answer 0.672 seconds, the
conversation turns 1.500 and 2.078 seconds, and research 5.312 seconds.
One repeat question with the model resident took 1.641 seconds. Five
Ollama samples targeting a 750 ms cadence found the host server and its
`llama-server` runner at about 727 MiB combined working set. Ollama
reported 2,163,568,803 bytes of loaded model size and VRAM. Host working
set, reported VRAM, cgroup memory and Docker stats use different
accounting. The generation timings are end-to-end measurements with the
existing Ollama GPU offload. These are observed samples under the stated
workload.

## Reproduce

1. Start a new project and choose a free frontend loopback port. Record
   Docker container, network, volume and non-dangling image inventories.
   Follow the [explicit asset preparation](model-assets.md#explicit-preparation)
   and [Compose startup](compose-app.md#start-the-application) procedures
   with synthetic credentials and fresh project-scoped storage.
2. Check `/healthz`, `/api/v1/health`, and `/api/v1/ready` via the frontend.
   Open Documents, Knowledge Search, Conversations, Research and Reports.
3. Create one-page PDFs with a station badge color of violet and a
   separate delivery ledger with Tuesday. Add an orange distractor
   below a References heading to the badge PDF. Include one render-only
   image PDF and a malformed header-valid PDF. Upload via
   `POST /api/v1/documents/upload` using multipart field `file` and call
   `POST /api/v1/documents/{id}/process`. Check the persisted records,
   file hashes, chunk section metadata and Qdrant points.
4. Use `POST /api/v1/search` and `POST /api/v1/rag/answer` with the badge,
   delivery and unsupported budget questions. Send JSON with `query`
   for Search and `question` for RAG. Check cited document IDs,
   chunk IDs and page ranges. Use `POST /api/v1/conversations`,
   `POST /api/v1/conversations/{id}/messages`, then
   `GET /api/v1/conversations/{id}`. Use `title` for the conversation
   and `content` for each message. Obtain the workspace ID from
   `GET /api/v1/workspaces/current` for `POST /api/v1/research/run`.
   Send `workspace_id` and `question` in the research request JSON.
5. Restart services with volumes attached, replace the API container,
   rerun init, and compare the same document, vector, conversation and
   research state. Check model reuse with the explicit verify command.
   Use a separate API run with an unreachable Ollama URL for the
   generation-failure case. Keep the host listener available.
6. Stop the disposable API and verify clean termination. Check names,
   Docker labels and volume references before removing disposable
   resources. Compare the saved inventories.

The local continuation record identifies the runnable verification
scripts, synthetic PDFs, and captured evidence stored outside Git.

## Regression evidence

Newly executed focused tests passed 34 and the live Qdrant and real-model
selection passed 11. All 80 deployed application and migration Python
files compiled in memory. Compose configuration validation passed.
Application source and retrieval behavior remained unchanged.

The published Checkpoint 18.6 hosted retrieval comparison is retained
evidence. All 20 comparisons passed, with zero metric deltas or policy
warnings, all 180 ranking orders preserved and 144 score-only differences.

The API and frontend exited 0 with no OOM kill. Cleanup removed the
verified project containers, networks, volumes and image tags. The
original 20-entry Docker inventory matched after cleanup. Ollama PID
`7304` stayed on its existing loopback listener.
