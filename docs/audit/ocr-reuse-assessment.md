# Phase 0 OCR Reuse Assessment — CareerPilot AI

- **Audit date:** 2026-12-25
- **Assessment of:** `C:\Users\User\Desktop\career-workspace\Lumera-take-home-ai-engineer\work\shallows-ingest` (authoritative path per user correction)
- **Purpose:** decide what can be reused for CareerPilot CV/document ingestion, what is Lumera-specific, and what must be built new. This document does not authorise Phase 1 implementation.

## 1. Bottom line

The existing OCR engine is a genuine, working local pipeline with good no-guess safeguards, but it is **not a reusable CV-processing library as shipped**.

Reuse it as a **vendored, unchanged source snapshot wrapped by a new adapter**:

- Reuse: OCR engine fallback abstraction, adaptive image preprocessing, reliability/confidence gates, image rotation orchestration, PDF text-layer-first/OCR-fallback pattern, error taxonomy, date/number normalisation helpers, and the refusal-isolation testing approach.
- Replace or build new: semantic CV parsing, DOCX support, structured page/block output, file identity/hash/MIME metadata, exposed OCR confidence, background-job orchestration, database persistence, and privacy controls.
- Do not reuse in CareerPilot: all Lumera input/output data, reports, diagnostics, scenario docs, and Lumera-specific extractors/rules as product logic.

Even the project's own final OCR report says the pipeline is ready for the narrow "refuse rather than guess" contract but **not for unattended extraction of arbitrary documents**: handwriting, very low-resolution images, stylised fonts, and non-Latin scripts remain unsupported. No CER/WER accuracy claim is possible because the repository has no ground truth.

## 2. What the current system actually does

### 2.1 Entry point and output

`ingest.py` exposes:

```text
python ingest.py INPUT_FOLDER OUTPUT.csv
```

Optional flags: `--quiet`, `--diagnostics DIR`. Exit codes: `0` CSV written, `2` input folder missing, `3` no file could be read.

The output is always the ten-column facts CSV:

```text
fact,value,unit,period_start,period_end,status,source_file,source_place,stated_by,stated_on
```

Every input file gets one `file_summary` row: `read` with a fact count, or `refused` with `value=0` and a reason. Every ordinary fact requires `source_file` and `source_place`. Unknown or unreadable files do not abort the run; partial text is not turned into guessed facts.

### 2.2 Runtime flow

```text
ingest.py
  -> core.pipeline.ingest_folder()
       -> core.discovery.discover_files(input_folder)
       -> core.registry.Registry.for_path(path)       # routes by extension
       -> extractor.extract(path) -> list[Fact]
       -> Fact.validate()                             # provenance/status/date checks
       -> core.serialization.write_facts_csv()
```

Extractors registered by default (`work/shallows-ingest/core/registry.py`):

| Extension | Extractor | Output shape |
|---|---|---|
| `.csv`, `.tsv`, `.txt_table` | `TabularExtractor` | Semantic role columns for recognised ERP/price-list headers; otherwise `table.<column>` facts |
| `.txt`, `.chat`, `.log` | `ChatExtractor` | `chat.message`, `chat.system_message`, `chat.line` + numeric claims |
| `.xlsx`, `.xlsm` | `XlsxExtractor` | `sheet.<sheet>.<label>` / `sheet.<sheet>.text` |
| `.pdf` | `PdfExtractor` | `pdf.page_text` per page + numeric claims; `pdf.page_unreadable` when no readable text |
| `.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`, `.bmp`, `.webp` | `ImageExtractor` | `image.ocr_text` + numeric claims |
| `.md`, `.markdown` | `MarkdownExtractor` | heading/item/table/paragraph facts |

There is **no DOCX/DOC/RTF extractor** and no document-type routing; routing is by file extension only.

### 2.3 OCR engine layer (`core/ocr.py`)

