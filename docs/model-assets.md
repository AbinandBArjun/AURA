# Verified retrieval models and host Ollama

Host development keeps its existing model lookup and caches. Set
`MODEL_ASSETS_DIR` to an existing bundle root to opt in to verified-local
loading. Compose uses `/home/aura/model-assets`, mounts the project volume
read-only in `api`, and sets both Hugging Face offline flags. The
`model-prep` profile mounts it writable, runs as UID/GID 10001 and has its
own network. It receives no database credentials or application data
volumes and is inactive by default.

| Asset | Approved revision or SHA-256 | Verified bytes |
| --- | --- | ---: |
| `sentence-transformers/all-MiniLM-L6-v2` | `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` | 91,567,913 |
| `cross-encoder/ms-marco-MiniLM-L-6-v2` | `233902d25c440f23af6f7d6e94d2946bac0bee0a` | 91,815,758 |
| tiktoken 0.14.0 `cl100k_base` vocabulary | `223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7` | 1,681,126 |

The two model JSON files are copied from the approved benchmark inputs.
Their canonical JSON SHA-256 values are
`a99f026a4d5eedc4c20f5b1b0a302060d7f83b0cdfc66f4e0883c8cb5a9f071b` and
`39e01cfe3dd53ac822b09714817c2584c3d3f052a4a618849828924a82c8848e`, respectively.
The bundle contains 17 files totaling 185,064,797 bytes (176.49 MiB). Staging
becomes the published bundle by rename. Importing from another directory
retains that source copy. Each project that provisions its own volume stores
another copy. CPU inference uses memory beyond the previous idle snapshot.
Peak memory and inference timing remain unmeasured.

The loaders verify files before opening local safetensors on CPU, with
local-only loading and remote code disabled. The tokenizer reads the
verified vocabulary directly. `TIKTOKEN_CACHE_DIR` points at that same
read-only tokenizer directory. Other writable backend caches remain in
the container layer. Embeddings load with their service instance.
Reranking stays lazy. Request-scoped services may initialize models
repeatedly, which can add latency.

Verified-local mode accepts only the approved model identities. A host
development override must still return 384 dimensions. Matching dimensions
alone do not make vectors interchangeable with an existing collection.

## Explicit preparation

From the repository root, use a unique project name and clear conflicting
`AURA_APP_*` shell overrides. The synthetic password satisfies Compose
interpolation and does not reach the preparation service. Run these
commands only after approval. They leave the application stack stopped.

```powershell
$Project = 'aura-app-m18-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$Synthetic = New-TemporaryFile
try {
    Set-Content -LiteralPath $Synthetic.FullName -Encoding ascii -Value 'AURA_APP_POSTGRES_PASSWORD=model-probe-only'
    $ComposeArgs = @('compose', '-p', $Project, '-f', 'compose.app.yml',
                     '--env-file', $Synthetic.FullName, '--profile', 'model-prep')
    docker --context desktop-linux @ComposeArgs build api model-prep
    if ($LASTEXITCODE -ne 0) { throw 'Model-capable image build failed' }

    $Source = Read-Host 'Enter the approved local bundle root'
    $Source = (Resolve-Path -LiteralPath $Source -ErrorAction Stop).ProviderPath
    docker --context desktop-linux @ComposeArgs run --rm --no-deps --volume "${Source}:/approved:ro" model-prep --source /approved
    if ($LASTEXITCODE -ne 0) { throw 'Model preparation failed' }
} finally {
    Remove-Item -LiteralPath $Synthetic.FullName
}
```

The source must contain `verified-v1/{embedding,reranker,tokenizer}`.
Place only the approved model files in the first two directories and the
tiktoken cache file `9b5ad71b2ce5302211f9c61530b329a4922fc6a4` in the
third. If local assets are unavailable, replace the source prompt and run
command inside the `try` block with the following, only after approving
approximately 176.49 MiB of pinned retrieval downloads.

```powershell
docker --context desktop-linux @ComposeArgs run --rm --no-deps model-prep --download
if ($LASTEXITCODE -ne 0) { throw 'Model preparation failed' }
```

Valid bundles are reused. An incomplete or altered published bundle fails
verification and is left in place. Preparation verifies all staging files
and publishes them with a same-volume rename. A directory lock excludes
cooperating writers. An interrupted process may leave `.prepare.lock` and
`.model-*` staging data. Confirm the writer has stopped before removing
only those remnants from the owned model volume, or use a fresh isolated
project. Power-loss durability is outside this guarantee. Keep write access
to the model volume limited to the preparation service and its operator.

