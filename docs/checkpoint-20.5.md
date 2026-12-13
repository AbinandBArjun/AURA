# Checkpoint 20.5 document lifecycle

AURA keeps publication state in PostgreSQL. Dense and hybrid results must match a current retrievable SQL chunk in a processed document in the active workspace. BM25 uses the same publication state, with a cache keyed by a transactional workspace corpus revision. The server rechecks selected hybrid evidence after ranking. A read that already obtained eligible evidence can finish using its snapshot.

Document operations use a per-document PostgreSQL session advisory lock. A conflicting operation can return HTTP 409. Processing commits withdrawal before replacing SQL chunks, acknowledges vector writes and scoped cleanup, then commits publication. Duplicate uploads are enforced by `uq_documents_workspace_checksum` on workspace and PDF SHA-256. Identical bytes in different workspaces are allowed.

These mechanisms address D03 publication consistency, D05 duplicate uploads, R01 overlapping or interrupted processing, and the case where a successfully committed upload lost its PDF during response handling. The portable benchmark preserves its logical ranking IDs and supplies separate physical SQL IDs to eligibility checks.

## Upgrade an existing installation

The expected previous head is `625afa44aa81`. Checkpoint 20.5 adds revision `ee6d2c61c058`. The startup migration adds the scoped checksum constraint and initializes the workspace corpus revision to zero. It refuses duplicate groups rather than changing existing records. It preserves existing indexes. Downgrading removes the constraint and revision column; the earlier retrieval behavior resumes, and any data removed by a completed deletion stays removed.

1. Select an explicit Compose project and private environment file as described in [Compose configuration](compose-app.md). Confirm container, network and volume ownership. Quiesce application writers, including direct store writers. Keep PostgreSQL and Qdrant up. Capture and validate the [five-file recovery set](backup-restore.md) before migration.
2. In the Compose project, use the audit below from the image matching the installed version. It reads SQL in a read-only transaction and reads file metadata and Qdrant points. It reports IDs and state only. Reconcile unexpected findings with the owner before upgrade; treat missing files in pending deletions as a possible completed cleanup step rather than proof of loss.
3. Once the audit and backup are accepted, start the candidate with the normal Compose initialization described in [Docker setup](docker.md). Confirm the migration head via `SELECT version_num FROM alembic_version`. Repeat the audit, verify readiness, and sample retrieval and history. Healthy existing vectors do not require a full reindex.

### Read-only compatibility audit

Save the Python block as `audit.py` in a trusted local directory. From the **selected, quiesced** project, use a temporary application-image helper with the normal service environment and uploads mount. Replace the example placeholders with the explicitly verified project arguments. Avoid running the main API service during the audit.

```powershell
Get-Content -Raw -LiteralPath <path-to-audit.py> |
    docker @ComposeArgs run --no-deps --rm -T api python -
if ($LASTEXITCODE -ne 0) { throw 'Lifecycle audit failed' }
```

