# Run AURA with Docker

This guide runs the local-first application on Windows with PowerShell and Docker Desktop. Use [compose.app.yml](../compose.app.yml) for the full stack. The [root development instructions](../README.md#local-setup) use a separate Compose file and run application processes on the host.

## Architecture

```mermaid
flowchart LR
    Browser["Host browser"] -->|"127.0.0.1:8080 by default"| Frontend
    subgraph Web["Compose web network"]
        Frontend["frontend:8080 · NGINX and SPA"]
        API["api:8000 · FastAPI"]
        Frontend -->|"/api/v1"| API
    end
    subgraph Data["Internal Compose data network"]
        PG["postgres:5432"]
        QD["qdrant:6333"]
        Init["init · one shot"]
        Init --> PG
        Init --> QD
    end
    API --> PG
    API --> QD
    API -->|"host.docker.internal:11434 by default"| Ollama["Host Ollama · 127.0.0.1:11434"]
    API --> Uploads[("uploads")]
    PG --> PgData[("postgres_data")]
    QD --> QData[("qdrant_data")]
    subgraph PrepNet["Separate model-prep network"]
        Prep["model-prep · explicit run"]
    end
    Prep -->|write| Models[("model_assets")]
    Models -->|read-only| Init
    Models -->|read-only| API
```

```mermaid
flowchart LR
    Prepare["Explicitly prepare and verify model bundle"] --> Init
    PG["PostgreSQL health check"] --> Init
    QD["Qdrant health check"] --> Init
    Init["init verifies assets, migrates and checks storage"] -->|exit 0| API["API starts and checks core readiness"]
    API -->|healthy| Frontend["Frontend starts"]
```

The API joins both `web` and `data`. The frontend is the only service with a published port. The initializer joins only `data`. Preparation has its own network, no application data mounts, and no database credentials.

## Install and configure

- Install Git and [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/). Start Docker Desktop with its Linux container engine. Use the Compose plugin and an engine that can build and run `linux/amd64` images.
- Install [Ollama for Windows](https://docs.ollama.com/windows) if you want grounded answers, conversation turns, or research. Documents and retrieval can run without it. Git, Docker and PowerShell suffice for the container flow. Python and Node are supplied by the builds.
- Cold image builds need registry, PyPI, and npm access or populated caches. Model preparation has a separate explicit import or download step. The backend uses CPU inference for retrieval. Ollama runs separately on the host and can use hardware acceleration.

The complete stack was tested on Windows with Docker Desktop Linux Engine **29.9.2**, Compose **5.6.1**, headless Chrome **158**, and host Ollama **0.40.16**. Ubuntu 24.04 hosted CI verified the Core, integration, and frontend build jobs. The complete stack and its host bridge were verified on Windows.

Run the setup from the repository root in PowerShell. For a fresh checkout:

```powershell
git clone https://github.com/AbinandBArjun/AURA.git
if ($LASTEXITCODE -ne 0) { throw 'Clone failed' }
Set-Location AURA
```

Pick a new project name on first setup. Save that name and reuse it with the same environment file when restarting or recovering the same deployment. A different project name creates different volumes. In a new shell for an existing project, set the original name and recreate the function below.

```powershell
$Project = 'aura-local-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$Context = 'desktop-linux'
$EnvFile = '.env.compose'
$ComposeArgs = @('--context', $Context, 'compose', '-p', $Project,
                 '-f', 'compose.app.yml', '--env-file', $EnvFile)

function Invoke-AuraCompose {
    docker @ComposeArgs @args
    if ($LASTEXITCODE -ne 0) { throw "AURA Compose failed (exit $LASTEXITCODE)" }
}

docker --context $Context version
if ($LASTEXITCODE -ne 0) { throw 'Docker Engine is not reachable' }
docker --context $Context compose version
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose is not available' }
Write-Host "AURA project: $Project"
```

On first setup, create the private environment file from the example. For an existing deployment, reuse its file and skip this block.

```powershell
if (Test-Path -LiteralPath $EnvFile) { throw 'Reuse the existing environment file; setup will not overwrite it' }
$random = [Security.Cryptography.RandomNumberGenerator]::Create()
try {
    $secret = New-Object byte[] 32
    $random.GetBytes($secret)
    $password = [BitConverter]::ToString($secret).Replace('-', '').ToLowerInvariant()
    $lines = Get-Content -LiteralPath '.env.compose.example' |
        ForEach-Object { $_ -replace '^AURA_APP_POSTGRES_PASSWORD=$', "AURA_APP_POSTGRES_PASSWORD=$password" }
    $file = [IO.File]::Open((Join-Path (Get-Location).Path $EnvFile), [IO.FileMode]::CreateNew)
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes(($lines -join [Environment]::NewLine) + [Environment]::NewLine)
        $file.Write($bytes, 0, $bytes.Length)
    } finally {
        $file.Dispose()
    }
} finally {
    $random.Dispose()
    Remove-Variable secret, password, lines, bytes -ErrorAction SilentlyContinue
}
```

Validate after creating or editing the file:

```powershell
Invoke-AuraCompose config --quiet
Invoke-AuraCompose config --services
```

Expect `frontend`, `api`, `init`, `postgres`, and `qdrant`. Start from a shell without conflicting `AURA_APP_*` variables or `COMPOSE_PROFILES`. Shell values take priority over the file. Keep the ignored environment file private. Use `config --quiet` to validate without printing its resolved secrets.

### Environment reference

Edit [the Compose environment example](../.env.compose.example) values in your local `.env.compose`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `AURA_APP_POSTGRES_DB` | `aura` | Database name. |
| `AURA_APP_POSTGRES_USER` | `aura` | PostgreSQL role for this local stack. |
| `AURA_APP_POSTGRES_PASSWORD` | Required | Unique local password for PostgreSQL and libpq. |
| `AURA_APP_FRONTEND_PORT` | `8080` | Unused host TCP port, 1–65535. The bind remains on `127.0.0.1`. |
| `AURA_APP_OLLAMA_BASE_URL` | `http://host.docker.internal:11434` | Ollama URL as seen from the API container. |
| `AURA_APP_OLLAMA_MODEL` | `qwen2.5:3b` | Installed generation-model tag. This tag was used in full-stack verification. |
| `AURA_APP_ENVIRONMENT` | `development` | Supported mode for this guide and local workspace bootstrap. |
| `AURA_APP_DEVELOPMENT_USER_EMAIL` | `developer@aura.local` | Local bootstrap email. |
| `AURA_APP_DEVELOPMENT_USER_NAME` | `AURA Developer` | Local bootstrap display name. |
| `AURA_APP_DEVELOPMENT_WORKSPACE_NAME` | `AURA Development Workspace` | Local bootstrap workspace name. |

The Compose file sets the API and initializer database endpoint to `postgresql+psycopg://postgres:5432` and supplies credentials via `PGDATABASE`, `PGUSER`, and `PGPASSWORD`. The password needs no URL escaping. Changing environment values leaves the existing PostgreSQL roles and database intact. Compose also sets `QDRANT_URL=http://qdrant:6333`, `MODEL_ASSETS_DIR=/home/aura/model-assets`, `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`. The API sets `MANAGED_STARTUP=1` and points `TIKTOKEN_CACHE_DIR` at the verified tokenizer directory. The frontend build fixes `VITE_API_BASE_URL=/api/v1`.

## Build and prepare

```powershell
Invoke-AuraCompose --profile model-prep build api init frontend model-prep
```

The [backend Dockerfile](../backend/Dockerfile) pins Python **3.12.16** and installs hash-locked Linux CPU wheels. It copies model manifests and migrations. The [frontend Dockerfile](../frontend/Dockerfile) pins Node **24.22.3** and unprivileged NGINX **1.30.8**, using the npm lock for its build. All base images are digest-pinned in those files. Compose uses these pinned data images:

| Service | Reference |
| --- | --- |
| PostgreSQL | `postgres:16.16-bookworm@sha256:cd0e9518bda5f2ea667ff84d22795d089720c883f288e215d97ce57437e8ef37` |
| Qdrant | `qdrant/qdrant:v1.20.0@sha256:9bfc89f9914fc14876a88c05270685921a55b8877b254a98bcc1cc2f0a424cd2` |

The approved bundle contains **185,064,797 bytes (176.49 MiB)** across 17 asset files. It contains the following pinned inputs:

| Input | Pin |
| --- | --- |
| `sentence-transformers/all-MiniLM-L6-v2` | `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` |
| `cross-encoder/ms-marco-MiniLM-L-6-v2` | `233902d25c440f23af6f7d6e94d2946bac0bee0a` |
| tiktoken 0.14.0 `cl100k_base` | SHA-256 `223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7` |

If you have a verified bundle, enter the parent of `verified-v1` when prompted. The bind is read-only and the source survives import:

```powershell
$Source = (Resolve-Path -LiteralPath (Read-Host 'Verified bundle root') -ErrorAction Stop).ProviderPath
Invoke-AuraCompose --profile model-prep run --rm --no-deps --volume "${Source}:/approved:ro" model-prep --source /approved
```

For a fresh install without those assets, the documented alternative explicitly fetches the pinned retrieval assets. Run this in place of the import:

```powershell
Invoke-AuraCompose --profile model-prep run --rm --no-deps model-prep --download
```

Verify the project volume before startup. Reuse this check on subsequent runs:

```powershell
Invoke-AuraCompose --profile model-prep run --rm --no-deps model-prep --verify
```

Preparation validates the layout and checksums before publishing via a same-volume rename. An invalid published bundle is left intact. Inference uses verified local files with remote code and model downloads disabled. Model weights and the tokenizer vocabulary are stored in the project volume. See [bundle layout, recovery, and network-disabled model probes](model-assets.md).

## Connect host Ollama

Start the installed Ollama application under its loopback configuration. If the model is missing on a fresh install and you intend to enable generation, provision `qwen2.5:3b` separately with `ollama pull qwen2.5:3b`. Existing installations can reuse the installed model. For a host-only check:

```powershell
Invoke-RestMethod 'http://127.0.0.1:11434/api/version' -TimeoutSec 5
(Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 5).models |
    Select-Object -ExpandProperty name
```

Docker Desktop provides `host.docker.internal`. Host success alone cannot establish container reachability. The API readiness check below confirms that the container can reach the configured endpoint and see the configured model. The containerized Ollama profile is deferred. Other engines or operating systems require separate host-bridge validation. Keep Ollama's loopback bind and diagnose routing, Desktop, proxies and firewalls before considering any network change. [Docker Desktop host networking](https://docs.docker.com/desktop/features/networking/networking-how-tos/)

## Start and verify

Leave the preparation profile disabled for regular startup. In the same shell with the project configured:

```powershell
Invoke-AuraCompose up -d --build --wait --wait-timeout 180
Invoke-AuraCompose ps -a
Invoke-AuraCompose logs --tail 40 init
```

PostgreSQL reports TCP readiness and Qdrant serves `/readyz`. Then `init` verifies assets and authenticates via libpq, with up to eight three-second connection attempts and one-second pauses between failed attempts. It uses a PostgreSQL transaction advisory lock. It checks existing Qdrant metadata before Alembic upgrades the database to the packaged head, currently `625afa44aa81`. The initializer creates the Qdrant collection when absent. `aura_document_chunks` uses one unnamed **384-dimensional cosine** vector and indexes `workspace_id` (integer), `retrievable` (boolean), and `document_id` (integer). Missing indexes are created. Incompatible state fails initialization and is preserved. PostgreSQL commits after Qdrant initialization succeeds. Qdrant writes that completed earlier can survive PostgreSQL rollback. Repeating init after correcting a fault checks both stores and preserves compatible data.

The API starts after init exits 0. NGINX starts after the API becomes healthy. NGINX serves the SPA, forwards `/api/v1` to `api:8000`, and keeps serving during later dependency interruptions. The first application use can bootstrap the development workspace. Readiness performs no bootstrap.

Set `$BaseUrl` to the configured loopback port. Run these checks through the same reverse proxy the browser uses:

```powershell
$BaseUrl = 'http://127.0.0.1:8080'
Invoke-WebRequest -UseBasicParsing "$BaseUrl/" -TimeoutSec 10 | Select-Object StatusCode
Invoke-RestMethod "$BaseUrl/healthz" -TimeoutSec 10
Invoke-RestMethod "$BaseUrl/api/v1/health" -TimeoutSec 10
Invoke-RestMethod "$BaseUrl/api/v1/ready" -TimeoutSec 10 | ConvertTo-Json -Depth 4
```

| Endpoint | Interpretation |
| --- | --- |
| `GET /healthz` | NGINX responds with `ok`. |
| `GET /api/v1/health` | API liveness. HTTP 200 with `status: ok` while the API responds. |
| `GET /api/v1/ready` | HTTP 200 for working core dependencies and verified startup model assets, otherwise 503. Check `dependencies` and `capabilities` in the JSON body. |

`capabilities.documents_and_retrieval` represents core readiness. `capabilities.generation` also requires the configured tag in Ollama's `/api/tags`. An unavailable Ollama can coexist with readiness HTTP 200. Model presence alone cannot verify successful inference. To exercise it, open the frontend, upload and process a **text-based** synthetic PDF in Documents, then use Knowledge Search and ask a question with a known answer. Match the cited source to the uploaded document. [Reproduce the full integration checks](checkpoint-18.7.md#reproduce)

Readiness checks are read-only and run concurrently. Overlapping requests share a batch per worker with a four-second response budget. A timed-out operation holds its slot until cancellation or cleanup completes. PostgreSQL uses one unpooled read-only autocommit connection per worker, plus its driver's cancellation exchange when needed. Event-loop scheduling and driver cooperation affect response timing and cleanup. Startup verifies model assets; frequent readiness checks reuse the startup result. [Readiness contract and fault tests](compose-app.md#liveness-and-readiness)

## Persistence, shutdown, and recovery

Each named volume is scoped to the Compose project as `${Project}_<volume>`.

| Volume | Mount and contents |
| --- | --- |
| `postgres_data` | PostgreSQL `/var/lib/postgresql/data`, with `PGDATA` ending in `/pgdata`. Documents, chunks, conversations, research and schema state. |
| `qdrant_data` | Qdrant `/qdrant/storage`. Collection, vectors and payloads. |
| `uploads` | API `/app/app/storage/uploads`. Original documents. |
| `model_assets` | `/home/aura/model-assets`. Writable in `model-prep`, read-only in `api` and `init`. |

```powershell
# Stop and retain the containers.
Invoke-AuraCompose stop

# Or remove the regular stack's containers and networks while retaining its volumes.
Invoke-AuraCompose down

# Resume with the same project, environment settings and volumes.
Invoke-AuraCompose up -d --wait --wait-timeout 180
```

Treat `stop` and `down` as alternatives. If the project still has its dedicated preparation network, confirm the project name and use `Invoke-AuraCompose --profile model-prep down` to include that profile in teardown. Keep data volumes during normal shutdown. Use `up` after editing the environment so Compose can apply changed settings. Reuse the same project after correcting init errors. A dependency can recover in place without rerunning migrations. Compose health status alone performs no recovery action.

To restart only the API with its current configuration, run `Invoke-AuraCompose restart api` and repeat the readiness check. Container startup can temporarily interrupt requests. The API checks its model bundle on startup. Migrations stay in the initializer.

### Backup and restoration guidance

Checkpoint 18.7 verified persistence across restarts, API replacement, repeated init and model reuse. Backup creation and restoration were outside that verification. Treat the following as a recovery plan to rehearse on an isolated project.

1. Schedule a maintenance window. Stop the frontend and API, let active writes finish, and refrain from init, model preparation, and manual storage writes during capture. Keep the data services running for logical dump and snapshot operations. Record the commit, project, image pins, and backup checksums. Keep credentials separately in protected storage.
2. Capture PostgreSQL, Qdrant and uploads in the same quiet window so SQL chunk IDs, vector payloads and original files line up. Use a PostgreSQL 16 custom-format logical backup and a Qdrant collection snapshot from the pinned version. Copy the snapshot out of its container before removing the container. Archive uploads with ownership and modes. Save the verified retrieval bundle or keep a known-good source for explicit reprovisioning. Keep the Ollama model under the host's own backup policy. [PostgreSQL logical backups](https://www.postgresql.org/docs/16/app-pgdump.html) · [Qdrant snapshots](https://qdrant.tech/documentation/snapshots/) · [Docker volume backup and restore](https://docs.docker.com/engine/storage/volumes/#back-up-restore-or-migrate-data-volumes)
3. Restore into a fresh, isolated project on a different loopback port. Start only `postgres` and `qdrant` first. Recreate the required PostgreSQL role through the target environment and restore into an empty database. Restore Qdrant into the fresh service before init can create the target collection. Restore uploads into the new project volume with permissions suitable for UID/GID `10001:10001`. Use matching image versions for the rehearsal and verify the models explicitly. Then run normal startup and check the schema revision, collection metadata, upload checksums, point and chunk IDs, retrieval and cited answers before accepting the recovery. Keep the source project intact during validation.

## Troubleshoot

```powershell
Invoke-AuraCompose ps -a
Invoke-AuraCompose logs --tail 100 init api postgres qdrant frontend
curl.exe --max-time 10 --include "$BaseUrl/api/v1/ready"
```

| Symptom | Check and recover |
| --- | --- |
| Docker or context unavailable | Start Docker Desktop in Linux container mode and rerun the Docker version check. Use the selected context consistently. |
| Port allocation fails | Choose an unused `AURA_APP_FRONTEND_PORT`, rerun `up`, and update the browser URL. |
| `init` reports invalid or missing assets | Use explicit bundle verification and confirm the project name. Use a known-good source and follow the [model guide](model-assets.md#explicit-preparation) for interrupted or corrupt preparations. Restart the API after repairing its bundle. |
| PostgreSQL healthy but init fails | Check the init log and reconcile credentials with the existing database. The listener check alone cannot establish authentication. Resolve a migration or advisory-lock failure before retrying. |
| Qdrant is incompatible | Inspect the existing collection and indexes before deciding how to recover. Keep the original volume and resolve the mismatch before retrying init. |
| Readiness 503 with liveness 200 | Inspect the readiness response body and dependency logs. Recover the failing service and repeat the probe. Failed application requests need caller retry. |
| Core ready but generation unavailable | Compare host version/tags with readiness's `ollama` status. Check the container-facing URL, exact installed tag, and host reachability. |
| Upload refused or stays unsearchable | Try a small text-based PDF. The proxy caps the request body at 25 MiB. Check processing status and logs. An image-only file can reach `needs_ocr` without indexed text. Duplicate content in the workspace returns 409. |

## Verified behavior and capacity observations

Checkpoint 18.7 used actual headless Chrome, two synthetic text PDFs, eight SQL chunks, and seven Qdrant points. Real embedding and reranking, hybrid retrieval, live Ollama generation, multi-document citations, unsupported-question handling with no citations, conversation persistence, backend research, and container restart and replacement passed. The research graph used local retrieval and model calls even when its generated plan suggested external contact.

The Windows host had 16 logical processors, 15.63 GiB physical RAM and 20.03 GiB free on C:. Docker reported 16 CPUs and 7.57 GiB allocated memory. The API and frontend images occupied 2,319,258,150 and 90,454,893 bytes respectively. The five fixture uploads used 208,089 bytes. PostgreSQL measured 8,461,335 database bytes and 4,825 bytes of fixture rows excluding indexes and allocation overhead. Qdrant reported 655,645,232 apparent bytes with 2,035,712 allocated bytes.

| Container | First idle sample | Sampled maximum memory | Sampled maximum CPU |
| --- | ---: | ---: | ---: |
| API | 458.9 MiB | 605.8 MiB | 75.03% |
| Frontend | 14.32 MiB | 15.89 MiB | 0.47% |
| PostgreSQL | 65.78 MiB | 70.54 MiB | 10.96% |
| Qdrant | 91.43 MiB | 104.4 MiB | 5.22% |

Ten Docker samples targeted three-second intervals over about 26 seconds. Each maximum is independent. Separate 80 ms cgroup sampling measured 923.71 to 957.70 MiB during a 0.525-second processing request, including cache and probe overhead. CPU usage increased by 794,729 microseconds across 0.483 seconds of that capture. A separate API-container process measured 500.50 MiB RSS after imports, 530.27 MiB after embedding model construction, and 635.98 MiB after reranking.

The first measured grounded answer took 9.125 seconds end to end, the resident repeat 1.641 seconds, the two-source answer 2.391 seconds, and the unsupported answer 0.672 seconds. Conversation turns took 1.500 and 2.078 seconds, and research took 5.312 seconds. Five host samples targeting 750 ms put Ollama plus its runner at about 727 MiB combined working set. Ollama reported 2,163,568,803 bytes of model size and VRAM. Docker memory, process working set and reported VRAM use separate accounting. Host generation used GPU offload. The observations establish neither a minimum hardware requirement nor a simultaneous stack peak or a general answer-accuracy rate. [Measurement method and test cases](checkpoint-18.7.md#resource-observations)

## Security and product limits

- Local-first workspace bootstrap has no authenticated public multi-tenant boundary. Keep the frontend, Ollama and data services private. The `web` network may allow API egress. Users with Docker inspection access can see container environment values.
- The API and init run as UID/GID `10001:10001`, and the frontend as `101:101`. The stack uses no privileged containers, host networking or Docker socket mounts.
- No public document deletion endpoint or completed-report retrieval, archival or export exists. Research, Reports and Analytics are frontend placeholders. Dashboard metrics are partial.
- **F01** was remediated in Checkpoint 18.2. The Linux CPU dependency lock is validated before atomic publication.
- **S01** dependency drift is addressed for the Linux backend image. Windows development and existing CI still use range-based dependency installation.
- **S02** remains open for Core CI's ephemeral Qdrant port publication without explicit loopback binding. The application Compose Qdrant has no published port.
- **S03** npm/esbuild lifecycle-script policy is deferred to the Milestone 20 security audit.
- **I01** NGINX normalized URI routing remains informational in the local-first scope. Revisit it before adopting a public authorization boundary.

## Milestone 18 acceptance matrix

| Checkpoint | Verdict | Accepted evidence and remaining scope |
| --- | --- | --- |
| 18.1 Architecture inspection | PASS WITH LIMITATIONS | Reviewed Dockerization boundaries and selected separate backend/frontend images and local Compose. Runtime verification followed in later checkpoints. |
| 18.2 Backend image and dependency reproducibility | PASS WITH LIMITATIONS | Digest pin, validated atomic hash-lock publication and non-root Docker smoke tests. Host and CI dependency drift remains. [Backend evidence](../backend/DOCKER.md) |
| 18.3 Frontend image and reverse proxy | PASS WITH LIMITATIONS | Non-root image, production build, SPA and reverse proxy smoke tests. S03 and I01 retained. [Frontend evidence](../frontend/DOCKER.md) |
| 18.4 Application Compose isolation | PASS WITH LIMITATIONS | Validated isolated topology, image pins, and fresh-volume upload ownership. [Compose evidence](compose-app.md#owner-verified-host-results) |
| 18.5 Verified offline assets and Ollama configuration | PASS WITH LIMITATIONS | Verified imports, fail-closed loading and real offline retrieval inference. The Ollama connectivity gap at this checkpoint was resolved in 18.6. [Asset evidence](model-assets.md#checkpoint-185-verification-on-windows) |
| 18.6 Startup, readiness and recovery | PASS | Live dependency faults and recovery, bounded probe remediation (5.281 s before and 4.016 s after in the simulated slow-cancellation reproduction), and clean shutdown. [Startup evidence](compose-app.md#checkpoint-186-runtime-verification) |
| 18.7 Full-stack verification | PASS WITH LIMITATIONS | Real browser, retrieval, generation, citations and persisted workflow evidence. Product and measurement limitations above remain. [Integration evidence](checkpoint-18.7.md) |
| 18.8 Docker documentation and final verification | PASS WITH LIMITATIONS | The owner accepted the guide and its verification against the checkout, archived evidence, and synthetic Compose configuration. Fresh runtime and backup restoration were outside this pass. Milestone closure requires publication and applicable hosted CI. |

The latest hosted Core CI passed **924 Core tests** (2 skipped, 11 deselected), **10 integration tests** (1 skipped, 926 deselected), and the frontend production build. [Checkpoint 18.7 hosted Core CI](https://github.com/AbinandBArjun/AURA/actions/runs/46623181466)

Retained Checkpoint 18.6 hosted portable quality evidence passed all **20** blocking comparisons with zero metric deltas, failures or warnings. All **180** ranking orders were unchanged and **144** cases had score-only differences. [Checkpoint 18.6 hosted portable quality](https://github.com/AbinandBArjun/AURA/actions/runs/46615494679)

### Checkpoint 18.8 validation scope

The documentation pass inspected the 22 archived integration files, including the synthetic fixtures, scripts, workload observations, and matching 20-entry Docker inventories. It checked PowerShell syntax, exercised private environment-file generation and overwrite protection in a temporary directory, and validated the Compose configuration with synthetic credentials, with and without the preparation profile.

The live Windows engine pipe was unavailable during this pass. Bounded host requests to Ollama's version and tags endpoints did not connect and no listener was observed. This pass left both installations untouched. The live build, import, startup, browser and shutdown evidence comes from the preceding checkpoints. Fresh software installation and clone, model downloads, a new deployment, and backup and restoration were unexecuted during this documentation pass. No full integration or benchmark rerun was needed for the documentation changes.
