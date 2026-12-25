# CareerPilot AI

Phase 0 audit (completed and approved) is in `docs/audit/`. Phase 1 adds the repository foundation and an evidence-bearing OCR adapter around a pinned snapshot of the Lumera OCR code.

## Layout

```text
apps/api/                 FastAPI health skeleton
apps/worker/              worker entrypoint skeleton (queue work is Phase 2)
packages/ocr_adapter/     DocumentProcessor contract + PDF/DOCX/image adapters
vendor/lumera/            unchanged Lumera source/tests snapshot + SHA-256 manifest
infra/                    Docker image and Compose skeleton (API, worker, Postgres, Redis)
docs/adr/                 architecture decisions
tests/                    synthetic tests (no real CV/PII in Git)
```

## Local tests (Windows host shown in Phase 0)

```powershell
py -3.14 -X utf8 -m pytest -q
```

Real Tesseract smoke test is gated by environment variable and runs in the target container/CI:

```powershell
$env:CAREERPILOT_OCR_SMOKE = "1"
python -m pytest -q tests/test_ocr_smoke.py
```

## Target container

```bash
docker compose -f infra/docker-compose.yml config
docker compose -f infra/docker-compose.yml build
docker compose -f infra/docker-compose.yml run --rm --no-deps api python -m pytest -q
docker compose -f infra/docker-compose.yml run --rm --no-deps -e CAREERPILOT_OCR_SMOKE=1 api python -m pytest -q tests/test_ocr_smoke.py
# run unchanged vendored tests
docker compose -f infra/docker-compose.yml run --rm --no-deps --workdir /app/vendor/lumera/shallows-ingest api python -m pytest -q -p no:cacheprovider
```

`CAREERPILOT_OCR_SMOKE=1` is set in CI; set it for the smoke command if invoking manually.

## Scope and privacy

- Supported Phase 1 inputs: born-digital and scanned PDF, native DOCX (paragraphs/tables), and images (JPG/PNG/TIFF/BMP/WebP).
- Unsupported/corrupt/encrypted/empty files return `status="refused"` with a stable error code; nothing is guessed.
- OCR output is never auto-verified. `processed` means readable content with page/block evidence, not accuracy.
- The real candidate CV lives only in the sibling private folder outside Git; never commit CVs, contact details, or Lumera data.
- Phase 1 does not include database schema, upload API, queue consumption, CV semantic extraction, or LLM calls (Phases 2–6).
- Licence note: see `docs/adr/0001-vendor-lumera-snapshot.md`; public redistribution of the vendored snapshot awaits owner confirmation.
