"""Rule-based extraction of numeric claims from free text.

Used for chat messages, OCR'd pages and any other unstructured text. The
rules are generic (currency, percent, temperature, flow, energy, power,
duration, batches, counts) - no knowledge of a specific document is baked in.
Every produced fact keeps the text it came from in ``source_place``.
"""

from __future__ import annotations

import re

from core.models import Fact
from core.normalize import parse_number

# (fact key, unit, regex). The first capturing group must be the number,
# optionally with a second group for the surrounding context.
_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    # OCR often reads '$' as 'S' ("S56,238.89"): accept S only right before a digit
    ("claim.money_usd", "USD", re.compile(r"(?:\$|(?<![A-Za-z])S(?=\s?\d))\s?([\d][\d.,]*)")),
    ("claim.percent", "percent", re.compile(r"([-+]?[\d][\d.,]*)\s?%")),
    ("claim.temperature", "degC", re.compile(r"([-+]?[\d][\d.,]*)\s?(?:°C|['‘’]C|degrees? C|degrees)\b", re.IGNORECASE)),
    ("claim.flow", "m3/h", re.compile(r"([\d][\d.,]*)\s?m3\s?(?:/|per\s)?\s?(?:h|hr|hour)?\b", re.IGNORECASE)),
    ("claim.energy", "kWh", re.compile(r"([\d][\d.,]*)\s?kWh\b")),
    ("claim.power", "kW", re.compile(r"([\d][\d.,]*)\s?kW\b")),
    ("claim.duration_hours", "h", re.compile(r"([\d][\d.,]*)\s?(?:h|hours?)\b(?!\w)")),
    ("claim.duration_minutes", "min", re.compile(r"([\d][\d.,]*)\s?(?:min|minutes?)\b")),
    ("claim.batches", "batches", re.compile(r"([\d][\d.,]*)\s?batches?\b")),
    ("claim.days", "days", re.compile(r"([\d][\d.,]*)\s?days?\b")),
)


def _near_temperature(text: str, start: int, window: int = 30) -> bool:
    """OCR often reads °C as %. If a degree mark sits just before, it is a temperature."""
    return bool(re.search(r"[°'‘’]\s?C\b", text[max(0, start - window):start], re.IGNORECASE))


def numeric_claims(
    text: str,
    *,
    source_file: str,
    source_place: str,
    stated_by: str = "",
    stated_on: str = "",
    period_start: str = "",
) -> list[Fact]:
    """Extract one fact per numeric claim found in *text*."""
    facts: list[Fact] = []
    for key, unit, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            value, _note = parse_number(match.group(1))
            if value is None:
                continue
            fact_key, fact_unit = key, unit
            if key == "claim.percent" and _near_temperature(text, match.start()):
                fact_key, fact_unit = "claim.temperature", "degC"
            facts.append(
                Fact(
                    fact=fact_key,
                    value=value,
                    unit=fact_unit,
                    period_start=period_start,
                    status="extracted",
                    source_file=source_file,
                    source_place=f"{source_place}: {match.group(0)!r} in {_shorten(text, match)}",
                    stated_by=stated_by,
                    stated_on=stated_on,
                )
            )
    return facts


def _shorten(text: str, match: re.Match[str], width: int = 60) -> str:
    start = max(0, match.start() - width)
    end = min(len(text), match.end() + width)
    snippet = text[start:end].replace("\n", " ").strip()
    return f"...{snippet}..."


def looks_like_text(text: str) -> bool:
    """Heuristic: is OCR output real text, or scattered noise?

    OCR of an unreadable photo returns mostly one- or two-character
    fragments or a single glued token ("04462414411k444"). Real text has
    substantial lines covering at least half of the characters, with a
    minimum of content, and at least one real alphabetic word - or, for
    numeric tables, at least two separate numeric tokens.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    total = sum(len(line) for line in lines)
    good = sum(
        len(line)
        for line in lines
        if len(line) >= 3 and re.search(r"[A-Za-z0-9]{2}", line)
    )
    if good < 8 or good * 2 < total:
        return False
    words = re.findall(r"[A-Za-z]{2,}", text)
    numeric_tokens = [
        token for token in re.split(r"\s+", text.strip())
        if re.fullmatch(r"[\d.,:/+\-]+", token) and sum(c.isdigit() for c in token) >= 2
    ]
    if not words and len(numeric_tokens) < 2:
        return False
    return True


def is_reliable_text(text: str, confidence: float | None,
                     min_confidence: float = 0.30) -> bool:
    """Accept OCR text only when it looks like text and confidence is sane."""
    if not looks_like_text(text):
        return False
    if confidence is not None and confidence < min_confidence:
        return False
    return True


def quality_score(text: str, confidence: float | None = None) -> float:
    """Rank readable OCR results (used only to choose between candidates).

    Combines the amount of substantial text, the number of real words and
    numbers, and the engine confidence when available. It is a relative
    score, not an accuracy estimate.
    """
    if not looks_like_text(text):
        return 0.0
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    good_chars = sum(len(line) for line in lines if len(line) >= 3)
    words = re.findall(r"[A-Za-z]{2,}", text)
    numbers = re.findall(r"\d[\d.,]*", text)
    base = good_chars * 0.2 + len(words) * 4.0 + len(numbers) * 1.0
    conf = 0.5 if confidence is None else max(0.0, min(1.0, confidence))
    return round(base * conf, 3)


def text_fact(
    key: str,
    text: str,
    *,
    source_file: str,
    source_place: str,
    stated_by: str = "",
    stated_on: str = "",
    period_start: str = "",
    status: str = "extracted",
    unit: str = "",
) -> Fact:
    """One fact carrying a whole piece of text (message, page, paragraph)."""
    return Fact(
        fact=key,
        value=text.strip(),
        unit=unit,
        period_start=period_start,
        status=status,
        source_file=source_file,
        source_place=source_place,
        stated_by=stated_by,
        stated_on=stated_on,
    )
