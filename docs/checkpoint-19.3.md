# Checkpoint 19.3 · Isolated backup and restoration

**PASS WITH LIMITATIONS.** This rehearsal restored synthetic application data from published commit `080ef1b1d66735fa407ecd82a79f45113d6c288c` into a separate empty deployment. See the [backup and restore runbook](backup-restore.md) for the procedure.

## Starting state and source data

- Local `main`, `origin/main` and live GitHub `main` matched the published commit. The checkout and index were clean. A separate Git tree export supplied the application images. The cache-backed build took 196.665 s. Linux amd64 backend and frontend images reported 2,319,268,588 and 90,454,919 bytes respectively.
- After one authorized start of Docker Desktop and one of Ollama, the Windows x86-64 host ran Linux engine 29.9.2 and Compose 5.6.1 with 16 allocated CPUs and 7.57 GiB allocated memory. Physical RAM was 15.63 GiB. Ollama 0.40.16 served `qwen2.5:3b` at `127.0.0.1:11434`, digest `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b`. Both stacks verified the same approved 17-file offline retrieval bundle in separate project volumes.
- The source and target had distinct Compose identities, synthetic credentials and loopback ports. The rehearsal used four owned volumes per project, private PostgreSQL and Qdrant networks, and the pinned PostgreSQL 16.16 and Qdrant 1.20.0 images. The source was stopped before the target was started. The initial Docker inventory had 20 entries.
- Starting with empty application tables, simultaneous workspace and Documents requests returned HTTP 200 and produced one user and one workspace. Two synthetic text PDFs were uploaded and processed by AURA. The inventories contained two documents, two pages, eight chunks and seven Qdrant points. The non-retrievable chunk had no point. A conversation stored a cited answer identifying a violet badge, and a completed research run persisted a summary identifying the badge color and Tuesday delivery.

## Quiescence, capture and integrity

On 2026-12-01, the source frontend and API were stopped before 21:52:13 UTC. The initializer had exited. There were no other application database sessions, and PostgreSQL and Qdrant remained available on the internal network. The quiescence evidence covers capture through 21:53:22 UTC. Read-only inventories before and after capture matched byte for byte. This controlled absence of application writes established the recovery point. Each store retains its own transaction boundary.

| Recovery artifact | Bytes | Capture time | Validation |
| --- | ---: | ---: | --- |
| PostgreSQL custom-format `aura.dump` | 27,660 | 0.309 s | `pg_dump`, binary copy, archive listing and full `pg_restore --file=/dev/null` read succeeded. |
| Qdrant `collection.snapshot` | 647,680 | 1.405 s | Waited for snapshot creation, listed and downloaded it, opened the archive, and matched the server SHA-256. |
| Upload `uploads.tar` | 10,240 | 0.445 s | Opened and checked entries, hashes, sizes, ownership and modes against the source inventory. |
| Normalized `source.json` inventory | 53,154 | — | Identical before and after capture. |

The three archives total 685,580 bytes. The complete recovery set, including the inventory and manifest, totals 742,482 bytes. The UTF-8 manifest names the source commit, pinned images, revision, collection, models, source project, UTC bounds, quiescence procedure and restore prerequisites. It records the exact byte count and SHA-256 for each of the four artifacts. The validator accepted the complete set and rejected seven disposable copies containing a missing archive, changed bytes, incomplete manifest, unreadable archive with a matching checksum, path traversal, absolute path or symlink.

### Interrupted commands

The first `pg_dump` completed. Its subsequent `docker cp` exited 1 with `must specify at least one container source` because PowerShell treated `${srcPg.Id}` as a variable name. The corrected command used a separate container ID value and succeeded while the source was still quiesced.

The archives and matching inventories were already present when the original manifest serialization stalled in Windows PowerShell 5. Two manifest-related worker commands were stopped after confirming their ownership. The dependent target wait also exited 1 with `Source backup or integrity validation did not complete` and created no target resources. Rebuilding the metadata with Python from the existing evidence completed validation without taking another backup. Later harness checks were corrected to count actual Docker port binding keys and check the frontend's HTTP `/healthz` endpoint. No application or Compose implementation changes were needed.

## Restore and compare

The independent target used a new database and role. An explicit check found zero public tables, no Qdrant collections and no uploaded files. PostgreSQL and Qdrant were the only running Compose services during restoration. Short-lived helpers were restricted to the target's private data network or ran without a network. The API container was created without starting it to initialize the uploads volume with the expected ownership. The target initializer remained stopped until all stores matched.

| Operation | Observed time | Result |
| --- | ---: | --- |
| Start only target PostgreSQL and Qdrant | 4.143 s | Both healthy on their private data network. |
| PostgreSQL copy, hash check and restore | 0.544 s | Single transaction with exit-on-error. The target role owned the restored tables and sequences. |
| Qdrant snapshot recovery | 1.408 s | Waited for completion with snapshot priority and checksum. Green collection with seven points and three required indexes. |
| Upload extraction | 0.303 s | Two PDFs with matching bytes, relative paths and metadata. UID/GID 10001:10001 passed a temporary write/read/remove probe. |
| Target model preparation | 4.520 s | Imported and independently reverified the approved local assets. |
| Normal startup and first confirmed readiness | 19.386 s | Init exit 0, revision `625afa44aa81`, core and generation ready. Frontend `/healthz` and API liveness responded. |
| First restore command to confirmed readiness | 37.186 s | Includes archive restoration, comparison, model preparation and startup. Timer starts after data services and the empty-target checks. |
| First restore command to verified app state | 43.252 s | Includes the full post-init consistency comparison before new application writes. |