- Engines are pluggable via `OcrEngine` protocol: `name`, `text_from_image(image)`.
- `get_default_engine()` tries `TesseractOcr` first, then `EasyOcr`, and raises `UnreadableFile` listing both failures if neither works.
- `TesseractOcr.read_with_confidence()` uses `pytesseract.image_to_data` and returns mean word confidence; `EasyOcr.read_with_confidence()` returns a length-weighted mean line confidence.
- `find_tesseract()` searches `TESSERACT_CMD`, `PATH`, and usual Windows install locations.
- The engine is created once per run and shared across files (`core/registry.py`).
- Network is not used by the ingestion program; OCR is local/offline.

### 2.4 Image OCR and adaptive preprocessing

`ImageExtractor` and `core/preprocess.py` implement the most reusable part of the project:

- EXIF orientation is applied before OCR; image is converted to RGB.
- `assess_quality()` measures resolution, contrast, noise, sharpness, illumination, and skew and reports issue labels.
- `generate_candidates()` builds a bounded, quality-driven candidate set from `PreprocessConfig`: original, enhanced (grayscale/autocontrast/upscale/sharpening), inverted, and when justified CLAHE, denoising, upscaled, Otsu, adaptive mean, adaptive Gaussian, Sauvola, deskewed/cropped variants.
- Candidates are first read at 0 degrees. If nothing is reliable, the original and enhanced candidates are tried at rotations 90°, 180°, 270° counter-clockwise.
- `is_reliable_text()` combines `looks_like_text()` with an OCR confidence threshold (default 0.30).
- `quality_score()` ranks readable candidates by amount of substantial text, real words/numbers, and confidence. It is a *relative candidate score*, not an accuracy measure.
- If no candidate is reliable, `ImageExtractor.extract()` raises `UnreadableFile`; the pipeline writes a `refused` summary and no ordinary facts.
- With `--diagnostics DIR`, candidate images, selected image, OCR text, and `ocr_results.json` are written per source image.

What the image extractor does **not** do:

- It returns only `list[Fact]` (`image.ocr_text` plus rule-based numeric claims); the chosen confidence and candidate score are not stored in the fact rows (only a human-readable preprocessing/rotation note in `source_place`).
- It is a whole-image OCR design, not a layout-aware parser: no page/block coordinates, no section labels, no per-line confidence in facts, no table reconstruction, no CV semantic fields.
- The reliability heuristic recognises Latin letters/digits; the README states handwriting, very low-resolution images, stylised fonts, and non-Latin scripts (e.g. Persian) are unsupported without a language-specific OCR model.

### 2.5 PDF OCR (`extractors/pdf.py`)

For each page:

1. Read the PDF text layer via PyMuPDF (`page.get_text()`). If non-empty, use it directly (`text layer`).
2. If no text layer, render the page at 300 DPI and run `read_with_rotations()` through the shared OCR engine (`OCR of page render (...)`).
3. Emit `pdf.page_text` for readable text and run `numeric_claims()`.
4. If a page still has no text, emit `pdf.page_unreadable` with status `uncertain`.
5. If the whole PDF produces no facts, raise `EmptyFile`.

Limitations:

- Results are flat `Fact` rows; page number is embedded in `source_place` text, not exposed as a structured page record.
- PDF OCR confidence is captured by `read_with_rotations()` as `_confidence` and then **discarded**; it is not returned in facts.
- Rotation is tried, but adaptive image preprocessing from `ImageExtractor` is not applied to rendered PDF pages.
- No page image/coordinate/block metadata is stored.

### 2.6 Reliability, statuses, and normalisation

- `statuses.md` defines `extracted`, `uncertain`, `verified`, `corroborated`, `conflicting`, `rejected`, plus summary statuses `read`/`refused`. In the ingestion program, every ordinary fact is `extracted`; `verified`/`corroborated`/`conflicting`/`rejected` are reserved by the contract, with no automatic check implemented yet.
- OCR alone can never produce `verified`.
- `core/normalize.py` parses dates (ISO, day-first slash/dot, optional month-first) and flags ambiguous day/month order; parses numbers with thousands/decimal variants; and produces slugs. It is small and testable, but not locale-aware for Persian/Jalali calendars (not implemented).

## 3. Test evidence and its limits

### 3.1 What was run and observed

On the authoritative Desktop copy, in `work/shallows-ingest`:

