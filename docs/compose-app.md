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

Expect `frontend`, `api`, `postgres` and `qdrant`. Compose config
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

## Remaining integration work

Configuration checks establish the intended topology and parameter
mapping. Live database authentication and runtime network enforcement
still require an integration run. The upload probe verifies only storage,
leaving live Qdrant with the corrected client and fresh retrieval benchmark
reproduction unverified. Checkpoint 18.5 handles model and tokenizer assets
and Ollama wiring. Checkpoint 18.6 handles migrations, collection
compatibility, dependency readiness, and startup ordering. The HTTP
liveness endpoints do not exercise those dependencies. Complete startup,
end-to-end workloads, and peak inference resource usage remain untested.
