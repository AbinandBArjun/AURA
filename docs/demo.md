# Demonstrate AURA locally

Use a private, disposable Compose project on a Windows workstation with Docker Desktop in Linux mode, Chrome, Python 3 for fixture generation, and local Ollama with `qwen2.5:3b`. Keep at least 10 GiB free as a disk safeguard throughout the rehearsal. Use only synthetic files and keep the frontend on loopback.

## Start the demo

Follow [Docker setup](docker.md#install-and-configure) to choose a new random project name, a private project-specific environment file and an unused loopback port. Save the name and environment path for restart. Confirm the name differs from any development or restore project. Follow [build and prepare](docker.md#build-and-prepare) to build the application images and import and verify the approved offline bundle. Confirm that [host Ollama](docker.md#connect-host-ollama) is available. Use the project-scoped `Invoke-AuraCompose` function from the Docker guide. Set `$BaseUrl` to `http://127.0.0.1:<configured-port>` before running the probes.

```powershell
Invoke-AuraCompose config --quiet
Invoke-AuraCompose up -d --no-build --wait --wait-timeout 180
Invoke-AuraCompose ps -a
Invoke-AuraCompose logs --tail 40 init
Invoke-RestMethod "$BaseUrl/healthz" -TimeoutSec 10
Invoke-RestMethod "$BaseUrl/api/v1/health" -TimeoutSec 10
Invoke-RestMethod "$BaseUrl/api/v1/ready" -TimeoutSec 10 | ConvertTo-Json -Depth 4
```

Require a successful `init` exit, API liveness and core readiness. Check `capabilities.generation` before presenting a live answer. That flag verifies Ollama reachability and the configured model tag. If an answer still returns 503, preserve the failing response, check readiness and logs, and retry only after the service is healthy. The readiness check can run before opening the fresh Documents page because it creates no user or workspace.

## Create the synthetic fixtures

Run this from PowerShell with Python 3 available through `py`. The script creates two text PDFs in a new temporary folder, with reproducible content and no external dependencies. If your Python command is `python`, replace `py -3` with `python`.

```powershell
$FixtureDir = Join-Path ([IO.Path]::GetTempPath()) ('aura-demo-pdfs-' + [guid]::NewGuid().ToString('N'))
@'
from pathlib import Path
import sys

root = Path(sys.argv[1])
root.mkdir()

def make_pdf(name, rows):
    stream = bytearray()
    y = 740
    for size, line in rows:
        if line:
            assert not any(c in line for c in '()\\')
            stream.extend(f'BT /F1 {size} Tf 55 {y} Td ({line}) Tj ET\n'.encode('ascii'))
        y -= 24
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] '
        b'/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        f'<< /Length {len(stream)} >>\nstream\n'.encode() + stream + b'endstream',
    ]
    pdf = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f'{number} 0 obj\n'.encode() + obj + b'\nendobj\n')
    xref = len(pdf)
    pdf.extend(f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode())
    for offset in offsets:
        pdf.extend(f'{offset:010} 00000 n \n'.encode())
    pdf.extend(f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    (root / name).write_bytes(pdf)

make_pdf('aurora-access.pdf', [
    (19, 'Aurora Field Station Access Guide'), (0, ''),
    (15, '1. Introduction'), (11, 'Entry authorization record AF-194-ACCESS.'), (0, ''),
    (15, '2. Results'), (11, 'The access badge color at Aurora Field Station is violet.'), (0, ''),
    (15, 'References'), (11, 'REF-194 is a test-only label for a retired weather sensor.'),
])
make_pdf('aurora-delivery.pdf', [
    (19, 'Aurora Field Station Delivery Ledger'), (0, ''),
    (15, '1. Introduction'), (11, 'Supply dispatch record AF-194-DELIVERY.'), (0, ''),
    (15, '2. Results'), (11, 'The supply delivery day at Aurora Field Station is Tuesday.'),
])
'@ | py -3 - $FixtureDir
if ($LASTEXITCODE -ne 0) { throw 'Could not generate the demonstration PDFs' }
Get-ChildItem -LiteralPath $FixtureDir -File
```

## Show ingestion, search and saved answers

1. Open the loopback frontend in Chrome. Go to **Documents** and check the empty workspace before uploading. Upload each PDF separately, choose **Process**, and wait for both rows to show **Indexed**. The table shows filename, size, upload date and status. To show an expected error, upload the same PDF again and dismiss the duplicate warning.
2. In **Search**, search for `access badge color Aurora Field Station`. Inspect the violet passage, source file and page 1. Use **Generate Answer** for the multi-document or unsupported example below.
3. In **Conversations**, create a conversation and send the direct question followed by the follow-up. Open the saved conversation again after navigation or restart. Check message order and the cited source for each assistant response.
4. For each supported answer, match its inline citation marker to the displayed source, filename and PDF passage. Page numbers should refer to page 1 of the appropriate PDF. When verifying at API level, match `document_id` and `chunk_id` to the persisted source and check `page_start` and `page_end`. Keep unexpected model outputs as evidence and explain them during the demo.

| Question | Expected evidence |
| --- | --- |
| What is the access badge color at Aurora Field Station? | Violet. Access Guide, page 1, Results. |
| What is the access badge color and the supply delivery day at Aurora Field Station? | Violet and Tuesday, supported by both PDFs. |
| And what day are supplies delivered there? | Tuesday. Delivery Ledger, page 1, Results. Ask after the badge question in the same conversation. |
| What is the annual operating budget of Aurora Field Station? | The PDFs contain no budget. Expect an insufficient-evidence response without citations. |

The expected facts come from the fixtures. Generated wording, latency and evidence selection can vary. A small set of examples establishes no general answer-accuracy guarantee.

## Demonstrate backend research

Use the existing workspace after the browser flow. The implemented research workflow is an API, while the Research page is a placeholder.

```powershell
$workspace = Invoke-RestMethod "$BaseUrl/api/v1/workspaces/current" -TimeoutSec 10
$body = @{ workspace_id = $workspace.id; question = 'What is the access badge color and the supply delivery day at Aurora Field Station?' } | ConvertTo-Json
$report = Invoke-RestMethod "$BaseUrl/api/v1/research/run" -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 180
$report | Select-Object research_run_id, status, findings, sources
```

Check `completed`, the violet and Tuesday findings, and the cited PDFs. The graph runs local retrieval and model calls. A generated suggestion to contact an external party is text only. The database persists the run and findings summary. There is no completed-report retrieval, archival or export API.

## Diagnose and stop

- Inspect project status and sanitized logs with `Invoke-AuraCompose ps -a` and `Invoke-AuraCompose logs --tail 40 init api postgres qdrant frontend`. Avoid printing resolved Compose environment configuration. Use `docker stats --no-stream` with the verified project container IDs for a resource sample.
- For liveness with readiness HTTP 503, inspect the readiness dependency fields and the named service logs. Recover the affected service and recheck. If core remains ready while generation is unavailable, check the host model tag and configured host bridge from [the Docker guide](docker.md#connect-host-ollama). Do not interrupt the host Ollama process to demonstrate this distinction.
- If an upload fails, confirm that it is a small text PDF and check the displayed processing or duplicate error. If a source is missing, check that both files are indexed and that the relevant passage appears in Search. If the host runs low on disk, stop the rehearsal and retain its evidence.
- Use `Invoke-AuraCompose stop` for normal shutdown and the same project and environment with `Invoke-AuraCompose up -d --wait --wait-timeout 180` to resume. Preserve volumes when checking persistence. Only remove volumes during explicit cleanup of a confirmed disposable project. See [persistence and recovery](docker.md#persistence-shutdown-and-recovery).
- Keep fault injection separate from a normal demonstration. In an owned test project, a Qdrant stop tests dependency readiness, and an API-only unavailable Ollama URL tests generation failure. Return to the valid settings afterward. See the [operational evidence](checkpoint-19.4.md).

## Five-to-eight-minute presentation outline

Start with the practical problem of finding a fact across multiple PDFs and tracing an answer back to its page. The time boxes below are a presentation plan.

| Time | Show |
| --- | --- |
| 0:00–1:00 | Explain the research problem and the local Compose architecture. Point out PostgreSQL, Qdrant, Ollama and the loopback frontend. |
| 1:00–2:30 | Upload and index the two fixture PDFs. Explain chunks and embeddings while the status changes. |
| 2:30–4:00 | Search for violet, explain hybrid retrieval and cross-encoder reranking, and inspect a page citation from the combined answer. |
| 4:00–5:30 | Ask the follow-up and reopen the saved conversation. Show the insufficient-evidence behavior if time allows. |
| 5:30–7:30 | Run backend research and show the cited findings. Summarize [verified installation](checkpoint-19.2.md) and [quiesced recovery](checkpoint-19.3.md), keeping those separate from the live demonstration. |

Documents, Search and Conversations implement the shown browser workflows. Research, Reports and Analytics are placeholders, and Dashboard metrics are partial. Public document deletion and report retrieval, archival and export are unavailable. The deployment has no verified public multi-tenant boundary. The [deployment backlog](deployment-readiness.md#risks-backlog-and-acceptance-gates) tracks these gaps.
