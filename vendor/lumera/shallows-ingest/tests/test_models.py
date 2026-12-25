"""Model contract: validation rules and file-summary semantics."""

from __future__ import annotations

import pytest

from core.errors import FactValidationError
from core.models import COLUMNS, Fact, file_summary


def test_columns_exact_order():
    assert COLUMNS == (
        "fact", "value", "unit", "period_start", "period_end",
        "status", "source_file", "source_place", "stated_by", "stated_on",
    )


def test_to_row_has_all_columns():
    row = Fact(fact="a", source_file="f", source_place="p").to_row()
    assert set(row) == set(COLUMNS)


def test_valid_fact():
    Fact(fact="a", status="extracted", source_file="f", source_place="p").validate()


def test_missing_provenance_rejected():
    with pytest.raises(FactValidationError):
        Fact(fact="a", status="extracted").validate()


def test_bad_status_rejected():
    with pytest.raises(FactValidationError):
        Fact(fact="a", status="guessed", source_file="f", source_place="p").validate()


def test_bad_date_rejected():
    with pytest.raises(FactValidationError):
        Fact(fact="a", period_start="02/11/2026", source_file="f", source_place="p").validate()


def test_datetime_allowed():
    Fact(fact="a", stated_on="2026-11-02T09:14", source_file="f", source_place="p").validate()


def test_summary_read():
    summary = file_summary("x.csv", 12, "read")
    summary.validate()
    assert summary.value == "12"
    assert summary.is_summary


def test_summary_refused_has_zero_value():
    summary = file_summary("x.bin", 0, "refused", reason="bad format")
    summary.validate()
    assert summary.value == "0"
    assert summary.status == "refused"
    assert "bad format" in summary.source_place


def test_summary_refused_cannot_claim_facts():
    with pytest.raises(FactValidationError):
        Fact(fact="file_summary", value="3", status="refused",
             source_file="f", source_place="p").validate()
