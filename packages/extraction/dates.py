"""Parse CV date ranges while preserving raw strings and precision.

No day component is ever guessed or fabricated. Ambiguous or inverted ranges
keep their original strings and carry explicit warnings for human review.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
    "ژانویه": 1,
    "فوریه": 2,
    "مارس": 3,
    "آوریل": 4,
    "مه": 5,
    "ژوئن": 6,
    "ژوئیه": 7,
    "اوت": 8,
    "سپتامبر": 9,
    "اکتبر": 10,
    "نوامبر": 11,
    "دسامبر": 12,
}

_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
)

_MONTH_PATTERN = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|"
    r"ژانویه|فوریه|مارس|آوریل|مه|ژوئن|ژوئیه|اوت|سپتامبر|اکتبر|نوامبر|دسامبر)\.?"
)
# Month/year forms are listed before a bare year so the more precise token wins.
_DATE_TOKEN = (
    rf"(?:{_MONTH_PATTERN}\s*,?\s*\d{{4}}"
    r"|\d{4}\s*[./-]\s*(?:0?[1-9]|1[0-2])(?!\d)"
    r"|(?:0?[1-9]|1[0-2])[./]\d{4}"
    r"|\d{4})"
)
_PRESENT_PATTERN = r"(?:present|current|now|ongoing|تا\s*کنون|اکنون|کنون|فعلی)"
_RANGE_RE = re.compile(
    rf"(?<![\w])(?P<start>{_DATE_TOKEN})(?![\w])\s*(?:[-–—]|to|تا)\s*"
    rf"(?P<end>{_PRESENT_PATTERN}|{_DATE_TOKEN})(?![\w])",
    re.IGNORECASE,
)
_MONTH_YEAR_RE = re.compile(
    rf"^(?P<month>{_MONTH_PATTERN})\s*,?\s*(?P<year>\d{{4}})$", re.IGNORECASE
)
_YEAR_MONTH_RE = re.compile(r"^(?P<year>\d{4})\s*[./-]\s*(?P<month>0?[1-9]|1[0-2])$")
_MONTH_SLASH_YEAR_RE = re.compile(r"^(?P<month>0?[1-9]|1[0-2])[./](?P<year>\d{4})$")
_YEAR_RE = re.compile(r"^(?P<year>\d{4})$")
_PRESENT_RE = re.compile(rf"^{_PRESENT_PATTERN}$", re.IGNORECASE)
_SINGLE_DATE_RE = re.compile(
    rf"(?<![\w])(?P<token>{_DATE_TOKEN})(?![\w])", re.IGNORECASE
)


@dataclass(frozen=True)
class ParsedDate:
    year: int
    month: int | None
    precision: str
    raw: str


@dataclass(frozen=True)
class DateRangeMatch:
    raw_start: str
    raw_end: str
    span_start: int
    span_end: int
    start_year: int | None
    start_month: int | None
    end_year: int | None
    end_month: int | None
    is_current: bool | None
    date_precision: str
    warnings: tuple[str, ...]

    @property
    def matched_text(self) -> str:
        return f"{self.raw_start} - {self.raw_end}"


@dataclass(frozen=True)
class SingleDateMatch:
    raw: str
    year: int | None
    month: int | None
    precision: str
    span_start: int
    span_end: int
    warnings: tuple[str, ...]


def _normalize_date_text(text: str) -> str:
    return (text or "").translate(_DIGIT_TRANSLATION).replace("\u00a0", " ")


def parse_date_token(raw: str) -> ParsedDate | None:
    token = _normalize_date_text(raw).strip()
    month_year = _MONTH_YEAR_RE.match(token)
    if month_year:
        month = _MONTHS.get(month_year.group("month").rstrip(".").lower())
        if month is not None:
            return ParsedDate(
                year=int(month_year.group("year")),
                month=month,
                precision="month",
                raw=raw,
            )
    year_month = _YEAR_MONTH_RE.match(token)
    if year_month:
        return ParsedDate(
            year=int(year_month.group("year")),
            month=int(year_month.group("month")),
            precision="month",
            raw=raw,
        )
    month_slash_year = _MONTH_SLASH_YEAR_RE.match(token)
    if month_slash_year:
        return ParsedDate(
            year=int(month_slash_year.group("year")),
            month=int(month_slash_year.group("month")),
            precision="month",
            raw=raw,
        )
    year = _YEAR_RE.match(token)
    if year:
        return ParsedDate(
            year=int(year.group("year")),
            month=None,
            precision="year",
            raw=raw,
        )
    return None


def _warn_dates(start: ParsedDate | None, end: ParsedDate | None) -> list[str]:
    warnings: list[str] = []
    if start is None or (end is None and start is None):
        warnings.append("ambiguous_date")
        return warnings
    for parsed in (start, end):
        if parsed is None:
            continue
        if parsed.year < 1900 or parsed.year > 2100:
            warnings.append("year_out_of_range")
    if start is not None and end is not None:
        start_key = (start.year, start.month or 0)
        end_key = (end.year, end.month or 0)
        if end_key < start_key:
            warnings.append("end_before_start")
    return sorted(set(warnings))


def find_date_range(text: str) -> DateRangeMatch | None:
    text = _normalize_date_text(text)
    match = _RANGE_RE.search(text)
    if match is None:
        return None
    raw_start = match.group("start").strip()
    raw_end = match.group("end").strip()
    start = parse_date_token(raw_start)
    is_current = bool(_PRESENT_RE.match(raw_end))
    end = None if is_current else parse_date_token(raw_end)
    warnings = _warn_dates(start, end)
    if start is None:
        precision = "unknown"
    elif is_current:
        precision = start.precision
    elif end is None or start.precision == "year" or end.precision == "year":
        precision = "year" if end is not None else "unknown"
    else:
        precision = "month"
    return DateRangeMatch(
        raw_start=raw_start,
        raw_end=raw_end,
        span_start=match.start(),
        span_end=match.end(),
        start_year=start.year if start else None,
        start_month=start.month if start else None,
        end_year=end.year if end else None,
        end_month=end.month if end else None,
        is_current=True if is_current else None,
        date_precision=precision,
        warnings=tuple(warnings),
    )


def find_single_date(text: str) -> SingleDateMatch | None:
    """Find a single month/year or year token (for certifications)."""

    text = _normalize_date_text(text)
    for match in _SINGLE_DATE_RE.finditer(text):
        raw = match.group("token").strip()
        parsed = parse_date_token(raw)
        if parsed is None:
            continue
        return SingleDateMatch(
            raw=raw,
            year=parsed.year,
            month=parsed.month,
            precision=parsed.precision,
            span_start=match.start(),
            span_end=match.end(),
            warnings=tuple(_warn_dates(parsed, None)),
        )
    return None


__all__ = [
    "DateRangeMatch",
    "ParsedDate",
    "SingleDateMatch",
    "find_date_range",
    "find_single_date",
    "parse_date_token",
]