## Owner-side Docker verification

Reuse `$Project` above. This probe checks fresh model-volume ownership and
actual application loaders with network access disabled. The previous
backend smoke image predates these loaders. Use the newly built API image.

```powershell
$Volume = "${Project}_model_assets"
$Json = docker --context desktop-linux volume inspect $Volume
if ($LASTEXITCODE -ne 0) { throw 'Model volume inspection failed' }
$Meta = @(ConvertFrom-Json ($Json -join "`n") -ErrorAction Stop)
if ($Meta.Count -ne 1 -or $Meta[0].Name -cne $Volume -or $Meta[0].Driver -cne 'local' -or
    $Meta[0].Labels.'com.docker.compose.project' -cne $Project -or
    $Meta[0].Labels.'com.docker.compose.volume' -cne 'model_assets') { throw 'Unexpected model volume' }
$Image = docker --context desktop-linux image inspect "${Project}-api" --format '{{.Id}}'
if ($LASTEXITCODE -ne 0 -or $Image -notmatch '^sha256:[0-9a-f]{64}$') { throw 'Expected the newly built API image' }
$Name = 'aura-model-probe-' + [guid]::NewGuid().ToString('N')
@'
import math
import os
from pathlib import Path
import stat
from app.chunking.text_chunker import TextChunker
from app.core.prepare_model_assets import verify_bundle
from app.embeddings.embedding_service import EmbeddingService
from app.retrieval.cross_encoder_reranker import CrossEncoderReranker