```text
python -m pytest -q -p no:cacheprovider
114 passed in 23.32s
```

Breakdown: `test_extractors.py` 40, `test_preprocess.py` 28, `test_normalize.py` 19, `test_models.py` 10, `test_pipeline.py` 9, `test_ocr.py` 6, `test_integration.py` 2.

Environment probe: Windows, Python 3.14.6; `find_tesseract()` returned `None`; `get_default_engine()` resolved to EasyOCR 1.7.2. The documented target (Ubuntu 24.04, Python 3.12, Tesseract) was not available and remains unverified.

### 3.2 What the tests cover

- Contract validation (`models`): exact column order, provenance required, allowed statuses/dates, summary semantics.
- Normalisation: date/number ambiguity and edge cases, slugs.
- Preprocessing (28 collected tests): luminance conversion, immutability of original image, denoise, CLAHE, threshold methods, skew detection/correction, crop behaviour, upscale/unsharp, quality flags, candidate generation order and budget.
- Image extraction: garbage/low-confidence refusal, rotation in one direction, EXIF handling, enhanced/inverted candidate selection, best-candidate scoring, diagnostics output, corrupt image refusal.
- OCR engine fallback and Tesseract binary discovery (with mocked/fake components).
- Extractor outputs for CSV, XLSX, chat, Markdown, PDF text layer/scanned PDF/no-text scanned PDF, and error/refusal paths.
- Pipeline discovery, deterministic output, unsupported extension refusal, permission failures, output schema.
- Integration on real `data/` with **injected OCR text**, not live OCR.

### 3.3 What the tests do not prove

- No live Tesseract or EasyOCR recognition is exercised in the automated suite.
- No recognition accuracy/ground-truth evaluation exists; the synthetic preprocessing images are not OCR quality benchmarks.
- `test_integration.py::test_real_dataset_end_to_end` injects `FakeOcr`; `test_cli_returns_0` monkeypatches the pipeline. Neither proves OCR output quality on real documents.
- No DOCX, CV, or general document-layout tests exist.
- No tests for concurrency, resource limits, malicious/malformed files, PII redaction, or HTTP/service integration.

### 3.4 Existing live-run artifacts and reported timings

Existing files in the repo (inspected, not regenerated by a full live-OCR run during Phase 0):

- `work/shallows-facts.csv`: 6 read files, 0 refused, 939 facts + 6 summaries, 945 rows; all ordinary facts `extracted`, with provenance.
- `work/ocr-improvement/evaluation_summary.csv` + reports: baseline on five test images = 5 read / 0 refused / 8 facts in ~79.1 s; adaptive pipeline = 3 read / 2 refused / 8 facts in ~758.9 s (about 9.6× slower on those images). The two refused images are the low-resolution/handwriting test images; no ground truth exists, so no CER/WER or accuracy is claimed.

Performance takeaway for CareerPilot: native text-layer PDF and DOCX parsing should be the fast path; image/scanned OCR can be seconds to minutes per file on CPU and must run asynchronously with timeouts/resource limits, never inline in a web request.

## 4. Reuse classification

### 4.1 Reuse (largely as-is, via adapter/vendor snapshot)

