# ADR-0001: Pin Lumera OCR as an unchanged vendor snapshot behind an adapter

- **Status:** Accepted for local Phase 1; owner confirmed on 2026-12-25 that the source is theirs and may be used; third-party dependency licences still require review.
- **Date:** 2026-12-25

## Context

Lumera's `work/shallows-ingest` contains reusable local OCR code (engine fallback abstraction, adaptive image preprocessing, reliability/confidence gates, rotation/refusal pattern), but it is not an installable library and has no `.git`, package metadata, or `LICENSE` file. Its extractors return Lumera flat CSV `Fact` rows, with Lumera scenario/domain code and data that must not enter CareerPilot.

## Decision

1. Copy only unchanged Python source and tests into `vendor/lumera/shallows-ingest/`; record provenance and per-file SHA-256 in `vendor/lumera/MANIFEST.sha256` and `PROVENANCE.md`.
2. Never copy `data/`, outputs, reports, diagnostics, scenario material, or assignment files; never modify the original Desktop copy.
3. CareerPilot's new `packages/ocr_adapter` wraps the snapshot behind `DocumentProcessor.process(file_path, document_type) -> DocumentProcessingResult` with structured page/block evidence, SHA-256/MIME metadata, explicit refusal codes, and honest confidence scope.
4. The adapter imports only `core.preprocess`, `extractors.text_patterns`, and `core.ocr`; it adds the vendor root to `sys.path` only while loading under a lock. CareerPilot packages are namespaced (`ocr_adapter`, `api`, `worker`), no `core`/`extractors` directories exist in CareerPilot source, and the loader refuses to load the snapshot if an unrelated top-level `core`/`extractors` module is already present.
5. New CareerPilot code implements DOCX native parsing, structured PDF/MIME/hash handling, and page/block results; Lumera-specific extractors (`tabular`, `chat`, `xlsx`, `markdown`, numeric claims) and the ten-column CSV model are not used in the CV path.

## Consequences

- Vendored tests run unchanged in CI; the two `tests/test_integration.py` tests expect a sibling `data/` directory and are expected to skip in CareerPilot because Lumera data is intentionally absent.
- Reused code remains reproducible and easy to audit against the manifest; updating it requires an explicit snapshot refresh.
- The repository owner confirmed on 2026-12-25 that the Lumera source is theirs and may be used/published in this project. Third-party dependency licences (notably PyMuPDF AGPL/commercial) and any future commercial distribution still require the owner's licence review.
