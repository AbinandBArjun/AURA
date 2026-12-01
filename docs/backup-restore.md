# Back up and restore a local AURA project

This runbook covers an isolated restore of the application database, Qdrant collection and uploaded PDFs. Use the same application revision and infrastructure image pins for the source and target. The [Docker guide](docker.md) covers Compose arguments, credentials, ports, and model preparation. Keep recovery artifacts outside the checkout in a directory with restricted access. A real backup contains document contents and conversation and research data.

## Prepare and quiesce

1. Set up a source and a separate destination using [`compose.app.yml`](../compose.app.yml), distinct project names, private environment files, and different loopback frontend ports. Use Linux containers and the pinned PostgreSQL 16.16 and Qdrant 1.20.0 images. Rehearse with synthetic data first. Use an independent destination database and role.
2. Record original Docker inventories and check available disk. Budget for both projects' volumes, archive staging and model assets. The synthetic rehearsal used a 10 GiB free-space guard.
3. Complete document processing, conversation turns, and research runs. Block new requests and stop `frontend` and `api` in the source with `stop -t 15 frontend api`. Confirm `init` and any application helpers are stopped. Keep PostgreSQL and Qdrant healthy and check `pg_stat_activity` for remaining client sessions in the application database. Prevent direct SQL, Qdrant and file writes throughout capture. Record UTC start/end, stopped containers and their exit statuses.
4. Take a read-only inventory before and after capture. Compare revision, table data and sequence state, point IDs, vectors and payloads, collection configuration, and upload paths, sizes, permissions and SHA-256. Include document/chunk IDs, conversation messages and citations, and persisted research runs. Require the two inventories to agree. The quiet window provides the shared recovery point across stores with separate transaction boundaries.

## Capture the recovery set

