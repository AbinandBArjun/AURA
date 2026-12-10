# Checkpoint 20.4 — Hosted PostgreSQL bootstrap verification

## Coverage gap

Checkpoint 19.2 reproduced the first-use bootstrap race and verified its correction locally against real PostgreSQL. Hosted Core selected the seven PostgreSQL cases but skipped them because `AURA_TEST_BOOTSTRAP_DATABASE_URL` was unset. Hosted integration deselected them because they carry neither the `live_qdrant` nor the `real_embedding_model` marker. [D01 evidence](checkpoint-19.2.md#d01-remediation) · [Baseline Core CI](https://github.com/AbinandBArjun/AURA/actions/runs/47775677394)

## CI job

The dedicated **Backend PostgreSQL bootstrap tests** job inherits the existing Core CI triggers and read-only repository permissions. It uses Python 3.12 and `python -m pip install -r requirements.txt -c constraints-ci.txt` with both files in the pip cache inputs. The application engine remains on SQLite and both model hub offline flags are enabled. The job uses PostgreSQL alone. [Core CI](../.github/workflows/ci.yml) · [CI constraints](../backend/constraints-ci.txt)

The database uses the same pinned image as application Compose, `postgres:16.16-bookworm@sha256:cd0e9518bda5f2ea667ff84d22795d089720c883f288e215d97ce57437e8ef37`. The runner creates a fresh container with temporary in-memory database storage and a Docker-assigned IPv4 loopback port. The fixture URL is rebuilt from the owned container's verified binding and the fixed synthetic role and database `aura_bootstrap`. The step generates and masks the disposable password before container creation and supplies it through the environment, outside the fixture URL. No application database credentials or volumes are used. [Application Compose](../compose.app.yml)

The startup probe checks TCP readiness inside the container with a one-second probe timeout and at most 30 attempts. The tests make authenticated connections through the actual host binding with a three-second connection timeout. The job has a 20-minute budget and the PostgreSQL step has a six-minute budget. A shell exit trap removes the owned container by ID and reports removal failure. An abrupt runner or Docker failure can prevent the trap from completing. Hosted runner disposal is the fallback in that case.

## Exact pytest selection

Run from `backend`. The runner passes these node IDs to pytest and requires one passing JUnit result for each exact case. A missing fixture URL, nonzero pytest exit, missing or duplicate result, skip, failure, or error fails the job.

```text
tests/test_workspace_bootstrap.py::test_concurrent_first_workspace_and_documents_requests[no-user-0]
tests/test_workspace_bootstrap.py::test_concurrent_first_workspace_and_documents_requests[no-user-1]
tests/test_workspace_bootstrap.py::test_concurrent_first_workspace_and_documents_requests[no-user-2]
tests/test_workspace_bootstrap.py::test_concurrent_first_workspace_and_documents_requests[existing-user-0]
tests/test_workspace_bootstrap.py::test_concurrent_first_workspace_and_documents_requests[existing-user-1]
tests/test_workspace_bootstrap.py::test_concurrent_first_workspace_and_documents_requests[existing-user-2]
tests/test_workspace_bootstrap.py::test_postgres_unrelated_integrity_error_is_propagated_and_rolled_back
```

The unchanged fixture creates and drops a fresh schema per case. The test role must be able to create schemas and objects in its disposable database, lock its test tables and inspect its own sessions. Each concurrency case holds a table lock while four independent request sessions contend, then checks that all four requests succeed and reuse one canonical user and workspace. The rollback case forces a real check-constraint violation, verifies the original error propagates and pending writes roll back, then reuses the session successfully. D01 remains scoped to the shared bootstrap path under read committed. [Existing tests](../backend/tests/test_workspace_bootstrap.py) · [Selection runner](../backend/tests/run_postgres_bootstrap_ci.py) · [Bootstrap implementation](../backend/app/api/dependencies.py)

## Verification

The exact workflow shell step ran locally with Bash and Python 3.12.16 on Windows, against the existing pinned Linux amd64 PostgreSQL image through Docker Desktop. Docker reported `127.0.0.1:58047`. The seven cases passed in 2.29 seconds with zero failures or skips. All 24 requests across the six concurrency cases succeeded, and the rollback case verified recovery on the same session. The three adjacent SQLite bootstrap tests also passed.

Both workflow YAML files parsed and all 13 Core CI shell steps passed Bash syntax validation. The new runner compiled and collected the exact seven nodes. The guard rejected missing configuration, incomplete and mismatched reports, duplicate results, failures, and errors. It rejected a real seven-skip pytest run even though pytest exited zero.

The successful run restored the initial 20-entry Docker inventory. A separate run injected exit 42 after database readiness and verified that the exit trap preserved the failure and restored the same inventory. The lowest sampled free space across both runs was 54.53 GiB. The first inventory attempt stopped before creating a container because `docker volume ls` does not support `--no-trunc`. Docker Desktop was started once for the rehearsal. No Ollama or retrieval resources were required.

A later Bash probe mocked only container removal and showed that simultaneous test failure and removal failure had replaced exit 42 with exit 1. The corrected trap reports removal failure, returns 1 when removal alone fails, and preserves an earlier nonzero exit. The corrected matrix passed, including exit 143. The step now disables tracing before handling credentials. A tracing-enabled probe with synthetic credentials verified that no credential appeared in the shell trace.

The previous hosted Core baseline was 978 passed, 9 skipped and 11 deselected. Its integration job reported 10 passed, 1 skipped and 987 deselected. The script-disabled frontend install and build, Qdrant loopback readiness and service cleanup, and both constrained dependency installs passed. The separate Checkpoint 20.3 local Core result was 970 passed, 17 skipped and 11 deselected. [Checkpoint 20.3](checkpoint-20.3.md) · [Hosted Core](https://github.com/AbinandBArjun/AURA/actions/runs/47775677394)

The change is outside the portable workflow's push filters. The retained hosted candidate and trusted verifier passed all 20 comparisons, with zero metric deltas, failures or policy warnings, 180 unchanged ranking orders, and 144 score-only differences. Artifact integrity and cleanup passed. The distinct Checkpoint 20.3 local portable run had 49 score-only differences. [Portable workflow](../.github/workflows/portable-quality.yml) · [Retained hosted portable run](https://github.com/AbinandBArjun/AURA/actions/runs/47775677452)

## Hosted acceptance

Hosted execution remains pending publication. Closure requires logs showing that the published job used the pinned image and loopback binding, ran all seven cases with zero skips and removed its database container. Existing Core, integration and frontend checks retain their prior roles. This regression set covers the shared development bootstrap path. It leaves existing D01 scope limitations and unrelated finding dispositions intact.