```python
"""Read-only AURA lifecycle audit for quiesced 20.4 or 20.5 stores."""
import json
import re
import stat
from contextlib import closing
from uuid import NAMESPACE_URL, uuid5
from qdrant_client import QdrantClient
from sqlalchemy import text
from app.core.config import settings
from app.db.session import SessionLocal
from app.services.document_storage import UPLOAD_DIR
from app.vector_store.collection import COLLECTION_NAME

findings = {k: [] for k in (
    "duplicate_groups", "missing_pdf", "unsafe_key", "indexing", "deleting",
    "stale_or_misidentified_points", "unpublished_points", "processed_missing_vectors",
)}
with SessionLocal() as db, closing(QdrantClient(url=settings.qdrant_url, timeout=10)) as q:
    db.execute(text("SET TRANSACTION READ ONLY"))
    revision = db.scalar(text("SELECT version_num FROM alembic_version"))
    assert revision in {"625afa44aa81", "ee6d2c61c058"}
    docs = {row.id: row for row in db.execute(text(
        "SELECT id, workspace_id, status, storage_key FROM documents"
    ))}
    findings["duplicate_groups"] = [
        dict(row) for row in db.execute(text("""
            SELECT workspace_id, array_agg(id ORDER BY id) AS document_ids
            FROM documents GROUP BY workspace_id, checksum_sha256
            HAVING count(*) > 1 ORDER BY workspace_id, min(id)
        """)).mappings()
    ]
    retrievable = {
        row.id: row.document_id for row in db.execute(text(
            "SELECT id, document_id FROM document_chunks WHERE retrievable"
        ))
    }
    upload_root = UPLOAD_DIR.resolve()
    redirected_root = upload_root != UPLOAD_DIR.absolute()
    for doc in docs.values():
        if doc.status in ("indexing", "deleting"):
            findings[doc.status].append(doc.id)
        if redirected_root or not re.fullmatch(r"[0-9a-f]{32}\.pdf", doc.storage_key or ""):
            findings["unsafe_key"].append(doc.id)
            continue
        path = upload_root / doc.storage_key
        try:
            info = path.lstat()
        except FileNotFoundError:
            findings["missing_pdf"].append(doc.id)
        else:
            if (not stat.S_ISREG(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or path.resolve().parent != upload_root):
                findings["unsafe_key"].append(doc.id)
    present = set()
    if q.collection_exists(COLLECTION_NAME):
        offset = None
        while True:
            points, offset = q.scroll(COLLECTION_NAME, limit=500, offset=offset,
                                      with_vectors=False, with_payload=True)
            for point in points:
                payload = point.payload or {}
                wid, did, cid = (payload.get(k) for k in ("workspace_id", "document_id", "chunk_id"))
                doc = docs.get(did) if type(did) is int else None
                expected = str(uuid5(NAMESPACE_URL, f"aura:document:{did}:chunk:{cid}"))
                if (doc is None or type(wid) is not int or doc.workspace_id != wid
                    or type(cid) is not int or retrievable.get(cid) != did
                    or payload.get("retrievable") is not True or str(point.id) != expected):
                    findings["stale_or_misidentified_points"].append(str(point.id))
                elif doc.status != "processed":
                    findings["unpublished_points"].append(str(point.id))
                else:
                    present.add(cid)
            if offset is None:
                break
    findings["processed_missing_vectors"] = [
        {"document_id": did, "chunk_id": cid}
        for cid, did in sorted(retrievable.items()) if docs[did].status == "processed" and cid not in present
    ]
print(json.dumps({"alembic_revision": revision, "findings": findings}, indent=2))
```

## Recover an interrupted operation

- **Indexing** — After confirming the previous writer has stopped, retry `POST /api/v1/documents/{id}/process` for that document. A stranded indexing row stays hidden until publication. Verify the intended PDF and its recorded SHA-256 first if the audit reports a missing or suspicious file.
- **Deletion** — Use **Retry deletion** on Documents or repeat `DELETE /api/v1/documents/{id}`. The server first commits deleting intent and the corpus revision. It then removes acknowledged workspace/document vectors, checks their absence, removes the validated stored PDF, and finishes the SQL cascade. HTTP 204 confirms completion in the live stores at that time. Retryable failures preserve intent. A foreign, unknown or already removed ID returns the same 404. Refresh the list when a response may have been lost.
- **Uncertain upload commit** — After the previous writer is gone, check the workspace/document list, recorded checksum and generated storage key in SQL. Verify the file digest. Preserve a matching committed PDF and correct upload metadata or ownership only through an approved repair. If an owned file has no matching committed row after a quiesced check, retain it for investigation or remove only that exact file after owner approval. Never sweep the uploads volume from an uncertain outcome.
- **Stale vectors** — In a quiesced project, inspect the exact old workspace/document/chunk identities and the recorded point UUIDs. Target only the approved orphan IDs using Qdrant deletion with `wait=true`, require completion, then re-run the audit and verify unrelated points. Retry processing from a known good PDF when an active document is missing vectors. If duplicate groups or unsafe keys exist, resolve those explicitly with the owner; the migration and delete path will not silently merge or delete them.

