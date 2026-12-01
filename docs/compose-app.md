# Isolated application Compose configuration

`compose.app.yml` defines the local application topology. Always pass an
explicit new project name such as `aura-app-m18-<unique-id>`, the Compose file,
and the Compose environment file. Keep using that project name when referring
to its resources. The existing host development compose file and `.env`
stay separate.
The Compose file's fallback project name is `aura-app-m18` to keep it
distinct from the existing development project if `-p` is omitted. Use
`-p` with a unique name for each isolated project. Avoid `aura_starter`
and any other project name already in use.

| Service | Network | Address and storage |
| --- | --- | --- |
| `frontend` | `web` | `127.0.0.1:8080` by default, mapped to NGINX `8080` |
| `api` | `web` and `data` | `api:8000`, `uploads` at `/app/app/storage/uploads` |
| `init` | `data` | One-shot initialization using the backend image recipe and a read-only model volume |
| `postgres` | `data` | `postgres:5432`, `postgres_data` at `/var/lib/postgresql/data` with `PGDATA=/var/lib/postgresql/data/pgdata` |
| `qdrant` | `data` | `http://qdrant:6333`, `qdrant_data` at `/qdrant/storage` |

Both application services build from their repository Dockerfiles for Linux
amd64. The data services use the PostgreSQL 16.16 Bookworm and Qdrant 1.20.0
digest pins from the portable benchmark, with independent project volumes.
`data` is internal. Only the frontend publishes a port. The API's web
network may permit outbound connectivity. Network isolation is separate from
authentication, which the local workspace bootstrap does not provide.

The backend image creates the upload directory with UID/GID `10001:10001` and
mode `0750`. The owner verified that a fresh local named volume inherited
those attributes and was writable by the non-root user under Docker Engine
29.9.2. No root-based initialization is needed for a new upload volume under
that configuration. Existing or externally provisioned volumes may have
different ownership and require separate validation.

## Environment file

Create the ignored `.env.compose` from `.env.compose.example`. Use a
unique password, for example the 32-byte random hex value generated below.
The command refuses to overwrite an existing file.

```powershell
if (Test-Path -LiteralPath '.env.compose') { throw '.env.compose already exists' }
$Password = python -c 'import secrets; print(secrets.token_hex(32))'
if ($LASTEXITCODE -ne 0 -or $Password -notmatch '^[a-f0-9]{64}$') { throw 'Password generation failed' }
$Lines = Get-Content -LiteralPath '.env.compose.example' |
    ForEach-Object { $_ -replace '^AURA_APP_POSTGRES_PASSWORD=$', "AURA_APP_POSTGRES_PASSWORD=$Password" }
$Path = Join-Path (Get-Location).Path '.env.compose'
$File = [IO.File]::Open($Path, [IO.FileMode]::CreateNew)
try {
    $Bytes = [Text.Encoding]::UTF8.GetBytes(($Lines -join [Environment]::NewLine) + [Environment]::NewLine)
    $File.Write($Bytes, 0, $Bytes.Length)
} finally {
    $File.Dispose()
}
Remove-Variable Password, Lines, Bytes
```

Compose requires `AURA_APP_POSTGRES_PASSWORD` and passes the same database
name, user and password to PostgreSQL and libpq in the API. The API's
`DATABASE_URL=postgresql+psycopg://postgres:5432` holds only the endpoint.
`PGDATABASE`, `PGUSER` and `PGPASSWORD` supply the remaining parameters
without URL escaping. Keep the local file private and avoid printing
resolved service environments with real credentials. Docker users with
inspection access can read container environment values. Compose uses shell
variables in preference to the environment file, so clear conflicting
`AURA_APP_*` shell overrides. Once a project volume is initialized,
changing the file does not change PostgreSQL's existing credentials.

`AURA_APP_FRONTEND_PORT` can select another unused TCP port from 1 to 65535.
The bind address stays loopback. The API receives `QDRANT_URL=http://qdrant:6333`.
The default Qdrant client uses this setting in Compose and retains its
`http://localhost:6333` host default. The example retains
`ENVIRONMENT=development` because the workspace bootstrap requires it.
The three development identity inputs are optional local settings and do not
establish user authentication.

## Validate without starting services

Run from the repository root using a synthetic environment file. Use a
fresh PowerShell session without any `AURA_APP_*` overrides.

