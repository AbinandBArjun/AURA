# AURA backend image

Build from the repository root with Docker Desktop's Linux engine or a Linux
Docker Engine with BuildKit. The image targets Linux amd64 and uses the
[official Python 3.12.16 Bookworm slim image](https://hub.docker.com/_/python).
The Dockerfile pins the amd64 manifest. Its parent multi-platform index is
`sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64`.
The build downloads about 350 MiB of Python wheels, including about 200 MiB of
CPU Torch, in addition to the Python base. Allow disk for the build cache and
unpacked layers.

## Build and smoke test on Windows

Run in PowerShell from the repository root. Check the free disk and Docker
memory before building. The smoke test uses an ephemeral loopback port and
an in-memory SQL URL and does not make inference, database or vector requests.

```powershell
docker --context desktop-linux info --format '{{.OSType}} {{.NCPU}} {{.MemTotal}}'
if ($LASTEXITCODE -ne 0) { throw 'Docker Engine is unavailable' }
Get-PSDrive C | Select-Object Name, Free
$Id = [guid]::NewGuid().ToString('N')
$Image = "aura-backend-smoke:$Id"
$Name = "aura-backend-smoke-$Id"
$ExistingTag = docker --context desktop-linux image ls --filter "reference=$Image" --quiet
if ($LASTEXITCODE -ne 0 -or $ExistingTag) { throw 'Cannot use the generated smoke image tag' }

function Get-SmokeInventory {
    $Containers = @(docker --context desktop-linux container ls --all --no-trunc --format '{{.ID}} {{.Names}} {{.State}}')
    if ($LASTEXITCODE -ne 0) { throw 'Container inventory failed' }
    $Networks = @(docker --context desktop-linux network ls --no-trunc --format '{{.ID}} {{.Name}}')
    if ($LASTEXITCODE -ne 0 -or -not $Networks) { throw 'Network inventory failed or was empty' }
    $Volumes = @(docker --context desktop-linux volume ls --format '{{.Name}} {{.Driver}}')
    if ($LASTEXITCODE -ne 0) { throw 'Volume inventory failed' }
    'Containers'
    $Containers | Sort-Object
    'Networks'
    $Networks | Sort-Object
    'Volumes'
    $Volumes | Sort-Object
}

$Before = @(Get-SmokeInventory)

docker --context desktop-linux buildx build --check --platform linux/amd64 backend
if ($LASTEXITCODE -ne 0) { throw 'Docker build checks failed' }
docker --context desktop-linux buildx build --load --platform linux/amd64 --tag $Image backend
if ($LASTEXITCODE -ne 0) { throw 'Backend image build failed' }
docker --context desktop-linux image inspect $Image --format '{{.Id}} {{.Size}} {{.Config.User}} {{json .Config.Cmd}}'
if ($LASTEXITCODE -ne 0) { throw 'Image inspection failed' }

$Container = $null
try {
    @'
import os
from pathlib import Path
import subprocess
import sys
import torch

assert os.getuid() == os.getgid() == 10001
assert not os.access("app/main.py", os.W_OK)
writable = ("app/storage/uploads", os.environ["HF_HOME"],
            os.environ["TIKTOKEN_CACHE_DIR"], os.environ["TMPDIR"])
assert all(Path(path).is_dir() and os.access(path, os.W_OK) for path in writable)
assert Path("alembic.ini").is_file() and any(Path("migrations/versions").glob("*.py"))
assert not any(Path(".").glob(".env*")) and not Path("tests").exists()
assert not any(Path(".").rglob("*.safetensors"))
assert torch.version.cuda is None and torch.version.hip is None
print("UID/GID:", os.getuid(), os.getgid(), "Torch:", torch.__version__)
subprocess.run([sys.executable, "-m", "pip", "--no-cache-dir", "check"], check=True)
'@ | docker --context desktop-linux run --rm -i --network none $Image python -
    if ($LASTEXITCODE -ne 0) { throw 'Image content or permission smoke test failed' }

    $ContainerId = docker --context desktop-linux create --name $Name -p '127.0.0.1::8000' -e 'DATABASE_URL=sqlite://' -e 'HF_HUB_OFFLINE=1' -e 'TRANSFORMERS_OFFLINE=1' $Image
    if ($LASTEXITCODE -ne 0 -or $ContainerId -notmatch '^[0-9a-f]{64}$' -or @($ContainerId).Count -ne 1) {
        throw 'Smoke container creation failed or returned no usable ID'
    }
    $Container = $ContainerId
    docker --context desktop-linux start $Container
    if ($LASTEXITCODE -ne 0) { throw 'Smoke container startup failed' }
    $Address = docker --context desktop-linux port $Container 8000/tcp
    if ($LASTEXITCODE -ne 0 -or $Address -notmatch '^127\.0\.0\.1:\d+$') {
        throw 'Missing isolated loopback binding'
    }
    $Health = $null
    for ($Attempt = 0; $Attempt -lt 30; $Attempt++) {
        try {
            $Health = Invoke-RestMethod "http://$Address/api/v1/health" -TimeoutSec 2
            break
        } catch {
            Start-Sleep -Seconds 1
        }
    }
    if ($Health.status -ne 'ok' -or $Health.service -ne 'aura-api') {
        throw 'Backend liveness check failed'
    }
    $Health
    docker --context desktop-linux stop --timeout 15 $Container
    if ($LASTEXITCODE -ne 0) { throw 'Smoke container stop failed' }
    & {
        # Windows PowerShell can wrap redirected native stderr in ErrorRecords.
        $ErrorActionPreference = 'Continue'
        $PSNativeCommandUseErrorActionPreference = $false
        $Logs = @(docker --context desktop-linux logs $Container 2>&1)
        $LogExit = $LASTEXITCODE
        if ($LogExit -ne 0) { throw "Docker logs failed (exit $LogExit): $($Logs -join ' ')" }
        if (($Logs -join "`n") -notmatch 'Application shutdown complete') {
            throw 'Graceful shutdown was not observed'
        }
    }
    $State = docker --context desktop-linux container inspect --format '{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}}' $Container
    if ($LASTEXITCODE -ne 0 -or $State -cne 'exited 0 false') {
        throw "Unexpected smoke container state: $State"
    }
} finally {
    try {
        if ($Container) {
            docker --context desktop-linux rm -f $Container
            if ($LASTEXITCODE -ne 0) { throw 'Owned smoke container cleanup failed' }
        }
    } finally {
        $After = @(Get-SmokeInventory)
        if (($Before -join "`n") -cne ($After -join "`n")) {
            throw 'Docker inventory changed during the smoke test'
        }
        'Container, network and volume inventories matched.'
    }
}
```

The Dockerfile runs `pip check`, imports the backend and native dependencies
without loading model weights, checks that Torch has no CUDA or ROCm build,
and lists Alembic heads. The health endpoint checks application liveness.
PostgreSQL, Qdrant, Ollama and retrieval readiness require separate integration checks.

The project owner built and tested the image using Docker Desktop Linux
Engine 29.9.2 on amd64. Docker inspected image
`sha256:2712bf7fb429e6736155d3960d8e6faa506415b520f6f68e19ed23795ed2208d` at
2,319,178,420 bytes. The runtime check confirmed UID/GID 10001 and CPU Torch,
and the API returned HTTP 200. The container exited cleanly with code 0,
without an OOM kill, and was removed. Before-and-after Docker resource
inventories matched. The idle container used 498.7 MiB in one snapshot.
Peak inference memory was unmeasured. The smoke image remains available.

The image runs one Uvicorn worker as UID/GID 10001. Application source and
migrations are root-owned. The runtime user owns `/app/app/storage/uploads`,
the two model/tokenizer cache directories under `/home/aura/.cache`, and
`/tmp/aura`. Use compatible ownership when mounting storage later. The image
contains the migration tree but startup does not run migrations. The image
contains no model weights and permits normal model and tokenizer fetching at
runtime. Verified model preparation, offline inference, Ollama connectivity
and Compose orchestration are separate checkpoints. This image is intended
for local integration and demonstrations.

## Maintain the Linux CPU lock

From the backend directory, use CPython 3.12 with pip and curl on PATH. Use a
local virtual environment for the lock-generation tools:

```powershell
cd backend
python -m pip install 'uv==0.13.9' 'packaging==26.4'
python lock_linux_cpu.py
# To reconsider a transitive dependency while preserving other available pins:
python lock_linux_cpu.py --upgrade-package urllib3
```

Review direct constraints in `requirements.runtime.in` before regeneration.
The generator resolves as CPython 3.12.16 on x86-64 glibc 2.36 against PyPI,
with only binary wheels. Torch is the explicit, hash-pinned
[official CPU wheel](https://download.pytorch.org/whl/cpu/torch/).
It selects target wheel filenames from official PyPI release metadata, checks
that their SHA-256 digests are in the resolver output, and verifies each
download before writing its hash to the lock. Preserve the existing lock
during normal updates so the resolver can reuse current versions. The
byte-identical regeneration check used the existing lock as a resolution
seed. A fresh resolution can pick different transitive versions as the
package index changes. Hashes verify artifact identity. Review the resulting
version, source and hash diff, then rebuild and run the smoke tests. For a Torch
update, verify the new CPU wheel URL and SHA-256 against the official index
before changing the direct input. Keep the Python base digest and target in
the generator aligned when updating Python.

The resulting lock is specific to CPython 3.12 Linux amd64 on the selected
Debian base. Windows development and existing CI jobs continue to install
`requirements.txt`. Their range-based resolution can still drift.
