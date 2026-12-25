"""Normalisation: dates and numbers (mixed formats from the real export)."""

from __future__ import annotations

import pytest

from core.normalize import parse_date, parse_number, slug


class TestDates:
    def test_iso(self):
        assert parse_date("2026-11-02") == ("2026-11-02", False)

    def test_day_first_slash(self):
        iso, ambiguous = parse_date("02/11/2026")
        assert iso == "2026-11-02"
        # both readings are valid dates -> ambiguity is reported
        assert ambiguous is True

    def test_unambiguous_day_first(self):
        # 25 cannot be a month -> only one reading
        assert parse_date("25/11/2026") == ("2026-11-25", False)

    def test_dotted(self):
        assert parse_date("05.11.2026")[0] == "2026-11-05"

    def test_month_first_when_requested(self):
        assert parse_date("11/05/2026", dayfirst=False)[0] == "2026-11-05"

    def test_garbage_raises(self):
        with pytest.raises(ValueError):
            parse_date("not a date")

    def test_empty_raises(self):
        with pytest.raises(ValueError):
            parse_date("  ")


class TestNumbers:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("19878.0", "19878.0"),
            ("19896,0", "19896.0"),
            ("9912", "9912"),
            ("-1.0", "-1.0"),
            ("$56,238.89", "56238.89"),
            ("56238.89.", "56238.89"),
            ("600000.", "600000"),
            ("1.234,56", "1234.56"),
            ("96.4", "96.4"),
        ],
    )
    def test_parsing(self, raw, expected):
        assert parse_number(raw)[0] == expected

    def test_thousands_comma(self):
        value, note = parse_number("50,000")
        assert value == "50000"
        assert "thousands" in note

    def test_non_numeric(self):
        assert parse_number("PACK-B1") == (None, "not numeric")
        assert parse_number("") == (None, "empty")


def test_slug():
    assert slug("Min. order") == "min_order"
    assert slug("  ") == "unnamed"