The source inventory, quiesced post-backup inventory, restored pre-init inventory and post-init inventory had the same SHA-256 `b45a28b2bd2ac7c200c01cee8bce5d5be04bf50139d130b9fe13d0f44317a239`. The comparison included all application rows, IDs and UTC-normalized timestamps, database indexes and constraints, sequence values and `is_called`, exact upload SHA-256 and modes, every vector value and point payload, collection configuration and payload indexes, conversation text and citations, and the completed research summary. The Qdrant vectors were finite, 384-dimensional and unit-normalized within an absolute tolerance of 0.00001. Serialized source and restored vectors were identical. The verified indexes were integer `document_id` and `workspace_id` and boolean `retrievable`. No vectors were regenerated during restoration.

The rebuilt API ran as UID 10001 with a read-only model mount. The frontend ran as UID 101 and published only to the target loopback port.

## Restored application and restart

- Search retrieved the Tuesday delivery fact in 0.406 s. Live Ollama generation returned Tuesday in 8.438 s and cited source document 2, chunk 7, page 1. Citations were checked against the restored SQL chunk, its document and page bounds, and the Qdrant inventory. The saved earlier conversation still contained the violet answer and its original citation.
- Headless Chrome 158 loaded the restored Dashboard and Documents, displayed indexed documents, found the violet passage with a 0.388 s browser search, and rendered the saved conversation and citation. The probe recorded successful static assets and proxied requests, with zero unexpected browser exceptions or errors.
- A new conversation received ID 2. Its user and assistant messages received IDs 3 and 4. The only changes to the normalized state were those rows and the two corresponding sequence advances. The existing research summary was verified from storage. A completed-report retrieval endpoint remains unavailable.
- After a stop and restart without volume removal, Compose startup, readiness and the application rechecks took 24.007 s. Retrieval worked and both conversations were available. The post-restart inventory matched the post-write inventory exactly. The app reused the target's verified model volume.

## Resource and verification scope

One Docker resource sample after each workload reported the following. The 7.57 GiB limit shown by Docker is engine allocation. These samples exclude host Ollama, and they do not establish peak usage or minimum hardware.

| Container | Source MiB / CPU | Target MiB / CPU |
| --- | ---: | ---: |
| API | 572.2 / 5.33% | 517.8 / 0.15% |
| Frontend | 15.91 / 0.00% | 15.93 / 0.00% |
| PostgreSQL | 69.87 / 4.13% | 47.77 / 4.67% |
| Qdrant | 96.62 / 0.32% | 142.9 / 0.39% |

The host had 19,901,399,040 bytes free initially (18.53 GiB), 19,732,250,624 bytes at the lowest sample (18.38 GiB), and 19,746,828,288 bytes after cleanup (18.39 GiB). The 10 GiB guard held throughout the sampled steps. The engine retained shared build cache. Docker reported 9.029 GB of total build cache after cleanup. That number includes pre-existing cache.

This was a small synthetic same-version restore on one workstation. It establishes neither a guaranteed recovery time or point objective nor a general answer-accuracy or hardware requirement. Live-write backups, remote retention, cross-version recovery and restoration of host Ollama were outside this rehearsal. The runbook gives manual acceptance checks for those aspects of the tested procedure that depend on deployment-specific IDs and data.

## Cleanup and protected evidence

Ownership and original-inventory membership were checked before removing ten containers, eight volumes, six networks and eight application image tags. All relevant application containers and PostgreSQL exited 0. Qdrant logged graceful SIGTERM shutdown and exited 143. The original 20-entry Docker inventory was restored byte for byte. The authorized Docker and Ollama processes were left running, the model digest and listener were unchanged, and the original retrieval bundle reverified without downloads.

The validated synthetic recovery set, sanitized runtime evidence and rehearsal probes were retained outside the repository. Temporary credentials and duplicate scratch backups were removed. All 22 Checkpoint 18.7 evidence files and 31 corrected Checkpoint 19.2 evidence files remained available. Production code, Compose configuration, dependency locks, CI and benchmark artifacts stayed at the published baseline.

The retained Checkpoint 19.2 hosted run reported 927 Core passes, nine skips and eleven deselections, ten integration passes, one skip and 936 deselections, and a successful frontend build. The real PostgreSQL D01 concurrency execution remains local evidence. The retained portable quality run passed all 20 blocking comparisons, with zero metric deltas, failures or policy warnings, 180 preserved ranking orders, 144 score-only changes and successful cleanup. Neither suite was repeated for this documentation-only checkpoint. [Hosted Core](https://github.com/AbinandBArjun/AURA/actions/runs/46750027983) · [Hosted portable retrieval quality](https://github.com/AbinandBArjun/AURA/actions/runs/46750028078)

The resulting repository changes are this report, the backup and restore runbook, and links from the Docker and deployment readiness guides.