| Component | Why reusable | Caveats for CareerPilot |
|---|---|---|
| `core/errors.py` | Small error hierarchy separates unsupported, unreadable, empty, validation errors | Keep under vendored namespace or map to CareerPilot error codes at adapter boundary |
| `core/ocr.py` | Clean engine protocol, Tesseract-first/EasyOCR fallback, confidence helpers | Ensure optional heavy EasyOCR is not required in production image; validate Tesseract in target container |
| `core/preprocess.py` | Quality assessment and bounded adaptive candidates; pure image transforms; unit-tested synthetic cases | Generic image code, but configure candidate/time budgets for CareerPilot worker; avoid over-processing small CV scans |
| Reliability helpers in `extractors/text_patterns.py`: `looks_like_text`, `is_reliable_text`, `quality_score` | Useful OCR noise/confidence gate and relative candidate ranking | Latin/digit heuristic; do not treat score as accuracy; extend language handling only deliberately |
| Rotation orchestration pattern in `extractors/image.py` (`read_with_rotations`, candidate evaluation) | Proven no-guess rotation and confidence gate | Currently returns only text/angle/confidence for image; adapter must collect structured evidence without changing Lumera source |
| `core/normalize.py` | Date/number parser reports ambiguity rather than silently choosing | Validate against CV date formats; add Persian/Jalali only if product scope requires it |
| `PdfExtractor` strategy (text layer first, render + OCR only for image-only pages, per-page failure markers) | Right default for CVs/résumés; avoids OCR on born-digital PDFs | Adapter needs per-page structured output and confidence; Lumera code itself only returns flat facts |
| Registry/pipeline refusal-isolation pattern | Per-file failures must not abort a batch/upload | CareerPilot uses async jobs + relational persistence, not CSV; keep pattern, not CSV schema |
| Test design patterns (synthetic fixtures generated at runtime, fake OCR injection, explicit refusal tests) | Low-privacy, deterministic test style | Do not copy Lumera data or scenario assertions into CareerPilot tests; add target-container OCR tests |

### 4.2 Reuse only after refactoring/wrapping (new CareerPilot code)

| Need | Existing support | Required CareerPilot work |
|---|---|---|
| Structured page/block output | Only flat `pdf.page_text`/`image.ocr_text` facts with page mention in `source_place` | Adapter returns ordered pages and blocks with source origin and positions where available |
| OCR confidence exposed | Internal selection/diagnostics only; PDF OCR confidence discarded | Adapter must return confidence where the engine/candidate supplies it, with clear scope (page/candidate-level; not invented block-level confidence) |
| File identity and MIME validation | None | Compute SHA-256, detect/validate MIME, retain original immutable file in object storage |
| DOCX/DOC support | None | New DOCX extractor (e.g. native OOXML paragraph/table text) in CareerPilot; scanned/image-only DOCX fallback must be explicitly handled or refused |
| Document-type-aware routing (`cv`, cover letter, etc.) | Extension-only registry | Adapter/API passes `document_type`; extraction strategy can differ by type |
| Page rendering/OCR configuration | PDF uses fixed 300 DPI; image uses adaptive candidates | Share tested OCR/preprocess core; set explicit limits and version the pipeline |
| CV semantic extraction | Only generic/tabular/numeric claim extractors | New deterministic CV parsing layer (contact, experience, education, skills, dates); optional LLM only with evidence/review controls |

### 4.3 Do not reuse in CareerPilot product/runtime

These are Lumera-specific or scenario-specific and must stay out of CareerPilot source, data, tests, and Git history:

- **Inputs/outputs/diagnostics:** all `data/*` (ERP CSV, price list XLSX, electricity-bill photos, scanned report, chat export), `work/shore-facts.csv`, `work/shallows-facts.csv`, `work/open-replay-log.csv`, `work/ocr-improvement/diagnostics/**`, `evaluation_results.json`, evaluation logs, `ocr-test-image/*` (keep out unless rights and explicit test purpose are confirmed).
- **Lumera scenario documents:** `README.md` scenario material as product spec, `PROJECT_STATUS.md`, `PROCESS-*`, `hand-over/*`, `owner-note.md`, `your-ideas.md`, `from-the-seat-before/*`, `ai-record/*`, assignment PDFs, submission zips.
- **Lumera stage scripts/artifacts:** `work/shore-extract.py`, `work/shore-validate.py`, `work/open-replay.py`, `work/shore-report.md`, `work/deep-design.md`, `work/open-memory.md`, `work/ocr-improvement/*` reports (they are useful evidence for this audit but not CareerPilot code/docs).
- **Domain-coupled extraction logic:**
  - `extractors/tabular.py` header synonym map (`Prod. order`, `Material`, `Plant batch`, `Entered by`, `Min. order`, `Lead time (days)`, etc.) for ERP/packing/price lists.
  - `extractors/text_patterns.py` numeric claim vocabulary (`claim.flow` m³/h, `claim.energy` kWh, `claim.power` kW, `claim.batches`, money `$`, etc.) and OCR currency-symbol hacks.
  - Lumera-specific fact naming (`table.prod_order`, `sheet.*`, `chat.*`, `claim.*`) and ten-column CSV output contract as CareerPilot's domain model.
  - `extractors/chat.py` WhatsApp/Telegram log semantics (not CV processing).
  - `extractors/xlsx.py`, `extractors/markdown.py` are generic flatteners but are not needed for CV ingestion and should not be imported into the CV path by default.