## Deletion and retained history

Documents has a confirmation and pending cleanup state. A durable deleting intent withdraws new retrieval eligibility even while physical cleanup is pending. Conversation history preserves the original answer and citation identifiers. Source availability is derived from the current exact document and chunk. A replacement source or re-upload does not reactivate an earlier citation. Saved answer text can still affect follow-up context.

A late vector operation can leave an orphan after cleanup confirmation. SQL eligibility keeps it out of fresh evidence. The verified local scope includes actual abrupt process exits, injected lost acknowledgements and modeled delayed vector arrival. Host-crash recovery, arbitrary delayed network execution, secure erasure, removal from prior backups, historical data erasure and public tenant authentication are outside this scope.

Use the [backup and restore procedure](backup-restore.md) in a quiet window. Restore the database, vector snapshot and uploads into a distinct empty project running the same application version. Compare identity sequences, publication states, corpus revision, upload checksums, points and saved history before enabling writes. Pending rows are preserved as pending. Resolve them with explicit retries after restoration.

## Operational verification

The disposable Compose rehearsal used the approved PostgreSQL, Qdrant and model identities. Frontend exposure stayed on IPv4 loopback, the data network stayed internal, and the API and frontend ran as non-root users. Fresh readiness took 27.06 s and application restart readiness took 7.50 s. The representative installation retained its documents, indexes, sequences, historical citations and Research result after migration to `ee6d2c61c058`.

The quiesced capture contained two active PDFs, a completed Research record and a saved conversation whose original source had been deleted. The distinct same-version target reached readiness in 38.86 s. Its SQL, vectors, uploads and corpus revision matched the source. Chrome confirmed the deleted citation stayed unavailable. The target rejected an active duplicate and accepted and processed the deleted bytes under a new document ID. These times describe one synthetic rehearsal on the local host.

## Retrieval verification

The fresh portable run passed all 20 trusted checks. All 180 ranking orders and query metrics matched the baseline, the retained 20.3 local run, and the accepted Phase B run. Scores matched the trusted baseline, with 49 queries showing score-only differences against each retained local run.

The controlled Windows CPU comparison alternated the published 20.4 and 20.5 candidate implementations with matched PostgreSQL, Qdrant, model assets and synthetic queries. The table reports milliseconds for model-warm requests. Cache-cold sessions measured the first request after clearing the BM25 cache. Warm comparisons use 36 measurements per mode per version; cache-cold comparisons use six.

| Mode | Warm median, 20.4 → 20.5 | Warm p95, 20.4 → 20.5 | Cache-cold median, 20.4 → 20.5 |
| --- | ---: | ---: | ---: |
| Dense | 30.73 → 29.50 | 46.36 → 41.90 | 39.67 → 40.42 |
| BM25 | 0.33 → 3.21 | 0.58 → 4.23 | 4.74 → 6.48 |
| Hybrid | 31.29 → 33.91 | 47.89 → 48.77 | 39.75 → 40.39 |
| Hybrid with reranking | 705.31 → 671.79 | 834.72 → 845.58 | 687.66 → 695.35 |

Warm BM25 consistently added about 2.9 ms for current revision checks. A candidate revision-triggered rebuild took a median 7.16 ms across six observations. Hybrid added about 2.6 ms at the median. Dense and reranked hybrid timing varied between blocks. The workload does not establish performance bounds for larger workspaces, concurrent traffic, or cold model startup.

When five synthetic stale points occupied the dense top five, the earlier implementation returned all five. The candidate rejected them and returned an empty dense list. Hybrid and reranked hybrid still returned five eligible results in that fixture. A dense shortfall is possible until an owner reconciles stale points. The candidate retains the existing retrieval budget.
