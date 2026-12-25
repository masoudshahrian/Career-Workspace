"""Chat-export text extractor.

Understands the common WhatsApp/Telegram-style lines

    05/10/2026, 07:31 - Nell Okafor: Morning all.
    05.10.2026 07:31 - Nell Okafor: Morning all.
    [05/10/2026 07:31] Nell Okafor: Morning all.

Every message becomes a ``chat.message`` fact (text, speaker, timestamp) and
each numeric claim inside it (money, %, °C, m³/h, kWh, h, min, batches) is
extracted separately by the shared rule engine.
"""

from __future__ import annotations

import re
from pathlib import Path

from core.errors import EmptyFile
from core.models import Fact
from core.normalize import parse_date
from extractors.tabular import read_text
from extractors.text_patterns import numeric_claims, text_fact

_MESSAGE_RES = (
    re.compile(r"^(?P<d>\d{1,2}[/.]\d{1,2}[/.]\d{2,4}),?\s+(?P<t>\d{1,2}:\d{2})\s+-\s+(?P<s>[^:]+):\s*(?P<m>.*)$"),
    re.compile(r"^\[(?P<d>\d{1,2}[/.]\d{1,2}[/.]\d{2,4})\s+(?P<t>\d{1,2}:\d{2})\]\s+(?P<s>[^:]+):\s*(?P<m>.*)$"),
)
_SYSTEM_RES = (
    re.compile(r"^(?P<d>\d{1,2}[/.]\d{1,2}[/.]\d{2,4}),?\s+(?P<t>\d{1,2}:\d{2})\s+-\s+(?P<m>.*)$"),
)


class ChatExtractor:
    name = "chat"
    extensions = frozenset({".txt", ".chat", ".log"})

    def extract(self, path: Path) -> list[Fact]:
        text = read_text(path)
        facts: list[Fact] = []
        for line_no, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            for pattern in _MESSAGE_RES:
                m = pattern.match(line)
                if not m:
                    continue
                iso, ambiguous = _safe_date(m.group("d"))
                stated_on = f"{iso}T{m.group('t')}" if iso else ""
                place = f"line {line_no}, {m.group('t')}"
                if ambiguous:
                    place += " (day/month order ambiguous; day-first assumed)"
                facts.append(text_fact(
                    "chat.message", m.group("m"),
                    source_file=path.name, source_place=place,
                    stated_by=m.group("s").strip(), stated_on=stated_on,
                    period_start=iso,
                ))
                facts.extend(numeric_claims(
                    m.group("m"), source_file=path.name, source_place=place,
                    stated_by=m.group("s").strip(), stated_on=stated_on,
                    period_start=iso,
                ))
                break
            else:
                for pattern in _SYSTEM_RES:
                    m = pattern.match(line)
                    if not m:
                        continue
                    iso, _ = _safe_date(m.group("d"))
                    facts.append(text_fact(
                        "chat.system_message", m.group("m"),
                        source_file=path.name,
                        source_place=f"line {line_no}, {m.group('t')}",
                        stated_on=f"{iso}T{m.group('t')}" if iso else "",
                        period_start=iso,
                    ))
                    break
                else:
                    facts.append(text_fact(
                        "chat.line", line,
                        source_file=path.name, source_place=f"line {line_no}",
                    ))
        if not facts:
            raise EmptyFile("no text found in chat export")
        return facts


def _safe_date(raw: str) -> tuple[str, bool]:
    try:
        return parse_date(raw)
    except ValueError:
        return "", False