The following PowerShell commands assume the repository root, a new absolute `$BackupDir`, `$Context` set to `desktop-linux` and distinct `$SourceArgs` and `$TargetArgs` arrays as described in the [Docker setup guide](docker.md#install-and-configure). Set `$SourceUser`, `$SourceDb`, `$TargetUser` and `$TargetDb` to the respective role and database names. Take container IDs from the explicitly selected project's `ps -q postgres`. Verify their `com.docker.compose.project` and `com.docker.compose.service` labels before use. Check every native command's exit status before continuing.

```powershell
docker @SourceArgs exec -T postgres pg_dump -U $SourceUser -d $SourceDb --format=custom --file=/tmp/aura-rehearsal.dump
if ($LASTEXITCODE -ne 0) { throw 'pg_dump failed' }
docker @SourceArgs exec -T postgres pg_restore --list /tmp/aura-rehearsal.dump
if ($LASTEXITCODE -ne 0) { throw 'Cannot list dump contents' }
docker @SourceArgs exec -T postgres pg_restore --file=/dev/null /tmp/aura-rehearsal.dump
if ($LASTEXITCODE -ne 0) { throw 'Cannot read complete dump' }
docker --context $Context cp "${SourcePg}:/tmp/aura-rehearsal.dump" (Join-Path $BackupDir 'aura.dump')
if ($LASTEXITCODE -ne 0) { throw 'Dump copy failed' }
```

`docker cp` preserves binary data on Windows PowerShell. The custom archive covers the application database schema, rows, constraints, indexes and sequences. Manage cluster roles, external grants and credentials separately. [PostgreSQL 16 pg_dump](https://www.postgresql.org/docs/16/app-pgdump.html) · [PostgreSQL 16 pg_restore](https://www.postgresql.org/docs/16/app-pgrestore.html)

Use a temporary Python/httpx helper from the built backend image on the source project's internal `data` network. Confirm the project and network labels and the network's `Internal` flag before attaching a helper. Give capture helpers write access only to the new backup directory. The Qdrant API base URL inside that network is `http://qdrant:6333`. Use bounded HTTP timeouts and check both HTTP success and the JSON `status` of `ok`.

| Step | Qdrant request |
| --- | --- |
| Create | `POST /collections/aura_document_chunks/snapshots?wait=true`. Record the returned name, size and checksum. |
| Confirm | `GET /collections/aura_document_chunks/snapshots`. Confirm the completed snapshot is listed with the expected name and size. |
| Download | `GET /collections/aura_document_chunks/snapshots/{name}`. Stream bytes to a new file named `collection.snapshot`. Verify size and compare SHA-256 with the server checksum when present. |

[Create a collection snapshot](https://api.qdrant.tech/api-reference/snapshots/create-snapshot) · [Download a collection snapshot](https://api.qdrant.tech/api-reference/snapshots/get-snapshot)

For uploads, set `$BackendImage` to the built backend image and `$SourceUploads` to the source's `uploads` volume verified by the project and volume labels. The helper uses the image's non-root API UID and GID.

```powershell
docker --context $Context run --pull never --rm --network none `
    --mount "type=volume,source=$SourceUploads,target=/uploads,readonly" `
    --mount "type=bind,source=$BackupDir,target=/backup" `
    $BackendImage tar -C /uploads -cf /backup/uploads.tar .
if ($LASTEXITCODE -ne 0) { throw 'Upload archive failed' }
```

## Record and validate the manifest

Use UTF-8 JSON. Record `format` (use `1`), the application `commit`, `postgres_image` and `qdrant_image` including their digest pins, `revision`, `collection` name/configuration/indexes, `model_assets` identities, `source_project`, `quiesced_utc`, `completed_utc`, a `quiescence` description and the `restore_prerequisites`. The `artifacts` object maps each of `aura.dump`, `collection.snapshot`, `uploads.tar` and the `source.json` inventory to an object with `bytes` and `sha256`. Keep credentials and environment files separate.

- Before touching target data, require every field and expected artifact, compare byte counts and SHA-256, and validate archive readability. Use the `pg_restore` checks above and open the Qdrant snapshot and upload tar with an archive reader.
- Compare the upload tar with `source.json`. Allow only the optional root directory entry and one plain file per expected relative PDF path. AURA's upload files use a 32-character lowercase hexadecimal name ending in `.pdf`; tar may prefix each with `./`. Reject duplicate names, absolute paths, traversal, links, special files and entries outside the inventory. Check each file's contents, size, UID, GID and mode before extracting.
- Keep a trusted copy of the manifest and restrict who can modify the recovery set. Checksums verify integrity relative to the recorded digests. Authenticity depends on trusting the manifest. The quiet window and the source/target comparison establish application consistency.

## Restore into an empty target

Before creating any target resources, read `$SourceProject` from the validated manifest and choose a new `$TargetProject` absent from the initial Docker inventory. Construct `$TargetArgs` with the explicit target project, the absolute repository Compose file and the separate target environment file, following the [Docker setup guide](docker.md#install-and-configure). Run the preflight below once before creating the target. Record the target resource IDs when they are created. The restore blocks check ownership against that target project.

```powershell
if (!$SourceProject -or $TargetProject -cnotmatch '^[a-z0-9][a-z0-9_-]*$' -or $TargetProject -eq $SourceProject) {
    throw 'Choose a new Compose project for the restore target'
}
foreach ($kind in 'container', 'network', 'volume') {
    $listArgs = @('ls', '-q', '--filter', "label=com.docker.compose.project=$TargetProject")
    if ($kind -eq 'container') { $listArgs += '-a' }
    $existing = docker --context $Context $kind @listArgs
    if ($LASTEXITCODE -ne 0 -or $existing) { throw 'Target inventory check failed or target already exists' }
}

function Assert-RestoreResource($Kind, $Id, $Role) {
    if (!$SourceProject -or !$TargetProject -or $TargetProject -eq $SourceProject -or !$Id) {
        throw 'Restore requires a distinct, explicitly named target and a resource ID'
    }
    $template = if ($Kind -eq 'container') { '{{json .Config.Labels}}' } else { '{{json .Labels}}' }
    $json = docker --context $Context $Kind inspect --format $template $Id
    if ($LASTEXITCODE -ne 0 -or @($json).Count -ne 1) { throw 'Target resource lookup failed' }
    $labels = ConvertFrom-Json -InputObject $json
    $roleKey = if ($Kind -eq 'container') { 'service' } else { $Kind }
    if ($labels.'com.docker.compose.project' -cne $TargetProject -or
        $labels."com.docker.compose.$roleKey" -cne $Role) { throw 'Target resource ownership mismatch' }
}
```

1. Start only `postgres` and `qdrant` with `up -d --no-build --wait --wait-timeout 90 postgres qdrant`. Verify the image identities, project labels and absence of published data ports. Check that the target role owns its configured database, that the public schema has no application tables, and that `GET /collections` returns an empty list. Keep the target `init` and frontend stopped. Use `up --no-start --no-deps --no-build api` to prepare the pristine uploads and model volumes with the runtime directory ownership. Confirm the API is in `created` state and the uploads directory is empty. Stop if any check fails.
2. Copy the validated dump into the confirmed target container, verify the copied SHA-256 using `sha256sum`, then restore with the target's own role and database.

```powershell
$TargetPg = docker @TargetArgs ps -q postgres
if ($LASTEXITCODE -ne 0 -or @($TargetPg).Count -ne 1) { throw 'Expected one target PostgreSQL container' }
Assert-RestoreResource container $TargetPg postgres
docker --context $Context cp (Join-Path $BackupDir 'aura.dump') "${TargetPg}:/tmp/aura-rehearsal.dump"
if ($LASTEXITCODE -ne 0) { throw 'Target dump copy failed' }
$archiveHash = (Get-FileHash (Join-Path $BackupDir 'aura.dump') -Algorithm SHA256).Hash
$targetHash = docker @TargetArgs exec -T postgres sha256sum /tmp/aura-rehearsal.dump
if ($LASTEXITCODE -ne 0 -or ($targetHash -split ' ')[0] -ne $archiveHash) { throw 'Target dump checksum differs' }
docker @TargetArgs exec -T postgres pg_restore -U $TargetUser -d $TargetDb --single-transaction --exit-on-error --no-owner --no-privileges /tmp/aura-rehearsal.dump
if ($LASTEXITCODE -ne 0) { throw 'Database restore failed' }
```

3. Run `Assert-RestoreResource network $TargetDataNetwork data` on the recorded target network and verify its `Internal` flag. On that network, recover Qdrant with a bounded helper using a read-only archive mount. Require `GET /collections` to still return an empty list immediately before sending `collection.snapshot` as multipart field `snapshot` to `POST /collections/aura_document_chunks/snapshots/upload?wait=true&priority=snapshot&checksum=<sha256>`. Require a successful result and a green collection, then compare all point IDs, vectors, payloads, configuration and indexes with the inventory. [Recover from an uploaded snapshot](https://api.qdrant.tech/api-reference/snapshots/recover-from-uploaded-snapshot)
4. Restore the validated upload archive into the verified empty `$TargetUploads` volume. Check UID/GID `10001:10001` access using the backend image, including a temporary write/read/remove probe, and compare restored PDF hashes and metadata.

```powershell
Assert-RestoreResource volume $TargetUploads uploads
docker --context $Context run --pull never --rm --network none `
    --mount "type=volume,source=$TargetUploads,target=/uploads" `
    --mount "type=bind,source=$BackupDir,target=/backup,readonly" `
    $BackendImage tar -C /uploads --extract --preserve-permissions --no-same-owner --file=/backup/uploads.tar
if ($LASTEXITCODE -ne 0) { throw 'Upload restore failed' }
```

5. Compare restored data with the source inventory before starting init. Prepare the independent target model volume from a verified bundle using [model preparation](model-assets.md). The recovery set leaves retrieval weights and the host Ollama installation separate.
6. Start the target with the normal Compose procedure. Confirm init exits successfully, revision `625afa44aa81` for the rehearsal commit, the collection uses 384-dimensional cosine vectors with the required payload indexes, model assets are read-only, and frontend/API health and readiness match the [Docker guide](docker.md). Compare the source and target inventories again before new writes.

## Accept recovery and clean up

Open the restored frontend and list the original documents. Through its reverse proxy, use `POST /api/v1/search` with a `query` for a known fact, and `POST /api/v1/rag/answer` with a `question`. Check that the answer cites restored documents and chunks. Read the saved conversation with `GET /api/v1/conversations/{id}` and verify the completed research summary through a read-only SQL inspection of `research_runs`. A completed-report retrieval endpoint is currently unavailable. Create a new record, check its identifier against restored sequence state, restart without removing volumes, and repeat the reads.

Keep the source intact until target acceptance. For a disposable rehearsal, stop owned services gracefully, record exit statuses, and remove only resources whose exact project and identity were verified against the initial inventory. Remove temporary credentials and unneeded backup copies according to the retention policy. Preserve the requested verification evidence.

The [Checkpoint 19.3 report](checkpoint-19.3.md) records the measured synthetic rehearsal. It covers same-version logical and collection restoration from one quiesced backup. Restore timings depend on the workload and environment. Production recovery objectives, live-write consistency, and cross-version compatibility remain outside that verification.