- **Lumera sample outputs and test fixtures:** do not copy `FakeOcr("Total due $56,238.89 ...")`, ERP fixtures, or scenario-specific assertions as CareerPilot tests.

None of this prevents keeping a read-only vendored snapshot of the full `work/shallows-ingest` source/tests under `vendor/lumera/` for provenance and regression tests; the adapter must import only the approved reusable modules, and no Lumera runtime data is bundled.

## 5. Proposed clean adapter contract

The following is **new CareerPilot code to be written in Phase 1**. It does **not** exist in Lumera. The existing code returns `list[Fact]` from extractors and internal `IngestResult`/`FileOutcome` objects; it cannot currently supply a structured page/block result, file hashes/MIME, or exposed OCR confidence through its main pipeline.

```python
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Literal, Protocol


class DocumentType(str, Enum):
    CV = "cv"
    COVER_LETTER = "cover_letter"
    OTHER = "other"


class ResultStatus(str, Enum):
    PROCESSED = "processed"   # readable content produced
    PARTIAL = "partial"       # some pages/blocks failed or need review
    REFUSED = "refused"       # nothing reliable; no extracted claims allowed


@dataclass(frozen=True)
class SourceSpan:
    page_number: int | None = None      # 1-based for paged formats
    block_index: int | None = None      # 0-based within page/document
    char_start: int | None = None
    char_end: int | None = None


@dataclass(frozen=True)
class DocumentBlock:
    text: str
    kind: Literal["paragraph", "heading", "list_item", "table_cell", "line", "unknown"]
    source: Literal["text_layer", "docx_native", "image_ocr", "pdf_page_ocr", "manual"]
    confidence: float | None = None     # engine/candidate confidence; None if unavailable
    bbox: tuple[float, float, float, float] | None = None
    span: SourceSpan = field(default_factory=SourceSpan)


@dataclass(frozen=True)
class DocumentPage:
    number: int                          # 1-based
    width: float | None = None
    height: float | None = None
    text_origin: Literal["text_layer", "ocr", "native", "none"]
    blocks: tuple[DocumentBlock, ...] = ()


@dataclass(frozen=True)
class DocumentProcessingResult:
    source_path: str
    source_sha256: str
    size_bytes: int
    mime_type: str
    document_type: DocumentType
    status: ResultStatus
    engine: str | None = None            # "tesseract", "easyocr", "native", None
    pipeline_version: str = "careerpilot-adapter-v1"
    pages: tuple[DocumentPage, ...] = ()
    warnings: tuple[str, ...] = ()
    error_code: str | None = None        # e.g. UNSUPPORTED_FORMAT, UNREADABLE_FILE, EMPTY_FILE, OCR_UNAVAILABLE
    error_message: str | None = None
    processing_ms: int = 0


class DocumentProcessor(Protocol):
    def process(self, file_path: Path, document_type: DocumentType) -> DocumentProcessingResult:
        """Return a structured, evidence-bearing result; never guess or silently drop a file."""
        ...
```

Contract rules:

1. **No exceptions across the adapter boundary for expected file failures.** Missing engine, corrupt file, unsupported format, empty document, and unreadable scan return `status=REFUSED` with an error code/message. Unexpected exceptions are logged with no CV text and mapped to a generic failure.
2. **Refused means zero extracted claims.** Downstream extraction must not create profile claims from a refused result.
3. **Confidence honesty:** `confidence` is optional. The adapter must state whether it is page/candidate-level or line-level; it must not synthesise block-level confidence for the whole-image OCR path where Lumera only provides a candidate mean. PDF OCR confidence needs to be carried through by the new adapter rather than dropped as in `extractors/pdf.py`.
4. **Provenance:** every block retains page number and span/index. Extracted fields later reference a block ID through the database; manual edits are separate claims with method `manual`.
5. **Format routing:** PDF uses text layer first and OCR only for pages without a usable layer; DOCX uses native paragraph/table extraction (new code); image formats use the reused preprocessing/OCR gate; unsupported formats return `UNSUPPORTED_FORMAT`.
6. **No auto-verification:** `PROCESSED` means "readable", not "accurate". OCR/parsed fields remain `extracted`/review-pending until a user accepts/corrects them (or a deterministic check is explicitly recorded).