```powershell
$Project = 'aura-app-m18-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$Synthetic = New-TemporaryFile
try {
    Set-Content -LiteralPath $Synthetic.FullName -Encoding ascii -Value 'AURA_APP_POSTGRES_PASSWORD=config-probe-only'
    docker --context desktop-linux compose -p $Project -f compose.app.yml --env-file $Synthetic.FullName config --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Compose configuration validation failed' }
    docker --context desktop-linux compose -p $Project -f compose.app.yml --env-file $Synthetic.FullName config --services
    if ($LASTEXITCODE -ne 0) { throw 'Compose service inspection failed' }
} finally {
    Remove-Item -LiteralPath $Synthetic.FullName
}
```

Expect `frontend`, `api`, `init`, `postgres` and `qdrant`. Compose config
does not start containers. For host capacity and inventory, use
`docker --context desktop-linux info`,
`docker --context desktop-linux container ls --all`,
`docker --context desktop-linux network ls`, and
`docker --context desktop-linux volume ls`.

## Owner-verified host results

On Docker Compose 5.6.1 and Engine 29.9.2 (Linux amd64), the owner validated
the model using a synthetic environment file and an explicit isolated
project. The four services, network memberships above, internal data
network, frontend-only `127.0.0.1:8080:8080` binding, project-scoped
volumes, internal API URLs, and matching API/PostgreSQL database credentials
were confirmed in the resolved configuration. No private credentials were
printed. The temporary file was removed. No application Compose service
was started.

A fresh local volume mounted in two successive network-disabled containers
retained UID/GID `10001:10001` and mode `0750`. The first container
found the volume empty and wrote and read a file as the non-root user. The
second read the exact persisted bytes, deleted the file, and confirmed the
volume was empty. Both containers exited successfully. The verified backend
smoke image used for this check predates the Qdrant configuration fix.

The initial volume cleanup stopped when Windows PowerShell stripped quotes
from a Go template used to read the ownership label. Docker reported
`function "aura" not defined`, and the guard left the volume in place.
The owner then inspected ordinary Docker JSON, verified
the exact name, local driver and both labels, checked for container
references, removed the volume, and confirmed its absence. The original
and final container, network, and volume inventories matched. Both verified
application images were preserved.

## Reproduce the isolated upload-volume check

Run in PowerShell with the already verified backend smoke image available.
The probe runs Python with networking disabled and starts no AURA API.

```powershell
function Invoke-UploadDocker {
    $PSNativeCommandUseErrorActionPreference = $false
    docker --context desktop-linux @args
    if ($LASTEXITCODE -ne 0) { throw "Docker command failed: $($args[0]) $($args[1]) (exit $LASTEXITCODE)" }
}

function Get-UploadInventory {
    $Containers = @(Invoke-UploadDocker container ls --all --no-trunc --format '{{.ID}} {{.Names}} {{.State}}')
    $Networks = @(Invoke-UploadDocker network ls --no-trunc --format '{{.ID}} {{.Name}}')
    $Volumes = @(Invoke-UploadDocker volume ls --format '{{.Name}} {{.Driver}}')
    if (-not $Networks) { throw 'Expected a nonempty network inventory' }
    'Containers'
    $Containers | Sort-Object
    'Networks'
    $Networks | Sort-Object
    'Volumes'
    $Volumes | Sort-Object
}

function Assert-OwnedUploadVolume {
    $Json = (Invoke-UploadDocker volume inspect $Volume) -join "`n"
    $Info = @((ConvertFrom-Json -InputObject $Json -ErrorAction Stop))
    if ($Info.Count -ne 1 -or $Info[0].Name -cne $Volume -or
        $Info[0].Driver -cne 'local' -or
        $Info[0].Labels.'aura.checkpoint' -cne '18.4' -or
        $Info[0].Labels.'aura.probe' -cne $Probe) {
        throw 'Upload volume identity or ownership mismatch'
    }
}

$Tag = 'aura-backend-smoke:3fe77a995400'
$ImageId = Invoke-UploadDocker image inspect $Tag --format '{{.Id}}'
if ($ImageId -cne 'sha256:2712bf7fb429e6736155d3960d8e6faa506415b520f6f68e19ed23795ed2208d') {
    throw 'Expected the verified backend smoke image'
}
$Probe = [guid]::NewGuid().ToString('N')
$Volume = "aura-upload-probe-$Probe"
$Before = @(Get-UploadInventory)
if (@(Invoke-UploadDocker volume ls --quiet) -ccontains $Volume) { throw 'Probe volume already exists' }

