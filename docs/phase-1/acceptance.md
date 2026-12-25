# Phase 1 Acceptance Evidence — Foundation and OCR Reuse Spike

- **Date:** 2026-12-25
- **Status:** Complete — host tests, target container tests, real Tesseract smoke, unchanged vendored tests, and private local CV check passed.
- **Scope:** Phase 1 only; no Phase 2 ingestion/database/queue code, CV semantic extraction, or LLM calls were started.

## Deliverables

- Repository foundation: `pyproject.toml`, `.gitignore`, `.dockerignore`, `.gitattributes`, `README.md`, `apps/api`, `apps/worker`.
- Infrastructure skeleton: `infra/Dockerfile` (Python 3.12 + Tesseract), `infra/docker-compose.yml` (API, worker, PostgreSQL, Redis, local storage volume), `.github/workflows/ci.yml`.
- Vendored snapshot: unchanged Lumera `ingest.py`, `core/*.py`, `extractors/*.py`, `tests/*.py` under `vendor/lumera/shallows-ingest/`; `vendor/lumera/MANIFEST.sha256`; `vendor/lumera/PROVENANCE.md`; `docs/adr/0001-vendor-lumera-snapshot.md`.
- New CareerPilot adapter: `packages/ocr_adapter/` implementing `DocumentProcessor.process(file_path, document_type) -> DocumentProcessingResult` with SHA-256/MIME metadata, PDF text-layer blocks, PDF OCR via reused Lumera preprocessing/gates, native DOCX paragraph/table blocks, image OCR, explicit refusal codes, and honest confidence scope (`candidate_mean` at page level only, block confidence `None`).
- Synthetic tests under `tests/` (no real CV, no Lumera data). The `dev` extra includes `pytest` and `openpyxl` (the latter is needed to run the unchanged vendored XLSX extractor tests; the CareerPilot CV adapter does not use XLSX).

## Verified on host

Environment: Windows, Python 3.14.6, PyMuPDF/Pillow/OpenCV/scikit-image available, no Tesseract binary installed.

Adapter tests:

```text
python -m pytest -q -p no:cacheprovider
23 passed, 1 skipped in 34.84s
```

- The single skip is the real-Tesseract smoke test (`CAREERPILOT_OCR_SMOKE` not set on host).

Unchanged vendored Lumera tests, run from `vendor/lumera/shallows-ingest`:

```text
python -m pytest -q -p no:cacheprovider
112 passed, 2 skipped in 28.62s
```

- The 2 skips are `tests/test_integration.py` tests, because their sibling `data/` directory is intentionally absent (no Lumera data imported).
- `MANIFEST.sha256` verification: 28 entries, 0 hash mismatches, exact file-set match enforced by `tests/test_vendor_manifest.py`.

## Target container evidence

Target image: `careerpilot-ai:phase1`, built from `infra/Dockerfile` with `python:3.12-slim-bookworm`, Python 3.12.16, and Tesseract 5.3.0 (`tesseract-ocr`, `tesseract-ocr-eng`, `fonts-dejavu-core`).

Compose validation:

```text
docker compose -f infra/docker-compose.yml config --quiet
compose_config_exit=0
```

Full adapter suite + real Tesseract smoke (smoke enabled):

```text
docker run --rm -e CAREERPILOT_OCR_SMOKE=1 careerpilot-ai:phase1 python -m pytest -q -p no:cacheprovider
24 passed in 55.12s
```

Unchanged vendored Lumera tests inside the container:

```text
docker run --rm -w /app/vendor/lumera/shallows-ingest careerpilot-ai:phase1 python -m pytest -q -p no:cacheprovider
112 passed, 2 skipped in 34.88s
```

Skeleton and runtime checks inside the container:

```text
api CareerPilot API ['/openapi.json', '/docs', '/docs/oauth2-redirect', '/redoc', '/health']
worker skeleton ok: pipeline_version=careerpilot-adapter-v1 storage_dir_set=False processor=DocumentProcessor
tesseract 5.3.0
Python 3.12.16
openpyxl 3.1.5
```

- API `/health` was started under `uvicorn` with `--network none` and returned HTTP 200: `{"status":"ok","service":"api","pipeline_version":"careerpilot-adapter-v1","phase":"phase-1-skeleton"}`.
- Note: the first container test run failed because `openpyxl` was missing from the environment; it was added to the `dev` extra and the passing run above is from the rebuilt image. `openpyxl` is 3.1.5 in that image.

## Private real-CV manual check (outside Git)

The approved reference CV copy remains only at `careerpilot-ai-private/Masoud Shahrian_R.pdf` (outside the repository). It was mounted read-only and processed with `--network none` inside the target container; only summary metadata was printed and no CV text was stored or committed:

- `status=processed`, `engine=native`, `mime_type=application/pdf`, 3 pages, all `text_layer`, block counts `[27, 14, 6]` (47 blocks total), `warnings=()`, `error_code=None`, SHA-256 prefix `967fffb15c9f`, 2170 ms.
- This confirms the approved reference CV text layer is readable by the adapter in the target container; it is not a semantic extraction or accuracy claim.

## Known limits / open gates

- Public redistribution of the vendored Lumera snapshot remains gated on owner licence confirmation (see ADR-0001); at the time of Phase 1 no GitHub remote was configured (the repository was later published to the user-specified remote; see `docs/phase-3/acceptance.md`).
- Tesseract/EasyOCR real recognition accuracy is not claimed; Phase 1 provides synthetic unit tests and a live Tesseract smoke test on a generated image only.
- DOCX parsing covers native body paragraphs/tables; image-only DOCX is explicitly refused (`IMAGE_ONLY_DOCX`), and headers/footers/text boxes are not parsed in Phase 1.
- PDF page text-layer blocks depend on PyMuPDF block extraction; no OCR accuracy evaluation exists.
- Missing files cannot carry a content SHA-256 and are refused with `FILE_NOT_FOUND`; existing files always report SHA-256, size, and MIME metadata. Conservative Phase 1 limits (file size/page/pixel/XML size) are configurable via `AdapterLimits`; full hardening/timeouts belong to Phase 5.
- Pending product decisions (MVP scope, languages/Jalali, stack confirmation, auth/deployment, retention, LLM policy, licence approval) remain open and are not silently settled by this phase.