## 6. Recommended reuse/integration option

| Option | How it works | Verdict |
|---|---|---|
| **A. Pinned vendor snapshot + adapter (recommended)** | Copy the source/tests (no data/reports) of `work/shallows-ingest` unchanged into `vendor/lumera/shallows-ingest` with a SHA-256 manifest and attribution; adapter imports only approved modules and returns `DocumentProcessingResult`; keep original Desktop copy untouched. Avoid top-level package name collisions with `core`/`extractors` by keeping CareerPilot packages namespaced and loading vendor code only inside the dedicated OCR worker boundary. | Best balance of reuse, reproducibility, no source rewrite, and clean domain boundary. Requires license confirmation and import-isolation care. |
| B. Run existing CLI as a subprocess/sidecar | Invoke `ingest.py` on a per-job folder and parse CSV output. | Easy isolation but insufficient: loses page structure/confidence/hash and forces ten-column Fact schema; would need brittle CSV re-parsing. Not recommended as primary interface. |
| C. Refactor/fork the whole Lumera project into a package | Rewrite imports, package metadata, extract core API, add DOCX/structure. | Violates "do not rewrite" spirit, increases regression risk, and is unnecessary for Phase 1. Reject unless future scaling demands a proper shared package. |

Additional constraints for Option A:

- Confirm licence/redistribution rights: no `LICENSE` file exists in the authoritative copy. If CareerPilot will be published, clarify ownership/permission before committing vendored files. Also review third-party dependency licences (e.g. PyMuPDF licensing) with legal input.
- Do not copy Lumera `data/`, outputs, reports, notes, or tested scenario files.
- Keep vendored tests unchanged. Note that `test_integration.py` expects `data/` at the parent repo root and skips both integration tests when it is absent; do not add Lumera data just to unskip them. Record the expected skipped count in CI documentation.
- Add new CareerPilot adapter/contract tests with synthetic DOCX/PDF/image fixtures and a fake OCR engine, plus one target-container smoke test using the real Tesseract binary.

## 7. Gaps that must be addressed before relying on OCR for CVs

1. **DOCX support:** none in Lumera; CareerPilot must parse DOCX natively and decide how to handle image-only DOCX (convert or refuse).
2. **CV structure:** no section/entity extraction for personal info, experience, education, skills, dates, or projects; this is new CareerPilot domain code.
3. **Page/block provenance:** only flat facts exist; new evidence model required.
4. **Confidence exposure:** missing from ordinary facts; PDF discards it.
5. **File identity:** no SHA-256/MIME validation/deduplication in Lumera.
6. **Language/script coverage:** Latin/digits only; Persian/Arabic handwriting or language models are unsupported. Confirm product requirement; otherwise refuse or route to manual entry.
7. **Resource isolation and performance:** CPU OCR can be slow; adaptive search multiplies runtime; jobs need concurrency limits, timeouts, and progress states.
8. **Privacy/security:** local/offline processing is a strength, but CareerPilot still needs encrypted storage, access control, retention/deletion, no CV text in logs, upload limits, and sandboxed workers.
9. **Accuracy evidence:** no ground truth; future evaluation must use synthetic or user-consented fixtures and report per-field metrics without pretending OCR is "verified".

## 8. Conclusion

Lumera's OCR work is a solid foundation for a **safe, local, evidence-producing OCR adapter**, not a turnkey CareerPilot parser. Phase 1 should pin the reusable source unchanged, implement the new adapter contract and DOCX path, test against synthetic fixtures and the target container, and keep every extracted CV claim behind human review. This keeps the no-guess principle while avoiding both a rewrite and inappropriate coupling to Lumera's scenario code and data.
