"""Pipeline: recursion, refusals, summaries, schema, permissions, determinism."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import FakeOcr

from core.models import COLUMNS
from core.pipeline import ingest_folder
from core.registry import Registry, default_extractors
from core.serialization import read_facts_csv


def make_registry():
    return Registry(default_extractors(ocr_factory=lambda: FakeOcr("text 42 kWh")))


def test_recursive_discovery(tmp_input: Path):
    sub = tmp_input / "a" / "b"
    sub.mkdir(parents=True)
    (tmp_input / "top.csv").write_text("qty\n1\n", encoding="utf-8")
    (sub / "deep.csv").write_text("qty\n2\n", encoding="utf-8")
    result = ingest_folder(tmp_input, tmp_input.parent / "out.csv", registry=make_registry())
    names = {o.path.name for o in result.read_files}
    assert names == {"top.csv", "deep.csv"}


def test_unsupported_extension_refused(tmp_input: Path, tmp_path: Path):
    (tmp_input / "weird.exe").write_bytes(b"MZ")
    (tmp_input / "ok.csv").write_text("qty\n1\n", encoding="utf-8")
    result = ingest_folder(tmp_input, tmp_path / "out.csv", registry=make_registry())
    refused = result.refused_files
    assert [r.path.name for r in refused] == ["weird.exe"]
    assert "unsupported" in refused[0].reason


def test_every_file_has_summary_row(tmp_input: Path, tmp_path: Path):
    (tmp_input / "weird.exe").write_bytes(b"MZ")
    (tmp_input / "ok.csv").write_text("qty\n1\n", encoding="utf-8")
    out = tmp_path / "out.csv"
    ingest_folder(tmp_input, out, registry=make_registry())
    rows = read_facts_csv(out)
    summaries = [r for r in rows if r["fact"] == "file_summary"]
    assert {s["source_file"] for s in summaries} == {"weird.exe", "ok.csv"}
    refused = [s for s in summaries if s["status"] == "refused"]
    assert refused[0]["value"] == "0"


def test_summary_rows_not_counted_as_facts(tmp_input: Path, tmp_path: Path):
    (tmp_input / "ok.csv").write_text("qty\n1\n2\n", encoding="utf-8")
    result = ingest_folder(tmp_input, tmp_path / "out.csv", registry=make_registry())
    assert len(result.summaries) == 1
    assert all(f.fact != "file_summary" for f in result.facts)


def test_output_schema(tmp_input: Path, tmp_path: Path):
    (tmp_input / "ok.csv").write_text("qty\n1\n", encoding="utf-8")
    out = tmp_path / "out.csv"
    ingest_folder(tmp_input, out, registry=make_registry())
    rows = read_facts_csv(out)
    assert rows and list(rows[0]) == list(COLUMNS)


def test_deterministic_output(tmp_input: Path, tmp_path: Path):
    (tmp_input / "b.csv").write_text("qty\n2\n", encoding="utf-8")
    (tmp_input / "a.csv").write_text("qty\n1\n", encoding="utf-8")
    out1, out2 = tmp_path / "o1.csv", tmp_path / "o2.csv"
    ingest_folder(tmp_input, out1, registry=make_registry())
    ingest_folder(tmp_input, out2, registry=make_registry())
    assert out1.read_bytes() == out2.read_bytes()


def test_permission_error_refused(tmp_input: Path, tmp_path: Path, monkeypatch):
    path = tmp_input / "locked.csv"
    path.write_text("qty\n1\n", encoding="utf-8")
    real_extract = make_registry().for_path(path).extract

    def denied(_path):
        raise PermissionError("access denied")

    extractor = type("X", (), {"extensions": frozenset({".csv"}),
                               "extract": staticmethod(denied)})()
    result = ingest_folder(tmp_input, tmp_path / "out.csv",
                           registry=Registry([extractor]))
    assert result.refused_files and "PermissionError" in result.refused_files[0].reason
    _ = real_extract


def test_missing_folder_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        ingest_folder(tmp_path / "nope", tmp_path / "o.csv", registry=make_registry())


def test_all_refused_means_not_ok(tmp_input: Path, tmp_path: Path):
    (tmp_input / "x.exe").write_bytes(b"MZ")
    result = ingest_folder(tmp_input, tmp_path / "o.csv", registry=make_registry())
    assert not result.ok