root = Path(os.environ["MODEL_ASSETS_DIR"])
info = root.stat()
assert (os.getuid(), os.getgid()) == (10001, 10001)
assert (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (10001, 10001, 0o750)
assert os.statvfs(root).f_flag & os.ST_RDONLY
verify_bundle(root)
v = EmbeddingService().embed_text("retrieval augmented generation")
assert len(v) == 384 and all(math.isfinite(x) for x in v)
assert math.isclose(math.sqrt(sum(x*x for x in v)), 1, abs_tol=1e-6)
rows = CrossEncoderReranker().rerank("vector search", [
    {"text": "Vector search ranks semantic neighbors."}, {"text": "Tea is an infusion."},
])
assert "semantic" in rows[0]["text"] and all(math.isfinite(row["score"]) for row in rows)
assert TextChunker().encoding.encode("hello world") == [15339, 1917]
print("Verified CPU retrieval models and tokenizer with networking disabled")
'@ | docker --context desktop-linux run --pull never --rm -i --name $Name --network none `
    --mount "type=volume,source=$Volume,target=/home/aura/model-assets,readonly" `
    -e MODEL_ASSETS_DIR=/home/aura/model-assets -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 $Image python -
if ($LASTEXITCODE -ne 0) { throw 'Network-disabled model check failed' }
```

## Probe host Ollama without generation

Compose defaults to `http://host.docker.internal:11434` and `qwen2.5:3b`.
Use `AURA_APP_OLLAMA_BASE_URL` and `AURA_APP_OLLAMA_MODEL` to override
them. Host development keeps `http://localhost:11434`. A response on
host loopback does not establish Docker reachability. Containerized Ollama
is deferred. This checkpoint introduces no Ollama image or published port.

```powershell
function Get-OllamaProbeInventory {
    $Containers = @(docker --context desktop-linux container ls -a --no-trunc --format '{{.ID}} {{.State}}')
    if ($LASTEXITCODE -ne 0) { throw 'Container inventory unavailable' }
    $Networks = @(docker --context desktop-linux network ls --no-trunc --format '{{.ID}} {{.Name}}')
    if ($LASTEXITCODE -ne 0 -or -not $Networks) { throw 'Network inventory unavailable' }
    $Volumes = @(docker --context desktop-linux volume ls --format '{{.Name}} {{.Driver}}')
    if ($LASTEXITCODE -ne 0) { throw 'Volume inventory unavailable' }
    'Containers'; $Containers | Sort-Object
    'Networks'; $Networks | Sort-Object
    'Volumes'; $Volumes | Sort-Object
}

$Image = docker --context desktop-linux image inspect aura-backend-smoke:3fe77a995400 --format '{{.Id}}'
if ($LASTEXITCODE -ne 0 -or $Image -cne 'sha256:2712bf7fb429e6736155d3960d8e6faa506415b520f6f68e19ed23795ed2208d') {
    throw 'Expected the verified backend smoke image'
}
$Name = 'aura-ollama-probe-' + [guid]::NewGuid().ToString('N')
$Before = @(Get-OllamaProbeInventory)
$ProbeExit = & {
    $PSNativeCommandUseErrorActionPreference = $false
    @'
import json
from urllib.request import build_opener, ProxyHandler

base = "http://host.docker.internal:11434"
http = build_opener(ProxyHandler({}))
with http.open(base + "/api/version", timeout=5) as response:
    version = json.load(response)["version"]
with http.open(base + "/api/tags", timeout=5) as response:
    models = json.load(response)["models"]
assert any(model["name"] == "qwen2.5:3b" for model in models), "Required model absent"
print("Ollama", version, "has qwen2.5:3b")
'@ | docker --context desktop-linux run --pull never --rm -i --name $Name --network bridge $Image python - | Out-Host
    $LASTEXITCODE
}
try {
    $After = @(Get-OllamaProbeInventory)
    if (($Before -join "`n") -cne ($After -join "`n")) { throw 'Docker inventories changed' }
} catch {
    if ($ProbeExit -ne 0) { Write-Warning -WarningAction Continue $_.Exception.Message }
    else { throw }
}
if ($ProbeExit -ne 0) { throw "Container-to-host Ollama probe failed (exit $ProbeExit)" }
```

The probe sends GET version and model-list requests and uses no application
mounts or credentials. If unreachable, record the failure and keep the
host bind configuration intact. Migrations, collection checks, dependency
readiness, and full-stack startup remain separate work.

## Checkpoint 18.5 verification on Windows

On December 1, 2026, Docker Desktop Linux Engine 29.9.2 and Compose 5.6.1
built the API and the preparation service under a disposable project. The
API image contained both approved manifests. The runtime filesystem check
found no model weights, tokenizer vocabulary, or benchmark implementation.
Compose validation passed with and without the preparation profile. The
Buildx check completed without warnings.

The preparation service imported the existing verified bundle, reused it
when the source was absent, and passed a separate verification run. The
17 files totaled 185,064,797 bytes. The model volume root inherited UID/GID
`10001:10001` and mode `0750`. With `--network none` and a read-only
mount, an attempted write failed with `EROFS`. CPU inference produced
384 finite embedding components with L2 norm `0.999999990`. The reranker
ranked the relevant passage first and returned finite scores. The tokenizer
matched `cl100k_base` for ASCII, Unicode, whitespace, and special-token probes.
In separate negative tests, all three loaders rejected missing, corrupt, and
symbolically linked assets before reaching a fallback loader or socket call.
The standalone API returned HTTP 200 with an in-memory SQLite configuration
and exited cleanly with code 0. Cleanup verified ownership before removing
the disposable resources. The original container, network, volume, and
non-dangling image inventories matched after cleanup.

The final Windows Python 3.12.16 Core run passed 892 tests, with 10 skipped
and 11 deselected. All five real-model tests passed separately with existing
assets, including the socket-blocked application-loader test. Link detection
now uses file metadata to reject both symbolic links and Windows junctions
on the tested runtimes.

The fresh portable quality candidate passed all 20 metric checks across five
retrieval configurations. All 180 ordered rankings matched the baseline.
The checker reported 49 score differences and higher diagnostic latencies
in this run. The Windows run used two CPU threads and overlapped other
verification, so the latency deltas do not establish a performance regression.
The candidate was generated with existing local assets against isolated
PostgreSQL and Qdrant services, which the benchmark lifecycle removed.

The installed Ollama client reported `0.40.16`. The `qwen2.5:3b` manifest
and five referenced blobs were present and matched the recorded sizes,
totaling 1,929,912,432 bytes. Both host loopback requests were refused, and
both container requests to `host.docker.internal:11434` reported an
unreachable network. Live Ollama connectivity, peak inference memory and
full-stack readiness were outside the verified results of this 18.5 run.
Later checkpoints verified live generation and recorded bounded resource
samples. [Milestone 19 acceptance evidence](deployment-readiness.md#final-acceptance-matrix)
