# AURA frontend image

The image targets Linux amd64. It builds with the official Node.js 24.22.3
Debian Bookworm slim image and serves the resulting Vite assets with NGINX
Unprivileged 1.30.8 Alpine. Dockerfile pins select these amd64 manifests:

| Image | Parent manifest index | Linux amd64 manifest |
| --- | --- | --- |
| [Node 24.22.3 Bookworm slim](https://hub.docker.com/v2/repositories/library/node/tags/24.22.3-bookworm-slim) | `sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530` | `sha256:e0e989b967dacc279681ed81774b2ce9eeebbb0efb8e0c427573235bebf1eda1` |
| [NGINX Unprivileged 1.30.8 Alpine](https://hub.docker.com/v2/repositories/nginx/nginx-unprivileged/tags/1.30.8-alpine) | `sha256:00dd7b9d89a7683b2681184cbaa9535aa98d93d3a138ddd9ad323a16f000e35c` | `sha256:f6f29b441b4413a6e053eb91757f5ed58667c082771b5064d30b9d2c35fd7b35` |

The build context allows the current source types and bundled public logo.
Update the allowlist when adding a new build input. Keep credentials out of
source files themselves. The build uses the npm lock's package integrity
metadata and does not import the host's `.npmrc` or `.env` files.
The owner build warned that npm's lifecycle-script policy did not cover
esbuild 0.25.12's postinstall. Review that specific script and its platform
binary dependency before adopting an explicit policy. A pinned build is
not a vulnerability scan.

NGINX runs as UID/GID 101 on port 8080, using the image's entrypoint and
foreground command, SIGQUIT stop signal, and PID and temporary paths under
`/tmp`. `GET /healthz` is static frontend liveness. Deep SPA routes
serve revalidating HTML. Vite's fingerprinted JS/CSS under `/assets/`
receive a one-year immutable policy. Missing static files return 404.
`X-Content-Type-Options: nosniff` asks browsers to honor the configured MIME
types.

The bundled browser API base is `/api/v1`. On a user-defined Docker
network shared with the future Compose service `api`, NGINX resolves
`api:8000` through Docker's embedded DNS at `127.0.0.11`. It refreshes
DNS on a five-second validity interval and can serve the UI before the API
exists. NGINX selects the API location using the normalized path. Requests
that stay within `/api/v1` or its descendants are proxied with the original
path, query, method and body, and backend errors pass through. NGINX
forwards the incoming Host so the published loopback port is retained for
backend redirects. An unavailable backend yields a
gateway error. The static cache policy does not apply to API responses.
Use a loopback frontend binding for local use. This image does not add
authentication or TLS for public exposure.

The API body limit is 25 MiB, leaving room for multipart framing around the
backend's authoritative 20 MiB PDF limit. Connect, upstream send and upstream
read timeouts are 5, 60 and 600 seconds. These are inactivity intervals, with
the longer read interval accommodating document processing and multiple calls
to the 120-second Ollama client. Inference timing and service readiness need
full-stack verification.

## Isolated Windows host smoke test

Run in PowerShell from the repository root with Docker Desktop's Linux engine,
Python 3 and the verified backend smoke image available locally. Check the
reported disk and memory before continuing. The procedure uses that image for
a standard-library HTTP fixture in a new container, without starting the
AURA backend, connecting to application services, or mounting volumes. Only
the frontend port is published, on an ephemeral loopback binding.

```powershell
function Invoke-SmokeDocker {
    $PSNativeCommandUseErrorActionPreference = $false
    & docker --context desktop-linux @args
    if ($LASTEXITCODE -ne 0) { throw "Docker command failed: $($args[0]) (exit $LASTEXITCODE)" }
}

function Get-SmokeInventory {
    $Containers = @(Invoke-SmokeDocker container ls --all --no-trunc --format '{{.ID}} {{.Names}} {{.State}}')
    $Networks = @(Invoke-SmokeDocker network ls --no-trunc --format '{{.ID}} {{.Name}}')
    if (-not $Networks) { throw 'Docker network inventory was empty' }
    $Volumes = @(Invoke-SmokeDocker volume ls --format '{{.Name}} {{.Driver}}')
    'Containers'; $Containers | Sort-Object
    'Networks'; $Networks | Sort-Object
    'Volumes'; $Volumes | Sort-Object
}

Invoke-SmokeDocker info --format '{{.OSType}} {{.Architecture}} {{.NCPU}} {{.MemTotal}}'
Get-PSDrive C | Select-Object Name, Free
$Backend = 'aura-backend-smoke:3fe77a995400'
$BackendId = Invoke-SmokeDocker image inspect $Backend --format '{{.Id}}'
if ($BackendId -cne 'sha256:2712bf7fb429e6736155d3960d8e6faa506415b520f6f68e19ed23795ed2208d') {
    throw 'The verified fixture base image is required locally'
}

$Id = [guid]::NewGuid().ToString('N')
$Name = "aura-frontend-smoke-$Id"
$Image = "aura-frontend-smoke:$Id"
if (Invoke-SmokeDocker image ls --quiet --filter "reference=$Image") {
    throw 'Generated smoke image tag is already in use'
}
$Before = @(Get-SmokeInventory)

$Network = $Frontend = $Api = $Replacement = $null
$OperationError = $null
$CleanupFailures = @()
try {
    Invoke-SmokeDocker buildx build --check --platform linux/amd64 frontend
    Invoke-SmokeDocker buildx build --load --platform linux/amd64 --tag $Image frontend
    $FrontendId = Invoke-SmokeDocker image inspect $Image --format '{{.Id}}'
    if ($FrontendId -notmatch '^sha256:[0-9a-f]{64}$') { throw 'Invalid frontend image ID' }
    Invoke-SmokeDocker image inspect $FrontendId --format '{{.Id}} {{.Size}} {{.Config.User}} {{json .Config.Cmd}}'
    $Network = Invoke-SmokeDocker network create --driver bridge $Name
    $Frontend = Invoke-SmokeDocker create --name "$Name-web" --network $Network -p '127.0.0.1::8080' $FrontendId
    $RunningImageId = Invoke-SmokeDocker container inspect $Frontend --format '{{.Image}}'
    if ($RunningImageId -cne $FrontendId) { throw 'Frontend container image identity mismatch' }
    Invoke-SmokeDocker start $Frontend
    $Address = Invoke-SmokeDocker port $Frontend 8080/tcp
    if ($Address -notmatch '^127\.0\.0\.1:\d+$') { throw 'Expected an ephemeral loopback binding' }
    $Url = "http://$Address"

    $Uid = Invoke-SmokeDocker exec $Frontend id -u
    $Gid = Invoke-SmokeDocker exec $Frontend id -g
    if ($Uid -ne '101' -or $Gid -ne '101') { throw 'Unexpected NGINX runtime identity' }
    Invoke-SmokeDocker exec $Frontend nginx -t
    Invoke-SmokeDocker exec $Frontend sh -ec 'test -w /tmp && test -r /etc/nginx/conf.d/default.conf && test -r /usr/share/nginx/aura/index.html && test ! -d /app && ! command -v node && ! command -v npm'

    @'
import sys, time, urllib.error, urllib.request
base = sys.argv[1]
for attempt in range(25):
    try:
        with urllib.request.urlopen(base + "/healthz", timeout=2) as reply:
            assert reply.read() == b"ok\n"
        break
    except OSError:
        time.sleep(1)
else:
    raise RuntimeError("NGINX did not become live")
try:
    urllib.request.urlopen(base + "/api/v1/health", timeout=5)
except urllib.error.HTTPError as reply:
    assert reply.code == 502
else:
    raise RuntimeError("Expected gateway error without a backend")
'@ | python - $Url
    if ($LASTEXITCODE -ne 0) { throw 'Frontend startup check failed' }

    $Api = Invoke-SmokeDocker create --name "$Name-api" --network $Network --network-alias api $BackendId sh -c 'while [ ! -f /tmp/aura-fixture.ready ]; do sleep 1; done; exec python /tmp/aura-fixture.py'
    Invoke-SmokeDocker start $Api
    @'
import base64, json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Fixture(BaseHTTPRequestHandler):
    def mirror(self):
        size = int(self.headers.get("Content-Length", "0"))
        limit = 25 * 1024 * 1024 if self.path == "/api/v1/size" else 64 * 1024
        if not 0 <= size <= limit:
            self.send_error(400, "Unexpected fixture input size")
            return
        data = self.rfile.read(size)
        if len(data) != size:
            self.send_error(400, "Incomplete fixture body")
            return
        payload = ({"received": len(data)} if self.path == "/api/v1/size" else
                   [self.command, self.path, self.headers.get("Content-Type"),
                    base64.b64encode(data).decode()])
        reply = json.dumps(payload).encode()
        self.send_response(422 if self.path == "/api/v1/error" else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    do_GET = do_POST = mirror

class Server(ThreadingHTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(20)
        return connection, address

Server(("0.0.0.0", 8000), Fixture).serve_forever()
'@ | docker --context desktop-linux exec -i $Api sh -ec 'cat >/tmp/aura-fixture.py && touch /tmp/aura-fixture.ready'
    if ($LASTEXITCODE -ne 0) { throw 'Could not install isolated API fixture' }

    @'
import base64, http.client, json, re, sys, time, urllib.error, urllib.request
base = sys.argv[1]

def request(path, data=None, content_type=None):
    headers = {"Content-Type": content_type} if content_type else {}
    try:
        reply = urllib.request.urlopen(urllib.request.Request(base + path, data, headers), timeout=5)
    except urllib.error.HTTPError as error:
        reply = error
    with reply:
        return reply.code, reply.headers, reply.read()

status, headers, index = request("/")
assert status == 200 and headers.get_content_type() == "text/html"
assert headers["Cache-Control"] == "no-cache" and headers["X-Content-Type-Options"] == "nosniff"
for path in ("/documents", "/conversations", "/search", "/research", "/reports", "/api/v10"):
    status, headers, body = request(path)
    assert status == 200 and body == index and headers["Cache-Control"] == "no-cache"
assets = re.findall(rb'(?:src|href)="(/assets/[^"]+)"', index)
assert len(assets) >= 2
for asset in assets:
    status, headers, _ = request(asset.decode())
    assert status == 200 and "immutable" in headers["Cache-Control"]
    assert headers.get_content_type() in {"application/javascript", "text/javascript", "text/css"}
for path in ("/missing.js", "/assets/missing.css", "/assets/missing-ABCDEFGH.js"):
    status, headers, body = request(path)
    assert status == 404 and body != index and "Cache-Control" not in headers
assert request("/aura.svg")[1].get_content_type() == "image/svg+xml"

for attempt in range(25):
    if request("/api/v1/health")[0] == 200:
        break
    time.sleep(1)
else:
    raise RuntimeError("NGINX did not resolve the fixture")
query = "/api/v1/health?q=a%2Fb&q=2"
for path in ("/api/v1", "/api/v1/", query):
    status, headers, body = request(path)
    assert status == 200 and json.loads(body)[:2] == ["GET", path]
    assert "Cache-Control" not in headers

multipart = (
    b'--aura\r\nContent-Disposition: form-data; name="file"; filename="sample.pdf"\r\n'
    b'Content-Type: application/pdf\r\n\r\n%PDF-fixture\r\n--aura--\r\n'
)
for path, data, mime in (
    ("/api/v1/search", b'{"query":"AURA"}', "application/json"),
    ("/api/v1/documents/upload", multipart, "multipart/form-data; boundary=aura"),
):
    status, headers, body = request(path, data, mime)
    assert status == 200 and json.loads(body) == ["POST", path, mime, base64.b64encode(data).decode()]
status, headers, body = request("/api/v1/error")
assert status == 422 and headers.get_content_type() == "application/json"
assert json.loads(body)[1] == "/api/v1/error"

# Expect: 100-continue keeps the over-limit request from sending a large body
# to a server that already rejected the Content-Length.
limit = 25 * 1024 * 1024
status, _, body = request("/api/v1/size", b"x" * limit, "application/octet-stream")
assert status == 200 and json.loads(body) == {"received": limit}, "25 MiB was not forwarded"
connection = http.client.HTTPConnection(base.removeprefix("http://"), timeout=15)
try:
    connection.request("POST", "/api/v1/size",
                       headers={"Content-Length": str(limit + 1), "Expect": "100-continue"})
    with connection.getresponse() as reply:
        assert reply.status == 413, "25 MiB plus one byte was not rejected"
finally:
    connection.close()
print("Static, SPA, DNS discovery, API forwarding and body-size checks passed")
'@ | python - $Url
    if ($LASTEXITCODE -ne 0) { throw 'HTTP smoke checks failed' }

    $IpFormat = '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'
    $FixtureIp = Invoke-SmokeDocker container inspect $Api --format $IpFormat
    $Replacement = Invoke-SmokeDocker create --name "$Name-replacement" --network $Network --network-alias api -e 'DATABASE_URL=sqlite://' -e 'HF_HUB_OFFLINE=1' -e 'TRANSFORMERS_OFFLINE=1' $BackendId
    Invoke-SmokeDocker start $Replacement
    $ReplacementIp = Invoke-SmokeDocker container inspect $Replacement --format $IpFormat
    if (-not $FixtureIp -or -not $ReplacementIp -or $FixtureIp -ceq $ReplacementIp) {
        throw 'Expected distinct fixture and replacement backend IPs'
    }
    Invoke-SmokeDocker container rm -f $Api
    $Api = $null

    @'
import json, sys, time, urllib.request

for attempt in range(25):
    try:
        with urllib.request.urlopen(sys.argv[1] + "/api/v1/health", timeout=3) as reply:
            response = json.load(reply)
            if reply.status == 200 and response == {"status": "ok", "service": "aura-api"}:
                print("NGINX recovered to the genuine AURA backend")
                break
    except (OSError, ValueError):
        pass
    time.sleep(1)
else:
    raise RuntimeError("Genuine backend health was not observed through NGINX")
'@ | python - $Url
    if ($LASTEXITCODE -ne 0) { throw 'Replacement AURA backend health check failed' }

    Invoke-SmokeDocker stop --timeout 15 $Frontend
    $State = Invoke-SmokeDocker container inspect --format '{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}}' $Frontend
    if ($State -cne 'exited 0 false') { throw "Unexpected NGINX shutdown state: $State" }
    & {
        # Preserve native stderr, including ordinary NGINX notices.
        $ErrorActionPreference = 'Continue'
        $PSNativeCommandUseErrorActionPreference = $false
        $Logs = @(docker --context desktop-linux logs $Frontend 2>&1)
        $Exit = $LASTEXITCODE
        if ($Exit -ne 0) { throw "Docker log capture failed (exit $Exit): $Logs" }
        if (($Logs -join "`n") -notmatch 'gracefully shutting down') { throw 'NGINX graceful shutdown log was missing' }
    }
    Invoke-SmokeDocker stop --timeout 15 $Replacement
    $State = Invoke-SmokeDocker container inspect --format '{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}}' $Replacement
    if ($State -cne 'exited 0 false') { throw "Unexpected AURA backend shutdown state: $State" }
} catch {
    $OperationError = $_
} finally {
    foreach ($Container in @($Frontend, $Api, $Replacement)) {
        if ($Container) {
            try { Invoke-SmokeDocker container rm -f $Container }
            catch { $CleanupFailures += $_.Exception.Message }
        }
    }
    if ($Network) {
        try { Invoke-SmokeDocker network rm $Network }
        catch { $CleanupFailures += $_.Exception.Message }
    }
    try {
        $After = @(Get-SmokeInventory)
        if (($Before -join "`n") -cne ($After -join "`n")) {
            $CleanupFailures += 'Docker inventories changed during the smoke test'
        }
    } catch {
        $CleanupFailures += $_.Exception.Message
    }
}
if ($OperationError) {
    if ($CleanupFailures) { Write-Warning -WarningAction Continue ($CleanupFailures -join ', ') }
    throw $OperationError
}
if ($CleanupFailures) { throw ($CleanupFailures -join ', ') }
'Container, network and volume inventories matched.'
```

## Owner-verified Docker results

Docker Desktop Linux Engine 29.9.2 built image
`aura-frontend-smoke:dd7e73603c13421e8ec61c792fd02296` on amd64. The inspected
ID was `sha256:69f68ba9b42ca23c8b450f8474b970a117a0676c58b58c7614bbb94db4ffb77c`
and size was 90,454,768 bytes. The non-root checks, static serving,
API transport, DNS discovery and shutdown checks passed.

NGINX forwarded 26,214,400 bytes and rejected a 26,214,401-byte request
with HTTP 413. This measures the proxy limit. AURA's 20 MiB PDF limit
is a separate application check. The fixture verified HTTP transport.
The genuine backend, on a different IP, returned AURA's health response
through the same NGINX process after the fixture was removed. This covers
that replacement sequence and basic liveness. Service readiness and recovery
after prolonged DNS absence remain outside the test.

Both services exited with code 0 without an OOM kill. The owner removed all
three disposable containers and the network, and container, network and
volume inventories matched. Both smoke images remain available. Idle memory
was 16.63 MiB for NGINX and 508.5 MiB for the backend in one snapshot. Peak
inference memory was unmeasured.
