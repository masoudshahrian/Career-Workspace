"""Integration: the real supplied dataset through the real CLI pipeline.

OCR of the scanned pages is injected (the OCR models are optional), every
other extractor runs for real on the original files.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from conftest import FakeOcr

from core.pipeline import ingest_folder
from core.registry import Registry, default_extractors
from core.serialization import read_facts_csv

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = REPO_ROOT / "data"


pytestmark = pytest.mark.skipif(not DATA_DIR.exists(), reason="input data not available")


def test_real_dataset_end_to_end(tmp_path: Path):
    registry = Registry(default_extractors(
        ocr_factory=lambda: FakeOcr("Total due $56,238.89 kWh 368659"),
    ))
    out = tmp_path / "facts.csv"
    result = ingest_folder(DATA_DIR, out, registry=registry)

    # all six files processed, none silently ignored
    assert {o.path.name for o in result.outcomes} == {
        "IMG_4471.jpg", "IMG_4502.jpg", "scan_20261130_0912.pdf",
        "ERP_export_packing_Nov2026.csv", "Halvorsen_price_list_2026.xlsx",
        "shift-leads-group-chat.txt",
    }
    rows = read_facts_csv(out)
    summaries = {r["source_file"]: r for r in rows if r["fact"] == "file_summary"}
    assert len(summaries) == 6
    # the ERP file must be fully read
    assert summaries["ERP_export_packing_Nov2026.csv"]["status"] == "read"
    assert int(summaries["ERP_export_packing_Nov2026.csv"]["value"]) > 0
    # every ordinary fact has provenance
    for row in rows:
        if row["fact"] != "file_summary":
            assert row["source_file"], row
            assert row["source_place"], row


def test_cli_returns_0(tmp_path: Path, monkeypatch):
    sys.path.insert(0, str(REPO_ROOT / "work" / "shallows-ingest"))
    import ingest as cli

    monkeypatch.setattr(cli, "ingest_folder", lambda i, o: _fake_result(i, o))
    assert cli.main([str(DATA_DIR), str(tmp_path / "o.csv")]) == 0


def _fake_result(input_folder, output_csv):
    from core.pipeline import FileOutcome, IngestResult
    result = IngestResult(input_folder=Path(input_folder), output_csv=Path(output_csv))
    result.outcomes.append(FileOutcome(Path("dummy.csv"), "read", fact_count=1))
    return result
