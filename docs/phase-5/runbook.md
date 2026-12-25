# Phase 5 Deployment and Operations Runbook

## 1. Configuration (environment)

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | local Postgres URL | use `postgresql+psycopg://...` |
| `REDIS_URL` | `redis://localhost:6379/0` | queue wakeups + rate limits |
| `STORAGE_DIR` | `data/storage` | use `/data/storage` in containers |
| `MAX_UPLOAD_BYTES` | `52428800` (50 MiB) | document/JD upload cap |
| `QUEUE_PREFIX` | `careerpilot` | isolate environments |
| `COOKIE_SECURE` | `false` | **set `true` behind HTTPS** |
| `ALLOW_REGISTRATION` | `true` | disable in private deployments if required |
| `AUTH_RATE_LIMIT_PER_MINUTE` | `30` | register/login per client IP |
| `UPLOAD_RATE_LIMIT_PER_MINUTE` | `60` | document/JD upload per client IP |
| `RETENTION_DAYS` | `365` | used by retention CLI (negative disables purge) |
| `WORKER_MAX_ATTEMPTS`, `WORKER_RETRY_BASE_SECONDS`, `WORKER_STALE_SECONDS` | see `persistence/config.py` | worker retry/lease policy |
| `JOB_TIMEOUT_SECONDS`, `JOB_MEMORY_MB` | `120`, `1536` | child process limits |

Never commit `.env`, database dumps, or storage files. Use the host/environment secret store.

## 2. Deploy (Compose)

```bash
docker compose -f infra/docker-compose.yml build
docker compose -f infra/docker-compose.yml up -d
docker compose -f infra/docker-compose.yml ps
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready
```

The API container runs `alembic upgrade head` before uvicorn. Roll back a bad
release with:

```bash
# Keep PostgreSQL volume/data; only replace application containers.
docker compose -f infra/docker-compose.yml down
# Point CAREERPILOT_IMAGE_TAG to the last known-good image tag and deploy again.
CAREERPILOT_IMAGE_TAG=<previous-good-tag> docker compose -f infra/docker-compose.yml up -d --no-build
curl -fsS http://127.0.0.1:8000/health
```

For schema rollback, take a backup first and run `alembic downgrade <revision>`
inside the API container; destructive downgrades require a restore path.

## 3. Backup / restore drill (operator steps)

Disposable/local example:

```bash
# Backup database + storage
docker compose -f infra/docker-compose.yml exec -T db \
  pg_dump -U careerpilot -d careerpilot -Fc > backup-$(date +%Y%m%d%H%M).dump
docker run --rm -v careerpilot_storage_data:/data -v "$PWD:/backup" alpine \
  tar czf /backup/storage-$(date +%Y%m%d%H%M).tgz -C /data .

# Restore into a fresh target (never overwrite production without approval)
cat backup-<timestamp>.dump | docker compose -f infra/docker-compose.yml exec -T db \
  pg_restore -U careerpilot -d careerpilot --clean --if-exists
docker run --rm -v careerpilot_storage_data:/data -v "$PWD:/backup" alpine \
  sh -c 'rm -rf /data/* && tar xzf /backup/storage-<timestamp>.tgz -C /data'
```

Verify: `/ready` returns 200, `/api/v1/auth/me` works for a synthetic account,
document metadata matches files in `STORAGE_DIR`, and no CV text appears in API
logs. Record actual drill output/time; do not claim a drill passed without
running it in the target environment.

## 4. Retention job

Run periodically (cron/systemd timer or scheduled container):

```bash
docker compose -f infra/docker-compose.yml exec api python -m ingestion.retention --dry-run
docker compose -f infra/docker-compose.yml exec api python -m ingestion.retention
# optional explicit override:
docker compose -f infra/docker-compose.yml exec api python -m ingestion.retention --days 730
```

The CLI reads `DATABASE_URL`, `STORAGE_DIR`, `RETENTION_DAYS`, removes documents
older than the cutoff, detaches their canonical claims, deletes stored objects,
and writes `document.retention_purged` metadata audits.

## 5. Account privacy operations

- Export: `GET /api/v1/account/export` (authenticated; returns attachment JSON)
- Delete account: `POST /api/v1/account/delete` with `{"password": "..."}`;
  cascades DB data and removes stored document files after commit.

## 6. Monitoring / alerting checklist

Watch worker JSON logs for `job_finished`, `worker_loop_error`,
`worker_redis_unavailable`, and audit/status tables for:
- queue lag: oldest `processing_runs.queued_at` in `queued`;
- refusal/failed rate: `processing_runs.status` counts;
- duration: `processing_ms`;
- API `/health` and `/ready` (DB + Redis).

Suggested alerts: `/ready` non-200 > 2 min; `failed`/dead-letter count > 0;
queue oldest age > 5 min; worker error logs increasing; upload 413/429 spikes.

## 7. Performance sanity check

Synthetic 50-page text-layer PDF measured on the developer host (Windows,
Python 3.14, PyMuPDF native text path):
`status=processed pages=50 blocks=50 elapsed_ms=67`. Scanned/OCR-heavy inputs
depend on Tesseract/EasyOCR and are bounded by `JOB_TIMEOUT_SECONDS`,
`JOB_MEMORY_MB`, page/pixel caps; run worst-case OCR tests in the target
container before relying on timing claims.
