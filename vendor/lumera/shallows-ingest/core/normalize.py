"""Normalisation helpers: dates, numbers, text slugs.

Design rules
------------
* Never lose the raw value: callers keep the original string next to the
  normalised one (usually in ``source_place`` or as a separate fact).
* Ambiguity is reported, not hidden: :func:`parse_date` returns whether the
  value was ambiguous, :func:`parse_number` falls back to the raw string when
  it cannot decide.
"""

from __future__ import annotations

import re
from datetime import date, datetime

# Day-first is the default because the plant documents are European.
_DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d",   # ISO - unambiguous
    "%Y/%m/%d",
    "%d/%m/%Y",   # day-first (also valid month-first -> ambiguous)
    "%m/%d/%Y",
    "%d.%m.%Y",
    "%d-%m-%Y",
    "%d/%m/%y",
)
# the same pattern read with day and month exchanged
_SWAPPED = {
    "%d/%m/%Y": "%m/%d/%Y",
    "%m/%d/%Y": "%d/%m/%Y",
    "%d.%m.%Y": "%m.%d.%Y",
    "%d-%m-%Y": "%m-%d-%Y",
    "%d/%m/%y": "%m/%d/%y",
}


def parse_date(raw: str, dayfirst: bool = True) -> tuple[str, bool]:
    """Parse a date string into ``YYYY-MM-DD``.

    Returns ``(iso_date, ambiguous)``. ``ambiguous`` is True when both the
    day-first and the month-first reading would be valid but different
    (e.g. ``05/11/2026``). Raises :class:`ValueError` when nothing parses.
    """
    raw = raw.strip()
    if not raw:
        raise ValueError("empty date")
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
        if fmt.startswith("%Y"):
            return parsed.isoformat(), False
        swapped = _SWAPPED.get(fmt)
        if swapped is None:
            return parsed.isoformat(), False
        try:
            other = datetime.strptime(raw, swapped).date()
        except ValueError:
            return parsed.isoformat(), False  # only one reading is possible
        if other != parsed:
            return (parsed if dayfirst else other).isoformat(), True
        return parsed.isoformat(), False
    raise ValueError(f"unparseable date: {raw!r}")


def parse_number(raw: str) -> tuple[str | None, str]:
    """Parse a human-formatted number.

    Returns ``(normalised, note)`` where ``normalised`` uses ``.`` as decimal
    separator and no thousands separators, or ``None`` when the string is not a
    number. ``note`` explains any interpretation that was made.
    """
    raw = raw.strip()
    if not raw:
        return None, "empty"
    text = raw.replace(" ", "").replace("\u00a0", "")
    # keep only digits and separators; allow a leading currency symbol/sign
    m = re.fullmatch(r"[$€£]?([-+]?\d[\d.,]*)", text)
    if not m:
        return None, "not numeric"
    number = m.group(1).rstrip(".,")
    if not number or number in "+-":
        return None, "not numeric"
    has_comma, has_dot = "," in number, "." in number
    if has_comma and has_dot:
        if number.rfind(",") > number.rfind("."):
            # 1.234,56 -> European
            normalised = number.replace(".", "").replace(",", ".")
            return normalised, "European separators (1.234,56)"
        normalised = number.replace(",", "")
        return normalised, "Anglo separators (1,234.56)"
    if has_comma:
        head, _, tail = number.rpartition(",")
        if len(tail) == 3 and head:
            # 50,000 -> thousands (min-order quantities look like this)
            first = parse_number(head.replace(",", ""))[0]
            return f"{first}{tail}" if first else None, "comma read as thousands separator"
        return number.replace(",", "."), "comma read as decimal separator"
    return number, ""


def slug(text: str) -> str:
    """Turn a header/label into a stable lower-case key fragment."""
    out = re.sub(r"[^a-z0-9]+", "_", text.strip().lower())
    return out.strip("_") or "unnamed"