$Source = @'
import os
from pathlib import Path
import stat
import sys

uploads = Path("/app/app/storage/uploads")
info = uploads.stat()
assert (os.getuid(), os.getgid()) == (10001, 10001)
assert (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (10001, 10001, 0o750)
sample = uploads / "probe.txt"
expected = b"AURA upload volume probe\n"
if sys.argv[1] == "write":
    assert not list(uploads.iterdir())
    sample.write_bytes(expected)
    assert sample.read_bytes() == expected
else:
    assert sample.read_bytes() == expected
    sample.unlink()
    assert not list(uploads.iterdir())
'@

$Created = $false
$Container = $null
$OperationError = $null
$CleanupErrors = @()
try {
    $Name = Invoke-UploadDocker volume create --driver local --label 'aura.checkpoint=18.4' --label "aura.probe=$Probe" $Volume
    if ($Name -cne $Volume) { throw 'Unexpected created volume name' }
    $Created = $true
    Assert-OwnedUploadVolume
    foreach ($Phase in @('write', 'read')) {
        $Container = Invoke-UploadDocker container create --interactive --network none --name "$Volume-$Phase" --mount "type=volume,source=$Volume,target=/app/app/storage/uploads" $ImageId python - $Phase
        if ($Container -cnotmatch '^[0-9a-f]{64}$') { $Container = $null; throw 'Invalid container ID' }
        & {
            $PSNativeCommandUseErrorActionPreference = $false
            $Source | docker --context desktop-linux container start --attach --interactive $Container
            if ($LASTEXITCODE -ne 0) { throw "Upload probe $Phase failed (exit $LASTEXITCODE)" }
        }
        $State = Invoke-UploadDocker container inspect $Container --format '{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}}'
        if ($State -cne 'exited 0 false') { throw "Unexpected upload probe state: $State" }
        Invoke-UploadDocker container rm $Container | Out-Null
        $Container = $null
    }
} catch {
    $OperationError = $_
} finally {
    if ($Container) {
        try { Invoke-UploadDocker container rm --force $Container | Out-Null }
        catch { $CleanupErrors += $_.Exception.Message }
    }
    if ($Created) {
        try {
            Assert-OwnedUploadVolume
            if (@(Invoke-UploadDocker container ls --all --quiet --filter "volume=$Volume").Count) {
                throw 'Upload volume still has container references'
            }
            Invoke-UploadDocker volume rm $Volume | Out-Null
            if (@(Invoke-UploadDocker volume ls --quiet) -ccontains $Volume) { throw 'Upload volume still exists' }
        } catch { $CleanupErrors += $_.Exception.Message }
    }
    try {
        $After = @(Get-UploadInventory)
        if (($Before -join "`n") -cne ($After -join "`n")) {
            $CleanupErrors += 'Docker inventories changed during the upload probe'
        }
    } catch { $CleanupErrors += $_.Exception.Message }
}
if ($OperationError) {
    if ($CleanupErrors) { Write-Warning -WarningAction Continue ($CleanupErrors -join ', ') }
    throw $OperationError
}
if ($CleanupErrors) { throw ($CleanupErrors -join ', ') }
'Upload ownership and persistence verified. Container, network, and volume inventories matched.'
```

## Start the application

Prepare and verify the model volume for the chosen project first. Use an
existing verified bundle and the explicit [model preparation procedure](model-assets.md#explicit-preparation).
Keep using the same Compose project and environment file. Leave the
`model-prep` profile disabled for normal startup. Then run from
the repository root:

```powershell
$ComposeArgs = @('--context', 'desktop-linux', 'compose', '-p', $Project,
                 '-f', 'compose.app.yml', '--env-file', '.env.compose')
docker @ComposeArgs up -d --build --wait --wait-timeout 180
docker @ComposeArgs ps -a
```

PostgreSQL and Qdrant must pass their TCP listener and HTTP `/readyz`
health checks, respectively. The PostgreSQL listener check establishes
server availability. `init` separately authenticates as the configured
libpq user, verifies the model bundle, and runs the packaged Alembic chain.
The current head is `625afa44aa81`. The initializer checks the resulting
revision and holds a PostgreSQL transaction advisory lock to exclude other
instances of the same initializer targeting that database. Run manual
Alembic commands separately from Compose initialization. PostgreSQL
connection attempts are limited to eight with a three-second connect
timeout and one-second pauses. Migration statements have a 30-second
statement timeout and a five-second lock timeout.

`init` checks existing Qdrant metadata before migration and creates
`aura_document_chunks` if absent. It requires one unnamed 384-dimensional
cosine vector and matching indexes for `workspace_id` (integer),
`retrievable` (boolean), and `document_id` (integer). It adds missing
indexes and checks the resulting metadata. An incompatible vector
configuration or existing index fails initialization and remains in
place for diagnosis. PostgreSQL and Qdrant have separate transaction
boundaries. PostgreSQL DDL commits after Qdrant initialization succeeds,
and completed Qdrant writes may survive a PostgreSQL rollback. Repeating
initialization revalidates compatible state, completes missing setup, and
preserves existing data. See the [Qdrant metadata API](https://api.qdrant.tech/api-reference/collections/get-collection)
and [Alembic connection sharing](https://alembic.sqlalchemy.org/en/latest/cookbook.html#sharing-a-connection-across-one-or-more-programmatic-migration-commands).

Compose starts the API after `init` exits successfully. The frontend
waits for API readiness at startup so the first page load has a usable
core API behind it. It stays running during later dependency interruptions.
Development workspace bootstrap still occurs on its normal application
request path. The supported stack configuration is `development`.

## Liveness and readiness

| Endpoint | Result |
| --- | --- |
| `GET /api/v1/health` | HTTP 200 and `{"status":"ok","service":"aura-api"}` while the API responds |
| `GET /api/v1/ready` | HTTP 200 when PostgreSQL is at the packaged head, the Qdrant collection and indexes are compatible, and model assets verified at API startup. Otherwise returns HTTP 503. |

Readiness returns `status`, `service`, dependency statuses for
`postgres`, `qdrant`, `model_assets`, and `ollama`, and the boolean
capabilities `documents_and_retrieval` and `generation`. Ollama is checked
with `GET /api/tags` for the configured model. When it is unreachable or
the model is absent, core readiness can still return 200 and generation
is false. A positive generation check establishes endpoint reachability
and model presence. Live answer quality and inference remain integration
checks.

Dependency probes run concurrently with a four-second response budget.
Overlapping readiness requests share one batch per API worker. At the
deadline the batch reports `timeout` and requests cancellation without
waiting for driver cleanup. A dependency keeps its task slot until cleanup
finishes. Subsequent batches report `timeout` for that slot and check the
other dependencies normally. The next eligible batch starts a fresh check.
Late values and failures do not change readiness results already returned.

Each worker can have at most one operation per dependency outstanding.
PostgreSQL uses one standalone, read-only autocommit session outside the
application pool, plus the driver's cancellation exchange if needed.
Qdrant uses a metadata GET. Readiness performs no migrations, index writes,
workspace bootstrap, downloads, or inference. The API checks the model
bundle once at process startup. Loader verification from Checkpoint 18.5
still applies when a model is opened. See [model assets](model-assets.md).

On shutdown the API cancels the shared batch, requests cancellation of
outstanding dependency work, and waits up to four seconds for cleanup.
Cancellations depend on the driver cooperating. An operation that has not
finished keeps its slot while the service is running. Shutdown reports
unfinished cleanup after its wait budget. Response timing also depends on
event-loop scheduling.

## Recover without resetting volumes

- If startup fails, inspect `docker @ComposeArgs ps -a` and
  `docker @ComposeArgs logs init postgres qdrant api`. Logs are for local
  diagnosis. Keep Compose environment files private.
- For a missing bundle, prepare it explicitly. For a corrupt published
  bundle, follow the model asset guide and recover from a verified source.
  Restart the API after the corrected bundle is available so it checks
  the files again.
- For PostgreSQL authentication errors, reconcile the environment with
  the existing database credentials. Updating the environment file leaves
  the password in an initialized volume unchanged. For a migration error
  or an incompatible collection, inspect the existing state and resolve
  the conflict before retrying.
- After correcting an initialization failure, run the same Compose
  `up` command against the same project. A compatible database and
  collection can be initialized repeatedly. A normal shutdown is
  `docker @ComposeArgs down`, which preserves the project volumes.
- During a PostgreSQL or Qdrant interruption after startup, liveness stays
  available and readiness falls to 503. Once those services recover with
  compatible state, readiness returns to 200 on a new probe. Compose
  health status does not automatically restart containers or rerun
  migrations. Failed application requests still require caller retry.

Comprehensive end-to-end application workflows and peak inference resource
usage remain separate verification work.

## Checkpoint 18.6 runtime verification

On December 1, 2026, Docker Desktop Linux Engine 29.9.2 and Compose 5.6.1
built the project and started it on fresh isolated PostgreSQL and Qdrant
volumes. The initializer authenticated over TCP, migrated to
`625afa44aa81`, and created the expected collection and indexes. The
API and initializer ran as UID/GID `10001:10001` with the model volume
mounted read-only. The frontend published only on host loopback.

Missing and corrupt models, an incorrect PostgreSQL password, and a
deliberate migration conflict made initialization exit with code 1. The
asset and migration failures blocked API startup. The failed migration
rolled back earlier DDL and preserved the conflicting test table. A second
initializer was rejected while the advisory lock was held. A separate
Qdrant fixture with an incompatible collection kept its vectors and
payloads after initialization was rejected.

After startup, stopping each data service separately produced readiness
HTTP 503 while liveness stayed at HTTP 200. Restoring the service returned
readiness to 200 without rerunning the initializer. Repeated initialization
and an API restart preserved PostgreSQL and Qdrant test records.
The API stopped cleanly with exit code 0. After ownership-checked cleanup,
the before and after inventories matched for containers, networks,
volumes, and non-dangling images.

Windows Python 3.12.16 Core passed 915 tests, with 10 skipped and 11
deselected. The live Qdrant and real-model selection passed all 11 tests
using disposable Qdrant storage and the existing verified assets.

The host Ollama server was initially stopped. After one approved start
with its existing configuration, it listened on `127.0.0.1:11434`. Bounded
version and model-list requests succeeded both on Windows loopback and
through `host.docker.internal:11434` from the API container. The server
reported `0.40.16` and listed `qwen2.5:3b`. A probe against an unavailable
Ollama endpoint still returned core readiness HTTP 200 with generation
disabled. Live answer generation remains a Checkpoint 18.7 verification.

The fresh portable benchmark used a separate isolated PostgreSQL and Qdrant
lifecycle and existing verified models. All 20 quality comparisons passed
with zero policy warnings. All 180 ordered rankings matched the trusted
baseline and 49 scores differed. Diagnostic latencies were higher during
the concurrent Windows run with `OMP_NUM_THREADS=2`. The benchmark
uses its own initialization path.

### Readiness deadline remediation

The original four-second timeout canceled the readiness coroutine in place.
psycopg 3.3.9 could continue handling an active query cancellation before
the coroutine returned. The same driver-path reproduction with a simulated
1.25-second cleanup delay returned in 5.281 seconds before remediation
and 4.016 seconds afterward. Docker's five-second HTTP timeout stayed in
place.

The corrected image built and initialized a fresh disposable Compose
project at `625afa44aa81` with the existing model assets. While a real
PostgreSQL statement was blocked on a table lock, eight concurrent requests
returned HTTP 503 in 2.062–2.141 seconds. PostgreSQL showed one active
readiness SQL session. With the disposable database paused during an
active query, eight concurrent requests returned 503 in 3.563–4.063
seconds. Eight requests during cleanup returned 503 in 0.266–0.375
seconds. Two PostgreSQL transport sockets were visible during the cleanup
phase. Liveness returned HTTP 200 in 0.047 seconds, and readiness
returned to 200 after the database resumed and released the lock.

In a separate stalled-query trial, the API shut down with exit code 0
in 2.281 seconds while the database remained paused. The driver logged
that a second cancellation interrupted cleanup. The disposable database
was then resumed. Cleanup removed only owned resources and the original
Docker inventories matched.

After remediation, focused tests passed 59 with one skip, full Core passed
916 with 10 skipped and 11 deselected, and all 11 live Qdrant and real-model
tests passed. The earlier retrieval benchmark remains the quality evidence
for this checkpoint. This change affects the readiness lifecycle.
